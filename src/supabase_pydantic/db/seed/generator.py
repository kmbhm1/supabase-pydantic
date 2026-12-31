"""Generate seed rows that a database accepts: parents first, keys unique, and values typed for each column."""

import json
import logging
import re
from random import choice, randint, random, uniform
from typing import Any

from supabase_pydantic.db.database_type import DatabaseType
from supabase_pydantic.db.models import ColumnInfo, ForeignKeyInfo, TableInfo
from supabase_pydantic.db.seed.fake import faker, guess_and_generate_fake_data, guess_datetime_order

# Get Logger
logger = logging.getLogger(__name__)


# Maximum number of rows to generate
MAX_ROWS = 200

TEXT_TYPES = {
    'text',
    'varchar',
    'character varying',
    'char',
    'character',
    'name',
    'citext',
    'tinytext',
    'mediumtext',
    'longtext',
}
BINARY_TYPES = {'binary', 'varbinary', 'tinyblob', 'blob', 'mediumblob', 'longblob'}
# Largest value to generate for each integer type
INTEGER_LIMITS = {
    'tinyint': 127,
    'smallint': 32_000,
    'int2': 32_000,
    'oid': 100_000,
    'mediumint': 100_000,
    'int': 100_000,
    'int4': 100_000,
    'integer': 100_000,
    'bigint': 100_000,
    'int8': 100_000,
}
RANGE_VALUES = {
    'int4range': '[1,10)',
    'int8range': '[1,10)',
    'numrange': '[1.5,9.5)',
    'daterange': '[2020-01-01,2021-01-01)',
    'tsrange': '[2020-01-01 00:00:00,2021-01-01 00:00:00)',
    'tstzrange': '[2020-01-01 00:00:00+00,2021-01-01 00:00:00+00)',
}
# Words that Postgres or MySQL will not accept as bare identifiers
RESERVED_WORDS = frozenset(
    """
    all analyse analyze and any array as asc asymmetric authorization between bigint binary blob both by case
    cast change char check collate collation column concurrently condition constraint convert create cross
    current current_catalog current_date current_role current_schema current_time current_timestamp current_user
    database databases default deferrable delete desc describe distinct div do double drop dual each else end
    except exists explain false fetch float for force foreign freeze from full fulltext function grant group
    groups having if ignore ilike in index initially inner insert int integer intersect interval into is isnull
    join key keys kill lateral leading left like limit load localtime localtimestamp lock long match mod natural
    not notnull null numeric of offset on only optimize option or order outer over overlaps partition placing
    precision primary procedure range rank read recursive references regexp release rename replace require
    restrict return returning revoke right row rows schema select session_user set show similar smallint some
    spatial sql ssl starting symmetric system table tablesample then to trailing trigger true union unique
    unlock unsigned update usage use user using values varchar variadic varying verbose view when where window
    with write xor
    """.split()
)
# Returned for a column with no value to offer
NO_VALUE = object()


class SeedRows(list):
    """The header and rows for one table, and whether its identity columns are being written explicitly."""

    overriding_identity: bool = False


class SqlExpression(str):
    """SQL to write as it is, rather than as a quoted value."""


def random_num_rows() -> int:
    """Generate a random number of rows."""
    return randint(10, MAX_ROWS)


def quote_identifier(name: str, database_type: DatabaseType = DatabaseType.POSTGRES) -> str:
    """Quote a table or column name if SQL would not read it as written."""
    if re.fullmatch(r'[a-z_][a-z0-9_]*', name) and name not in RESERVED_WORDS:
        return name
    mark = '`' if database_type == DatabaseType.MYSQL else '"'
    return f'{mark}{name.replace(mark, mark * 2)}{mark}'


def sql_column_name(column: ColumnInfo, database_type: DatabaseType = DatabaseType.POSTGRES) -> str:
    """Return the column's database name, ready to use in SQL."""
    return quote_identifier(column.alias or column.name, database_type)


def sql_table_name(table: TableInfo, database_type: DatabaseType = DatabaseType.POSTGRES) -> str:
    """Return the table's name, qualified when a Postgres table is outside the public schema."""
    name = quote_identifier(table.name, database_type)
    if database_type == DatabaseType.MYSQL or table.schema == 'public':
        return name
    return f'{quote_identifier(table.schema, database_type)}.{name}'


def sql_literal(value: Any, database_type: DatabaseType = DatabaseType.POSTGRES) -> str:
    """Write a Python value as a SQL literal. Lists become Postgres array literals."""
    if isinstance(value, SqlExpression):
        return value
    if value is None:
        return 'NULL'
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, int | float):
        return str(value)
    if isinstance(value, list):
        elements = (str(v).replace('\\', '\\\\').replace('"', '\\"') for v in value)
        value = '{' + ','.join(f'"{e}"' for e in elements) + '}'
    text = str(value).replace("'", "''")
    # MySQL also treats a backslash as an escape character
    if database_type == DatabaseType.MYSQL:
        text = text.replace('\\', '\\\\')
    return f"'{text}'"


