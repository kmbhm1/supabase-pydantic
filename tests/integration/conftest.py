"""Configuration and fixtures for integration tests."""

import pytest

from supabase_pydantic.db.registrations import register_database_components


def pytest_configure(config):
    """Configure pytest with custom markers."""
    config.addinivalue_line('markers', 'integration: mark test as an integration test')
    config.addinivalue_line('markers', 'singular_names: mark test as related to singular names functionality')


@pytest.fixture
def integration_test_marker():
    """Marker to identify integration tests."""
    return pytest.mark.integration


@pytest.fixture
def singular_names_marker():
    """Marker to identify singular names tests."""
    return pytest.mark.singular_names


@pytest.fixture(autouse=True, scope='session')
def registered_components():
    """Register the connectors and marshalers, as the CLI does at startup."""
    register_database_components()
