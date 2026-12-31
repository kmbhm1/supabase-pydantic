"""Generate models from a live database, then import them and use them against it."""

import os
import runpy
import warnings
from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner
from sqlalchemy import create_engine, exc, select
from sqlalchemy.dialects.postgresql import Range
from sqlalchemy.orm import Session, configure_mappers

from supabase_pydantic.cli import cli

from .conftest import OTHER_SCHEMA, POSTGRES_SCHEMA

pytestmark = [
    pytest.mark.integration,
    pytest.mark.db,
    pytest.mark.sqlalchemy,
    pytest.mark.skipif(
        not os.environ.get('RUN_DB_TESTS'),
        reason='Database integration tests are disabled. Set RUN_DB_TESTS=1 to enable.',
    ),
]

needs_mysql = pytest.mark.skipif(
    not os.environ.get('RUN_MYSQL_TESTS'),
    reason='MySQL database integration tests are disabled. Set RUN_MYSQL_TESTS=1 to enable.',
)


def generate(directory: Path, model_type: str, db_type: str, url: str, schema: str, *extra: str) -> dict[str, Any]:
    """Run the CLI and import the single file it writes."""
    arguments = ['gen', '--type', model_type, '--framework', 'fastapi', '--db-type', db_type, '--db-url', url]
    result = CliRunner().invoke(cli, [*arguments, '--schema', schema, '--dir', str(directory), *extra])
    assert result.exit_code == 0, result.output
    (path,) = (directory / 'fastapi').glob('*_latest.py')
    with warnings.catch_warnings():
        warnings.simplefilter('error', exc.SAWarning)
        namespace = runpy.run_path(str(path))
        configure_mappers()
    return namespace


@pytest.mark.parametrize('extra', [(), ('--singular-names',)], ids=['default', 'singular'])
def test_postgres_sqlalchemy_models_work(tmp_path, postgres_schema_url, extra):
    """Rows written through the generated models read back with their relationships."""
    m = generate(tmp_path, 'sqlalchemy', 'postgres', postgres_schema_url, POSTGRES_SCHEMA, *extra)
    single = bool(extra)
    Author, Book = m['Author' if single else 'Authors'], m['Book' if single else 'Books']
    Profile, Tag = m['Profile' if single else 'Profiles'], m['Tag' if single else 'Tags']
    Link, City = m['BookTag' if single else 'BookTags'], m['City' if single else 'Cities']
    Region = m['Region' if single else 'Regions']
    AuthorInsert = m['AuthorInsert' if single else 'AuthorsInsert']
    AuthorUpdate = m['AuthorUpdate' if single else 'AuthorsUpdate']
    engine = create_engine(postgres_schema_url)

    with Session(engine) as session:
        mentor = Author(name='Ann')
        author = Author(name='Bo', mentor=mentor)
        book = Book(title='T', status='out-of-print', author=author, editor=mentor, labels=['a'], field_type='x')
        session.add_all(
            [
                mentor,
                Profile(bio='hi', author=author),
                Link(book=book, tag=Tag(label='new')),
                Region(country='de', code='be'),
                m['AuditLog'](message='hello'),
                AuthorInsert(name='Cy'),
            ]
        )
        session.flush()
        session.add(City(country='de', region_code='be'))
        session.commit()

    with Session(engine) as session:
        author = session.scalars(select(Author).where(Author.name == 'Bo')).one()
        book = session.scalars(select(Book)).one()
        assert author.created_at is not None
        assert author.mentor.name == 'Ann'
        assert [a.name for a in author.mentor.authors_as_mentor] == ['Bo']
        assert (book.author.name, book.editor.name, book.status, book.labels) == ('Bo', 'Ann', 'out-of-print', ['a'])
        assert book.field_type == 'x'
        assert author.books_as_author == [book]
        assert author.profile.bio == 'hi'
        assert book.book_tags[0].tag.label == 'new'
        assert session.scalars(select(City)).one().region.code == 'be'
        assert session.scalars(select(m['AuditLog'])).one().message == 'hello'
        assert session.scalars(select(m['BookTitle' if single else 'BookTitles'])).one().title == 'T'
        session.get(AuthorUpdate, author.id).name = 'Bob'
        session.commit()
        assert session.get(Author, author.id).name == 'Bob'
    engine.dispose()


