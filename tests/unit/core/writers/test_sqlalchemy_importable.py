"""The SQLAlchemy output must import, configure its mappers, and describe the schema correctly."""

import runpy
import warnings

import pytest
from sqlalchemy import exc
from sqlalchemy.orm import configure_mappers

from supabase_pydantic.core.models import EnumInfo
from supabase_pydantic.core.writers.sqlalchemy import SqlAlchemyFastAPIWriter
from supabase_pydantic.db.database_type import DatabaseType
from supabase_pydantic.db.marshalers.relationships import analyze_table_relationships
from supabase_pydantic.db.marshalers.column import get_alias, standardize_column_name
from supabase_pydantic.db.marshalers.schema import (
    add_user_defined_types_to_tables,
    get_table_details_from_columns,
)
from supabase_pydantic.db.models import ColumnInfo, ConstraintInfo, ForeignKeyInfo, TableInfo
from supabase_pydantic.db.seed.generator import sql_column_name

pytestmark = [pytest.mark.unit, pytest.mark.writers, pytest.mark.sqlalchemy]


def column(name: str, db_type: str = 'integer', **kwargs) -> ColumnInfo:
    kwargs.setdefault('is_nullable', False)
    return ColumnInfo(name=name, post_gres_datatype=db_type, datatype=db_type, **kwargs)


def table(name: str, columns: list[ColumnInfo], keys: list[tuple] = []) -> TableInfo:
    primary = [c.name for c in columns if c.primary]
    constraints = (
        [ConstraintInfo(f'{name}_pkey', 'p', f'PRIMARY KEY ({", ".join(primary)})', primary)] if primary else []
    )
    foreign_keys = [ForeignKeyInfo(constraint, local, target, remote) for constraint, local, target, remote in keys]
    return TableInfo(name=name, columns=columns, constraints=constraints, foreign_keys=foreign_keys)


@pytest.fixture
def schema() -> list[TableInfo]:
    status = EnumInfo(name='status', values=['draft', 'out-of-print'])
    tables = [
        table(
            'authors',
            [
                column('id', primary=True, default="nextval('authors_id_seq')"),
                column('mentor_id', is_nullable=True),
                column('created_at', 'timestamp with time zone', default='now()'),
            ],
            [('authors_mentor_fkey', 'mentor_id', 'authors', 'id')],
        ),
        table(
            'books',
            [
                column('id', primary=True),
                column('author_id'),
                column('editor_id', is_nullable=True),
                column('status', 'USER-DEFINED', enum_info=status),
                column('field_type', 'text', alias='type'),
                column('labels', 'ARRAY', array_element_type='_text'),
                column('spot', 'point', is_nullable=True),
            ],
            [('books_author_fkey', 'author_id', 'authors', 'id'), ('books_editor_fkey', 'editor_id', 'authors', 'id')],
        ),
        table('regions', [column('country', 'text', primary=True), column('code', 'text', primary=True)]),
        table(
            'cities',
            [column('id', primary=True), column('country', 'text'), column('region_code', 'text')],
            [
                ('cities_region_fkey', 'country', 'regions', 'country'),
                ('cities_region_fkey', 'region_code', 'regions', 'code'),
            ],
        ),
        table('audit_log', [column('message', 'text'), column('payload', 'jsonb')]),
    ]
    analyze_table_relationships({(t.schema, t.name): t for t in tables})
    return tables


def load(tables: list[TableInfo], tmp_path) -> dict:
    path = tmp_path / 'models.py'
    path.write_text(SqlAlchemyFastAPIWriter(tables, str(path), database_type=DatabaseType.POSTGRES).write())
    with warnings.catch_warnings():
        warnings.simplefilter('error', exc.SAWarning)
        namespace = runpy.run_path(str(path))
        configure_mappers()
    return namespace


def test_output_imports_and_maps_the_schema(schema, tmp_path):
    m = load(schema, tmp_path)
    authors, books = m['Authors'].__table__, m['Books'].__table__

    assert authors.fullname == 'public.authors'
    # The referenced column gets no foreign key of its own
    assert not authors.c.id.foreign_keys
    assert {k.target_fullname for k in books.c.author_id.foreign_keys} == {'public.authors.id'}
    assert authors.c.created_at.server_default is not None
    assert authors.c.id.server_default is None
    assert 'type' in books.c
    assert books.c.status.type.enums == ['draft', 'out-of-print']
    assert m['AuthorsInsert'].__table__ is authors
    assert m['BooksUpdate'].__table__ is books


def test_relationships_agree_on_both_ends(schema, tmp_path):
    m = load(schema, tmp_path)
    found = {
        (name, key): (r.mapper.class_.__name__, r.back_populates, r.uselist)
        for name in ('Authors', 'Books', 'Cities', 'Regions')
        for key, r in m[name].__mapper__.relationships.items()
    }

    assert found == {
        ('Authors', 'mentor'): ('Authors', 'authors_as_mentor', False),
        ('Authors', 'authors_as_mentor'): ('Authors', 'mentor', True),
        ('Authors', 'books_as_author'): ('Books', 'author', True),
        ('Authors', 'books_as_editor'): ('Books', 'editor', True),
        ('Books', 'author'): ('Authors', 'books_as_author', False),
        ('Books', 'editor'): ('Authors', 'books_as_editor', False),
        ('Cities', 'region'): ('Regions', 'cities', False),
        ('Regions', 'cities'): ('Cities', 'region', True),
    }


def test_table_without_primary_key_is_mapped(schema, tmp_path):
    m = load(schema, tmp_path)

    # JSON values cannot be part of an identity key
    assert [c.name for c in m['AuditLog'].__mapper__.primary_key] == ['message']


def test_enum_values_come_from_the_type_in_the_same_schema():
    target = table('books', [column('status', 'USER-DEFINED')])
    enums = [
        (name, namespace, 'me', 'E', True, 'e', [value])
        for name, namespace, value in [('status', 'other', 'elsewhere'), ('status', 'public', 'draft')]
    ]
    mappings = [('status', 'books', 'public', 'status', 'e', 'Enum')]

    add_user_defined_types_to_tables({('public', 'books'): target}, 'public', enums, mappings)

    assert target.columns[0].enum_info.values == ['draft']


@pytest.mark.parametrize(
    ('column_name', 'attribute'),
    [
        ('plain', 'plain'),
        ('class', 'field_class'),
        ('Mixed Case', 'Mixed_Case'),
        ('with-dash', 'with_dash'),
        ('1st', 'field_1st'),
        ('_hidden', 'field_hidden'),
    ],
)
def test_column_names_become_attribute_names(column_name, attribute):
    assert standardize_column_name(column_name) == attribute
    assert get_alias(column_name) == (None if attribute == column_name else column_name)


def test_names_that_map_to_the_same_attribute_are_both_kept():
    rows = [
        ('public', 't', name, None, 'YES', 'text', None, 'BASE TABLE', None, 'text', None, None, False)
        for name in ('a b', 'a_b', 'a-b')
    ]

    (target,) = get_table_details_from_columns(rows).values()

    assert [(c.name, c.alias) for c in target.columns] == [('a_b', 'a b'), ('a_b_', 'a_b'), ('a_b__', 'a-b')]


def test_seed_sql_uses_database_column_names():
    names = ['plain', '_hidden', 'class', 'with-dash', 'Mixed']
    columns = [column(standardize_column_name(n), alias=get_alias(n)) for n in names]

    assert [sql_column_name(c) for c in columns] == ['plain', '_hidden', '"class"', '"with-dash"', '"Mixed"']