def random_value(column: ColumnInfo, data_type: str | None = None) -> Any:
    """Return a value of the column's type, or NO_VALUE if the type is not supported."""
    data_type = (data_type or column.post_gres_datatype).lower()

    if data_type == 'array' or data_type.endswith('[]'):
        element = (column.array_element_type or data_type).removesuffix('[]').lstrip('_').strip('"')
        value = random_value(column, element.removesuffix('[]'))
        return NO_VALUE if value is NO_VALUE else [value]

    values = column.enum_info.values if column.enum_info else column.user_defined_values
    if values:
        return choice(values)
    if members := column.set_members():
        return choice(members)
    if width := column.bit_width():
        return randint(0, 2 ** min(width, 31) - 1)
    if data_type in BINARY_TYPES:
        return faker.lexify('?' * min(column.max_length or 8, 8))

    if data_type in TEXT_TYPES:
        text = str(guess_and_generate_fake_data(column.name) or faker.sentence())
        return text[: column.max_length] if column.max_length else text
    if data_type in INTEGER_LIMITS:
        return randint(1, INTEGER_LIMITS[data_type])
    if data_type in ('numeric', 'decimal', 'real', 'float', 'double', 'double precision', 'money'):
        # Precision is not introspected, so stay small enough for narrow columns
        return round(uniform(1, 9), 2)

    makers: dict[str, Any] = {
        'boolean': lambda: random() < 0.5,
        'uuid': faker.uuid4,
        'date': faker.date,
        'datetime': lambda: str(faker.date_time()),
        'timestamp': lambda: str(faker.date_time()),
        'timestamp without time zone': lambda: str(faker.date_time()),
        'timestamp with time zone': lambda: str(faker.date_time()),
        'time': faker.time,
        'time without time zone': faker.time,
        'time with time zone': faker.time,
        'year': lambda: randint(1970, 2030),
        'interval': lambda: f'{randint(1, 30)} days',
        'json': lambda: json.dumps({'value': faker.word()}),
        'jsonb': lambda: json.dumps({'value': faker.word()}),
        'bytea': lambda: '\\x' + faker.hexify('^^^^^^^^'),
        'inet': faker.ipv4,
        'cidr': lambda: f'10.{randint(0, 255)}.{randint(0, 255)}.0/24',
        'macaddr': faker.mac_address,
        'xml': lambda: f'<a>{faker.word()}</a>',
        'tsvector': faker.word,
        **{name: (lambda literal=literal: literal) for name, literal in RANGE_VALUES.items()},
    }
    return makers[data_type]() if data_type in makers else NO_VALUE


def unique_keys(table: TableInfo) -> list[list[str]]:
    """Return the groups of columns whose combined values may not repeat."""
    keys = [
        list(c.columns) for c in table.constraints if c.constraint_type() in ('PRIMARY KEY', 'UNIQUE') and c.columns
    ]
    if not any(c.constraint_type() == 'PRIMARY KEY' for c in table.constraints):
        primary = [c.name for c in table.columns if c.primary]
        keys += [primary] if primary else []
    covered = {name for key in keys for name in key}
    return keys + [[c.name] for c in table.columns if c.is_unique and c.name not in covered]


def insert_order(tables: list[TableInfo]) -> list[TableInfo]:
    """Order tables so that each comes after the tables it references, as far as cycles allow."""
    pending = {(t.schema, t.name): t for t in tables if t.table_type != 'VIEW'}
    ordered: list[TableInfo] = []

    def _unmet(table: TableInfo) -> list[ForeignKeyInfo]:
        return [
            fk
            for fk in table.foreign_keys
            if not fk.is_reverse
            and (parent := (fk.foreign_table_schema, fk.foreign_table_name)) in pending
            and parent != (table.schema, table.name)
        ]

    def _cost(table: TableInfo) -> tuple[int, int, str]:
        unmet = _unmet(table)
        required = {c.name for c in table.columns if not c.is_nullable}
        # A cycle is broken where the missing references can be left NULL
        return sum(fk.column_name in required for fk in unmet), len(unmet), table.name

    while pending:
        table = min(pending.values(), key=_cost)
        ordered.append(pending.pop((table.schema, table.name)))
    return ordered


def _foreign_keys(table: TableInfo) -> list[list[ForeignKeyInfo]]:
    """Group a table's own foreign keys by constraint."""
    grouped: dict[str, dict[str, ForeignKeyInfo]] = {}
    for fk in table.foreign_keys + table.external_foreign_keys:
        if not fk.is_reverse:
            grouped.setdefault(fk.constraint_name, {}).setdefault(fk.column_name, fk)
    return [list(columns.values()) for columns in grouped.values()]


