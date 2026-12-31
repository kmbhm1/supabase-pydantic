"""Integration tests for seed data generation.

These tests require an actual database connection; they create the tables they read.
"""

import os

import pytest

from supabase_pydantic.db.builder import construct_tables
from supabase_pydantic.db.constants import DatabaseConnectionType
from supabase_pydantic.db.database_type import DatabaseType
from supabase_pydantic.db.models import PostgresConnectionParams
from supabase_pydantic.db.seed.generator import generate_seed_data

from .conftest import POSTGRES_SCHEMA


@pytest.mark.integration
@pytest.mark.db
@pytest.mark.seed
@pytest.mark.skipif(
    not os.environ.get('RUN_DB_TESTS'),
    reason='Database integration tests are disabled. Set RUN_DB_TESTS=1 to enable.',
)
def test_generate_seed_data_integration(postgres_schema_url):
    """Test generating seed data from a live database schema."""
    tables = construct_tables(
        conn_type=DatabaseConnectionType.DB_URL,
        db_type=DatabaseType.POSTGRES,
        schemas=(POSTGRES_SCHEMA,),
        connection_params=PostgresConnectionParams(db_url=postgres_schema_url),
    )[POSTGRES_SCHEMA]

    seed_data = generate_seed_data(tables)

    assert seed_data
    for data_rows in seed_data.values():
        # The first row holds the column names
        assert data_rows
        assert all(len(row) == len(data_rows[0]) for row in data_rows[1:])

    headers = seed_data['oddities'][0]
    assert '"with-dash"' in headers
    assert '_hidden' in headers
    assert 'doubled' not in headers
