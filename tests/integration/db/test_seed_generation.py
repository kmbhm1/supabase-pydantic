"""Integration tests for seed data generation: the SQL it writes must run.

These tests require an actual database connection; they create the tables they read.
"""

import os

import mysql.connector
import psycopg2
import pytest

from supabase_pydantic.db.builder import construct_tables
from supabase_pydantic.db.constants import DatabaseConnectionType
from supabase_pydantic.db.database_type import DatabaseType
from supabase_pydantic.db.models import PostgresConnectionParams
from supabase_pydantic.db.seed import generate_seed_data, write_seed_file

from .conftest import POSTGRES_SCHEMA

pytestmark = [
    pytest.mark.integration,
    pytest.mark.db,
    pytest.mark.seed,
    pytest.mark.skipif(
        not os.environ.get('RUN_DB_TESTS'),
        reason='Database integration tests are disabled. Set RUN_DB_TESTS=1 to enable.',
    ),
]


def execute(cursor, seed_data, path) -> int:
    """Write the seed file and run every statement in it."""
    with open(write_seed_file(seed_data, str(path), overwrite=True)[0]) as file:
        statements = [line for line in file.read().splitlines() if line.startswith('INSERT')]
    for statement in statements:
        cursor.execute(statement)
    return len(statements)


def test_postgres_seed_sql_runs(tmp_path, postgres_schema_url):
    tables = construct_tables(
        conn_type=DatabaseConnectionType.DB_URL,
        db_type=DatabaseType.POSTGRES,
        schemas=(POSTGRES_SCHEMA,),
        connection_params=PostgresConnectionParams(db_url=postgres_schema_url),
    )[POSTGRES_SCHEMA]
    seed_data = generate_seed_data(tables)

    connection = psycopg2.connect(postgres_schema_url)
    try:
        with connection, connection.cursor() as cursor:
            assert execute(cursor, seed_data, tmp_path / 'seed.sql') > 0
    finally:
        connection.close()

    # Every table gets rows; views are skipped
    assert len(seed_data) == len([t for t in tables if t.table_type != 'VIEW'])


@pytest.mark.skipif(not os.environ.get('RUN_MYSQL_TESTS'), reason='Set RUN_MYSQL_TESTS=1 to enable.')
def test_mysql_seed_sql_runs(tmp_path, mysql_schema):
    schema = mysql_schema['database']
    tables = construct_tables(
        conn_type=DatabaseConnectionType.DB_URL,
        db_type=DatabaseType.MYSQL,
        schemas=(schema,),
        db_url='mysql://{user}:{password}@{host}:{port}/{database}'.format(**mysql_schema),
    )[schema]
    seed_data = generate_seed_data(tables, DatabaseType.MYSQL)

    connection = mysql.connector.connect(**{**mysql_schema, 'port': int(mysql_schema['port'])})
    try:
        assert execute(connection.cursor(), seed_data, tmp_path / 'seed.sql') > 0
        connection.commit()
    finally:
        connection.close()

    assert len(seed_data) == len(tables)