def _lookup(fks: list[ForeignKeyInfo], database_type: DatabaseType) -> dict[str, SqlExpression]:
    """Select the referenced values from a table that is not being seeded, e.g. auth.users.

    The same row is picked every time, so that the columns of a composite key agree and unique keys stop at one row.
    """
    names = [quote_identifier(fk.foreign_column_alias or fk.foreign_column_name, database_type) for fk in fks]
    schema, table = (
        quote_identifier(n, database_type) for n in (fks[0].foreign_table_schema, fks[0].foreign_table_name)
    )
    source = f'FROM {schema}.{table} ORDER BY {", ".join(names)} LIMIT 1'
    return {fk.column_name: SqlExpression(f'(SELECT {name} {source})') for fk, name in zip(fks, names)}


def _build_row(
    table: TableInfo,
    columns: list[ColumnInfo],
    generated: dict[tuple[str, str], list[dict[str, Any]]],
    database_type: DatabaseType,
) -> dict[str, Any] | None:
    """Build one row of raw values, or None if a required column cannot be filled."""
    key = (table.schema, table.name)
    by_name = {c.name: c for c in columns}
    row: dict[str, Any] = {}
    own_references: list[ForeignKeyInfo] = []

    for fks in _foreign_keys(table):
        if fks[0] in table.external_foreign_keys:
            row.update(_lookup(fks, database_type))
            continue
        parent = (fks[0].foreign_table_schema, fks[0].foreign_table_name)
        candidates = [
            r for r in generated.get(parent, []) if all(r.get(fk.foreign_column_name) is not None for fk in fks)
        ]
        if candidates:
            picked = choice(candidates)
            row.update({fk.column_name: picked[fk.foreign_column_name] for fk in fks})
        elif all(by_name[fk.column_name].is_nullable for fk in fks if fk.column_name in by_name):
            row.update({fk.column_name: None for fk in fks})
        elif parent == key:
            own_references.extend(fks)  # the first row of a required self-reference points at itself

    foreign = {fk.column_name for fks in _foreign_keys(table) for fk in fks}
    for column in columns:
        if column.name in row or any(fk.column_name == column.name for fk in own_references):
            continue
        value = NO_VALUE if column.name in foreign else random_value(column)
        # A value left as NO_VALUE is written as DEFAULT
        if value is NO_VALUE and not column.has_default:
            if not column.is_nullable:
                return None
            value = None
        row[column.name] = value

    for fk in own_references:
        if fk.foreign_column_name not in row:
            return None
        row[fk.column_name] = row[fk.foreign_column_name]
    return row


def _order_datetimes(columns: list[ColumnInfo], row: dict[str, Any], literals: list[str]) -> list[str]:
    """Make related timestamps plausible, e.g. created_at before updated_at."""
    described = {
        c.name: (i, c.post_gres_datatype if row[c.name] is not None else '', literals[i]) for i, c in enumerate(columns)
    }
    ordered: list[str] = guess_datetime_order(described)
    return ordered


def generate_seed_data(
    tables: list[TableInfo], database_type: DatabaseType = DatabaseType.POSTGRES
) -> dict[str, SeedRows]:
    """Generate seed data for the tables.

    Args:
        tables: The tables of one schema. Views are skipped.
        database_type: The database the SQL will run on.

    Returns:
        SQL table names mapped to a header of column names followed by rows of SQL literals, in insert order.
    """
    seed_data: dict[str, SeedRows] = {}
    generated: dict[tuple[str, str], list[dict[str, Any]]] = {}

    for table in insert_order(tables):
        key = (table.schema, table.name)
        columns = [c for c in table.columns if not c.is_computed]  # computed columns cannot be inserted
        keys = unique_keys(table)
        seen: list[set[tuple[str, ...]]] = [set() for _ in keys]
        generated[key] = []
        rows = SeedRows([[sql_column_name(c, database_type) for c in columns]])
        rows.overriding_identity = database_type == DatabaseType.POSTGRES and any(c.is_identity for c in columns)

        target = random_num_rows()
        for _ in range(target * 3):
            if len(generated[key]) >= target:
                break
            row = _build_row(table, columns, generated, database_type)
            if row is None:
                continue

            # NULLs never collide
            values = [
                tuple(str(row[n]) for n in names) if all(row.get(n) is not None for n in names) else None
                for names in keys
            ]
            if any(v is not None and v in used for v, used in zip(values, seen)):
                continue
            for v, used in zip(values, seen):
                if v is not None:
                    used.add(v)

            generated[key].append(row)
            literals = [
                'DEFAULT' if row[c.name] is NO_VALUE else sql_literal(row[c.name], database_type) for c in columns
            ]
            rows.append(_order_datetimes(columns, row, literals))

        if len(rows) > 1:
            seed_data[sql_table_name(table, database_type)] = rows
        else:
            logger.warning(f'No seed data for {table.name}: a required column or reference cannot be filled')

    return seed_data
