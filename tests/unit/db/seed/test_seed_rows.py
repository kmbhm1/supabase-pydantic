"""Seed rows must be ones a database accepts."""

from unittest.mock import patch

import pytest

from supabase_pydantic.core.models import EnumInfo
from supabase_pydantic.db.database_type import DatabaseType
from supabase_pydantic.db.models import ColumnInfo, ConstraintInfo, ForeignKeyInfo, TableInfo
from supabase_pydantic.db.seed.generator import (
    NO_VALUE,
    generate_seed_data,
    insert_order,
    random_value,
    sql_literal,
    sql_table_name,
    unique_keys,
)

pytestmark = [pytest.mark.unit, pytest.mark.seed, pytest.mark.db]


def column(name: str, data_type: str = 'integer', **kwargs) -> ColumnInfo:
    kwargs.setdefault('is_nullable', False)
    return ColumnInfo(name=name, post_gres_datatype=data_type, datatype=data_type, **kwargs)


def table(name: str, columns: list[ColumnInfo], primary=('id',), references: tuple = (), **kwargs) -> TableInfo:
    constraints = [ConstraintInfo(f'{name}_pkey', 'p', '', list(primary))] if primary else []
    keys = [ForeignKeyInfo(constraint, local, target, remote) for constraint, local, target, remote in references]
    return TableInfo(name=name, columns=columns, constraints=constraints, foreign_keys=keys, **kwargs)


def rows_of(seed: dict, name: str) -> list[dict[str, str]]:
    header, *rows = seed[name]
    return [dict(zip(header, row)) for row in rows]


@pytest.fixture(autouse=True)
def twenty_rows():
    with patch('supabase_pydantic.db.seed.generator.random_num_rows', return_value=20):
        yield


def test_parents_come_first_and_references_point_at_their_rows():
    parent = table('parent', [column('id')])
    child = table('child', [column('id'), column('parent_id')], references=[('fk', 'parent_id', 'parent', 'id')])

    seed = generate_seed_data([child, parent])

    assert list(seed) == ['parent', 'child']
    ids = {row['id'] for row in rows_of(seed, 'parent')}
    assert {row['parent_id'] for row in rows_of(seed, 'child')} <= ids


def test_composite_references_are_taken_from_one_parent_row():
    regions = table('regions', [column('country', 'text'), column('code', 'text')], primary=('country', 'code'))
    cities = table(
        'cities',
        [column('id'), column('country', 'text'), column('region', 'text')],
        references=[('fk', 'country', 'regions', 'country'), ('fk', 'region', 'regions', 'code')],
    )

    seed = generate_seed_data([cities, regions])

    pairs = {(row['country'], row['code']) for row in rows_of(seed, 'regions')}
    assert all((row['country'], row['region']) in pairs for row in rows_of(seed, 'cities'))


def test_keys_do_not_repeat():
    owners = table('owners', [column('id')])
    profiles = table(
        'profiles', [column('owner_id')], primary=('owner_id',), references=[('f', 'owner_id', 'owners', 'id')]
    )

    seed = generate_seed_data([owners, profiles])

    values = [row['owner_id'] for row in rows_of(seed, 'profiles')]
    assert len(values) == len(set(values))


def test_self_references():
    staff = table(
        'staff',
        [column('id'), column('boss_id'), column('mentor_id', is_nullable=True)],
        references=[('b', 'boss_id', 'staff', 'id'), ('m', 'mentor_id', 'staff', 'id')],
    )

    first, *rest = rows_of(generate_seed_data([staff]), 'staff')

    # A required self-reference points at its own row to start; an optional one is left empty
    assert first['boss_id'] == first['id']
    assert first['mentor_id'] == 'NULL'
    assert rest


def test_cycles_are_broken_at_the_nullable_key():
    a = table('a', [column('id'), column('b_id', is_nullable=True)], references=[('x', 'b_id', 'b', 'id')])
    b = table('b', [column('id'), column('a_id')], references=[('y', 'a_id', 'a', 'id')])

    assert [t.name for t in insert_order([b, a])] == ['a', 'b']


def test_tables_that_cannot_be_filled_and_views_are_skipped():
    shapes = table('shapes', [column('id'), column('area', 'polygon')])
    view = table('totals', [column('id')], table_type='VIEW')

    assert generate_seed_data([shapes, view]) == {}


def test_unsupported_types_use_the_default_or_stay_empty():
    shapes = table(
        'shapes',
        [column('id'), column('area', 'polygon', default='x'), column('edge', 'polygon', is_nullable=True)],
    )

    row = rows_of(generate_seed_data([shapes]), 'shapes')[0]

    assert (row['area'], row['edge']) == ('DEFAULT', 'NULL')


def test_keys_into_other_schemas_are_looked_up():
    pets = table('pets', [column('id'), column('owner_id')])
    pets.external_foreign_keys = [ForeignKeyInfo('f', 'owner_id', 'users', 'id', foreign_table_schema='auth')]
    profiles = table('profiles', [column('id')])
    profiles.external_foreign_keys = [ForeignKeyInfo('g', 'id', 'users', 'id', foreign_table_schema='auth')]

    seed = generate_seed_data([pets, profiles])

    lookup = '(SELECT id FROM auth.users ORDER BY id LIMIT 1)'
    assert {row['owner_id'] for row in rows_of(seed, 'pets')} == {lookup}
    # A unique key can only use the looked-up row once
    assert [row['id'] for row in rows_of(seed, 'profiles')] == [lookup]


def test_identity_columns_are_marked_for_overriding():
    identity = table('t', [column('id', is_identity=True)])

    assert generate_seed_data([identity])['t'].overriding_identity
    assert not generate_seed_data([identity], DatabaseType.MYSQL)['t'].overriding_identity


def test_unique_keys_without_constraints_fall_back_to_the_column_flags():
    loose = table('t', [column('id', primary=True), column('slug', is_unique=True)], primary=())

    assert unique_keys(loose) == [['id'], ['slug']]


def test_values_fit_their_columns():
    assert len(random_value(column('name', 'varchar', max_length=3))) <= 3
    assert random_value(column('n', 'smallint')) <= 32_000
    assert random_value(column('s', 'text', enum_info=EnumInfo(name='e', values=['only']))) == 'only'
    assert random_value(column('flags', 'set', type_definition="set('it''s')")) == "it's"
    assert 0 <= random_value(column('mask', 'bit', type_definition='bit(4)')) <= 15
    assert random_value(column('tags', 'ARRAY', array_element_type='text[]'))[0]
    assert random_value(column('where', 'polygon')) is NO_VALUE


@pytest.mark.parametrize(
    ('value', 'database_type', 'literal'),
    [
        (None, DatabaseType.POSTGRES, 'NULL'),
        (True, DatabaseType.POSTGRES, 'true'),
        (5, DatabaseType.POSTGRES, '5'),
        ("it's a\\b", DatabaseType.POSTGRES, "'it''s a\\b'"),
        ("it's a\\b", DatabaseType.MYSQL, "'it''s a\\\\b'"),
        (['a', 'b "c"'], DatabaseType.POSTGRES, '\'{"a","b \\"c\\""}\''),
    ],
)
def test_sql_literals(value, database_type, literal):
    assert sql_literal(value, database_type) == literal


def test_table_names_are_quoted_and_qualified():
    assert sql_table_name(TableInfo(name='order')) == '"order"'
    assert sql_table_name(TableInfo(name='Users', schema='app')) == 'app."Users"'
    assert sql_table_name(TableInfo(name='order', schema='app'), DatabaseType.MYSQL) == '`order`'
