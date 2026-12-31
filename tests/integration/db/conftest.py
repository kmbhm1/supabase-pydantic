"""Schemas the integration tests create for themselves, and drop afterwards."""

import os
from collections.abc import Iterator

import mysql.connector
import psycopg2
import pytest

POSTGRES_SCHEMA = 'sbp_integration'
# Holds a table and a type with the same names, which must not leak into the schema above
OTHER_SCHEMA = 'sbp_integration_other'

POSTGRES_TABLES = """
CREATE TYPE {s}.sbp_book_status AS ENUM ('draft', 'out-of-print');

CREATE TABLE {s}.authors (
    id serial PRIMARY KEY,
    name text NOT NULL,
    mentor_id integer REFERENCES {s}.authors (id),
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE {s}.profiles (author_id integer PRIMARY KEY REFERENCES {s}.authors (id), bio text);
CREATE TABLE {s}.books (
    id serial PRIMARY KEY,
    author_id integer NOT NULL REFERENCES {s}.authors (id),
    editor_id integer REFERENCES {s}.authors (id),
    title varchar(200) NOT NULL,
    status {s}.sbp_book_status NOT NULL DEFAULT 'draft',
    "type" text,
    labels text[],
    price money
);
CREATE TABLE {s}.tags (id uuid PRIMARY KEY DEFAULT gen_random_uuid(), label text UNIQUE NOT NULL);
CREATE TABLE {s}.book_tags (
    book_id integer REFERENCES {s}.books (id),
    tag_id uuid REFERENCES {s}.tags (id),
    PRIMARY KEY (book_id, tag_id)
);
CREATE TABLE {s}.regions (country text, code text, PRIMARY KEY (country, code));
CREATE TABLE {s}.cities (
    id bigserial PRIMARY KEY,
    country text NOT NULL,
    region_code text NOT NULL,
    FOREIGN KEY (country, region_code) REFERENCES {s}.regions (country, code)
);
CREATE TABLE {s}.audit_log (message text);
CREATE VIEW {s}.book_titles AS SELECT id, title FROM {s}.books;
CREATE TABLE {s}.oddities (
    id serial PRIMARY KEY,
    qty integer NOT NULL,
    doubled integer NOT NULL GENERATED ALWAYS AS (qty * 2) STORED,
    metadata jsonb,
    registry text,
    "class" text,
    "Mixed Case" text,
    "with-dash" text,
    "1st" text,
    "_hidden" text,
    span int4range
);
CREATE TABLE {s}."Members" (
    id int GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    "order" integer NOT NULL,
    account_id integer NOT NULL REFERENCES sbp_integration_other.accounts (id)
);
"""

OTHER_TABLES = """
CREATE TYPE {s}.sbp_book_status AS ENUM ('elsewhere');
CREATE TABLE {s}.books (id serial PRIMARY KEY, status {s}.sbp_book_status);
CREATE TABLE {s}.accounts (id serial PRIMARY KEY);
INSERT INTO {s}.accounts DEFAULT VALUES;
"""

MYSQL_TABLES = [
    """CREATE TABLE authors (
        id int AUTO_INCREMENT PRIMARY KEY,
        name varchar(100) NOT NULL,
        mentor_id int,
        created_at timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (mentor_id) REFERENCES authors (id)
    )""",
    """CREATE TABLE books (
        id int AUTO_INCREMENT PRIMARY KEY,
        author_id int NOT NULL,
        title varchar(200) NOT NULL,
        status enum('draft', 'out-of-print') NOT NULL DEFAULT 'draft',
        FOREIGN KEY (author_id) REFERENCES authors (id)
    )""",
    'CREATE TABLE regions (country varchar(2), code varchar(8), PRIMARY KEY (country, code))',
    """CREATE TABLE cities (
        id bigint AUTO_INCREMENT PRIMARY KEY,
        country varchar(2) NOT NULL,
        region_code varchar(8) NOT NULL,
        FOREIGN KEY (country, region_code) REFERENCES regions (country, code)
    )""",
    """CREATE TABLE oddities (
        id int AUTO_INCREMENT PRIMARY KEY,
        qty int NOT NULL,
        doubled int AS (qty * 2) STORED NOT NULL,
        metadata text,
        `with-dash` text,
        `1st` text,
        flags set('a', 'it''s'),
        mask bit(4),
        `order` int NOT NULL DEFAULT 0
    )""",
]
MYSQL_TABLE_NAMES = ['oddities', 'cities', 'books', 'regions', 'authors']


@pytest.fixture
def postgres_schema_url() -> Iterator[str]:
    """Create the Postgres test schema and yield the database URL."""
    url = os.environ.get('TEST_DB_URL', 'postgresql://postgres:postgres@localhost:5432/postgres')

    def _run(sql: str) -> None:
        connection = psycopg2.connect(url)
        try:
            with connection, connection.cursor() as cursor:
                cursor.execute(sql)
        finally:
            connection.close()

    drop = f'DROP SCHEMA IF EXISTS {POSTGRES_SCHEMA}, {OTHER_SCHEMA} CASCADE'
    _run(drop)
    _run(f'CREATE SCHEMA {OTHER_SCHEMA};' + OTHER_TABLES.format(s=OTHER_SCHEMA))
    _run(f'CREATE SCHEMA {POSTGRES_SCHEMA};' + POSTGRES_TABLES.format(s=POSTGRES_SCHEMA))
    yield url
    _run(drop)


@pytest.fixture
def mysql_schema() -> Iterator[dict[str, str]]:
    """Create the MySQL test tables and yield the connection settings."""
    settings = {
        'host': os.environ.get('TEST_MYSQL_HOST', 'localhost'),
        'port': os.environ.get('TEST_MYSQL_PORT', '3306'),
        'database': os.environ.get('TEST_MYSQL_DB_NAME', 'test'),
        'user': os.environ.get('TEST_MYSQL_USER', 'root'),
        'password': os.environ.get('TEST_MYSQL_PASS', 'mysql'),
    }

    def _run(statements: list[str]) -> None:
        connection = mysql.connector.connect(**{**settings, 'port': int(settings['port'])})
        try:
            cursor = connection.cursor()
            for statement in statements:
                cursor.execute(statement)
            connection.commit()
        finally:
            connection.close()

    # Fails rather than dropping if the database already holds tables with these names
    _run(MYSQL_TABLES)
    yield settings
    _run([f'DROP TABLE {name}' for name in MYSQL_TABLE_NAMES])
