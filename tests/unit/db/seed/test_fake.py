"""Tests for fake data generation in supabase_pydantic.db.seed.fake."""

from datetime import date, datetime, timedelta
from unittest.mock import patch

import pytest
from dateutil.parser import parse
from faker import Faker

from supabase_pydantic.db.seed.fake import (
    guess_and_generate_fake_data,
    guess_datetime_order,
    random_datetime_within_N_years,
)


@pytest.fixture
def fake_faker():
    """Fixture to mock Faker methods used in generate_fake_data."""
    with patch(
        'supabase_pydantic.db.seed.fake.Faker'
    ) as mock_faker:  # Adjust the patch location to where Faker is used
        fake = mock_faker.return_value
        fake.random_number.return_value = 12345
        fake.email.return_value = 'example@example.com'
        fake.text.return_value = 'This is a fake text.'
        fake.boolean.return_value = True
        fake.date.return_value = '2022-01-01'
        fake.date_time.return_value = '2022-01-01 10:00:00'
        fake.uuid4.return_value = '123e4567-e89b-12d3-a456-426614174000'
        fake.profile.return_value = {'name': 'John Doe', 'age': 30}
        yield fake


@pytest.fixture
def mock_random():
    """Fixture to control randomness in the generate_fake_data function."""
    with patch('random.random') as mock_rand:
        mock_rand.return_value = 0.1  # Always above the threshold for nullable
        yield mock_rand


# Test for random_datetime_within_N_years
@pytest.mark.unit
@pytest.mark.db
@pytest.mark.seed
def test_random_datetime_within_N_years():
    dt = random_datetime_within_N_years(2)
    now = datetime.now()
    max_date = now - timedelta(days=2 * 365)
    end_date = now - timedelta(days=60)
    assert max_date <= dt <= end_date, f'Generated datetime {dt} is not within the expected range.'


def is_datetime_string(date_string: str) -> bool:
    """Check if a string can be parsed as a datetime using dateutil."""
    try:
        parse(date_string)
        return True
    except ValueError:
        return False


@pytest.mark.unit
@pytest.mark.db
@pytest.mark.seed
def test_guess_datetime_order():
    row = {
        'created_at': (0, 'timestamp', datetime(2023, 8, 1)),
        'updated_at': (1, 'timestamp', datetime(2024, 5, 1)),
        'deleted_at': (2, 'timestamp', datetime(2023, 12, 1)),
        'birthdate': (3, 'date', datetime(1985, 7, 1)),
    }
    ordered_row = guess_datetime_order(row)
    assert len(ordered_row) == len(row)

    check = [parse(item) for item in ordered_row]
    assert check[0] < check[1] < check[2], 'Datetime order is incorrect'


# Test for guess_and_generate_fake_data


# Test for generate_fake_data
