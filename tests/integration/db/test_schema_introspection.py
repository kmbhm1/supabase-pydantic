"""Integration tests for database schema introspection.

These tests require an actual database connection; they create the tables they read.
"""

import os
from typing import Any

import pytest

from supabase_pydantic.db.builder import construct_tables
from supabase_pydantic.db.constants import DatabaseConnectionType
from supabase_pydantic.db.database_type import DatabaseType
from supabase_pydantic.db.models import PostgresConnectionParams

from .conftest import POSTGRES_SCHEMA

pytestmark = [
    pytest.mark.integration,
    pytest.mark.db,
    pytest.mark.construction,
    pytest.mark.skipif(
        not os.environ.get('RUN_DB_TESTS'),
        reason='Database integration tests are disabled. Set RUN_DB_TESTS=1 to enable.',
    ),
]


def check_keys(tables: list[Any]) -> None:
    """Primary keys and foreign keys reach the table models."""
    by_name = {t.name: t for t in tables}
    assert [c.name for c in by_name['authors'].columns if c.primary] == ['id']

    composite = [(fk.column_name, fk.foreign_column_name) for fk in by_name['cities'].foreign_keys]
    assert sorted(composite) == [('country', 'country'), ('region_code', 'code')]


def test_read_postgres_schema(postgres_schema_url):
    """Read tables and keys from Postgres."""
    result = construct_tables(
        conn_type=DatabaseConnectionType.DB_URL,
        db_type=DatabaseType.POSTGRES,
        schemas=(POSTGRES_SCHEMA,),
        connection_params=PostgresConnectionParams(db_url=postgres_schema_url),
    )
    check_keys(result[POSTGRES_SCHEMA])


@pytest.mark.skipif(not os.environ.get('RUN_MYSQL_TESTS'), reason='Set RUN_MYSQL_TESTS=1 to enable.')
def test_read_mysql_schema(mysql_schema):
    """Read tables, keys and enums from MySQL."""
    schema = mysql_schema['database']
    url = 'mysql://{user}:{password}@{host}:{port}/{database}'.format(**mysql_schema)
    result = construct_tables(
        conn_type=DatabaseConnectionType.DB_URL, db_type=DatabaseType.MYSQL, schemas=(schema,), db_url=url
    )
    check_keys(result[schema])

    (status,) = [c for t in result[schema] if t.name == 'books' for c in t.columns if c.name == 'status']
    assert status.enum_info is not None
    assert status.enum_info.values == ['draft', 'out-of-print']