def test_postgres_computed_columns_and_odd_names(tmp_path, postgres_schema_url):
    """The database fills computed columns, and any column name becomes a usable attribute."""
    m = generate(tmp_path, 'sqlalchemy', 'postgres', postgres_schema_url, POSTGRES_SCHEMA)
    values = {
        'field_metadata': {'a': 1},
        'field_registry': 'r',
        'field_class': 'c',
        'Mixed_Case': 'm',
        'with_dash': 'd',
        'field_1st': 'f',
        'field_hidden': 'h',
        'span': Range(1, 5),
    }
    engine = create_engine(postgres_schema_url)

    with Session(engine) as session:
        row = m['Oddities'](qty=2, **values)
        session.add(row)
        session.commit()
        assert row.doubled == 4
        row.qty = 5
        session.commit()
        assert row.doubled == 10
        assert {name: getattr(row, name) for name in values} == values
    engine.dispose()


def test_postgres_keys_into_other_schemas(tmp_path, postgres_schema_url):
    """A key into a schema that has its own file stays in the model and works."""
    m = generate(tmp_path, 'sqlalchemy', 'postgres', postgres_schema_url, POSTGRES_SCHEMA)
    member = m['Members']
    assert [k.target_fullname for k in member.__table__.c.account_id.foreign_keys] == [f'{OTHER_SCHEMA}.accounts.id']
    engine = create_engine(postgres_schema_url)

    with Session(engine) as session:
        session.add(member(order=1, account_id=1))
        session.commit()
        assert session.scalars(select(member.account_id)).one() == 1
    engine.dispose()


def test_postgres_pydantic_models_import(tmp_path, postgres_schema_url):
    """The Pydantic output is valid Python even with enum values that are not identifiers."""
    m = generate(tmp_path, 'pydantic', 'postgres', postgres_schema_url, POSTGRES_SCHEMA)
    assert 'doubled' not in m['OdditiesInsert'].model_fields
    assert m['OdditiesInsert'].model_validate({'qty': 1, '1st': 'f'}).field_1st == 'f'
    (enum,) = [value for name, value in m.items() if name.endswith('BookStatusEnum')]
    assert [member.value for member in enum] == ['draft', 'out-of-print']


@needs_mysql
def test_mysql_sqlalchemy_models_work(tmp_path, mysql_schema):
    """MySQL keys, relationships and enums survive introspection."""
    location = '{user}:{password}@{host}:{port}/{database}'.format(**mysql_schema)
    m = generate(tmp_path, 'sqlalchemy', 'mysql', f'mysql://{location}', mysql_schema['database'])
    engine = create_engine(f'mysql+mysqlconnector://{location}')

    with Session(engine) as session:
        author = m['Authors'](name='Bo', mentor=m['Authors'](name='Ann'))
        session.add_all(
            [m['Books'](title='T', status='out-of-print', author=author), m['Regions'](country='de', code='be')]
        )
        session.flush()
        session.add(m['Cities'](country='de', region_code='be'))
        session.commit()

    with Session(engine) as session:
        book = session.scalars(select(m['Books'])).one()
        assert (book.status, book.author.name, book.author.mentor.name) == ('out-of-print', 'Bo', 'Ann')
        assert session.scalars(select(m['Cities'])).one().region.code == 'be'
        oddity = m['Oddities'](qty=2, field_metadata='m', with_dash='d', field_1st='f', flags={"it's"}, mask=9)
        session.add(oddity)
        session.commit()
        assert (oddity.doubled, oddity.field_metadata, oddity.with_dash, oddity.field_1st) == (4, 'm', 'd', 'f')
        assert (oddity.flags, oddity.mask) == ({"it's"}, 9)
    engine.dispose()
