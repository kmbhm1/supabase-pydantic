import re
from typing import Any

from inflection import pluralize, singularize

from supabase_pydantic.core.constants import WriterClassType
from supabase_pydantic.core.models import EnumInfo
from supabase_pydantic.core.writers.abstract import AbstractClassWriter, AbstractFileWriter, get_section_comment
from supabase_pydantic.db.database_type import DatabaseType
from supabase_pydantic.db.models import ColumnInfo, ForeignKeyInfo, SortedColumns, TableInfo
from supabase_pydantic.utils.types import get_sqlalchemy_v2_type

# Postgres range types and the Python type of their bounds, with the import it needs
RANGE_BOUNDS = {
    'int4range': ('int', None),
    'int8range': ('int', None),
    'numrange': ('Decimal', 'from decimal import Decimal'),
    'daterange': ('datetime.date', 'import datetime'),
    'tsrange': ('datetime.datetime', 'import datetime'),
    'tstzrange': ('datetime.datetime', 'import datetime'),
}


def column_type(c: ColumnInfo, database_type: DatabaseType) -> tuple[str, str, list[str]]:
    """Return the SQLAlchemy type expression, the Python type, and the imports they need."""
    db_type = c.post_gres_datatype.lower()
    is_array = db_type == 'array' or db_type.endswith('[]')

    if is_array:
        element = (c.array_element_type or db_type.removesuffix('[]')).removesuffix('[]').lstrip('_').strip('"')
        element_column = ColumnInfo(name=c.name, post_gres_datatype=element, datatype=element, enum_info=c.enum_info)
        sql, python, imports = column_type(element_column, database_type)
        return f'ARRAY({sql})', f'list[{python}]', [*imports, 'from sqlalchemy.dialects.postgresql import ARRAY']

    if c.enum_info is not None:
        enum_class = c.enum_info.python_class_name()
        sql = f'Enum(*[e.value for e in {enum_class}], name="{c.enum_info.name}", schema="{c.enum_info.schema}")'
        return sql, 'str', ['from sqlalchemy import Enum']

    if db_type in RANGE_BOUNDS:
        bound, bound_import = RANGE_BOUNDS[db_type]
        imports = [f'from sqlalchemy.dialects.postgresql import {name}' for name in (db_type.upper(), 'Range')]
        return db_type.upper(), f'Range[{bound}]', imports + ([bound_import] if bound_import else [])

    if members := c.set_members():
        arguments = ', '.join(repr(m) for m in members)
        return f'SET({arguments})', 'set[str]', ['from sqlalchemy.dialects.mysql import SET']
    # A single bit is a boolean; wider ones are integers
    if (width := c.bit_width()) and width > 1:
        return f'BIT({width})', 'int', ['from sqlalchemy.dialects.mysql import BIT']

    # Drivers return money as formatted text, and SQLAlchemy cannot read it as a number
    if db_type == 'money':
        return 'String', 'str', ['from sqlalchemy import String']
    if db_type == 'character':
        db_type = 'char'

    sql, python, import_stmt = get_sqlalchemy_v2_type(
        db_type, database_type=database_type, default=('String,str', 'from sqlalchemy import String')
    )
    imports = import_stmt.split('\n') if import_stmt else []
    # Geometric types have no SQLAlchemy type; drivers hand them over as text
    if sql == 'None':
        return 'String', 'str', ['from sqlalchemy import String']
    if sql.lower() == 'uuid':
        sql = 'UUID(as_uuid=True)'
    elif 'with time zone' in db_type and python == 'datetime.datetime':
        sql = 'TIMESTAMP(timezone=True)'
        imports.append('from sqlalchemy.dialects.postgresql import TIMESTAMP')
    return sql, python, imports


def attribute_name(name: str) -> str:
    """Rename columns that would clash with attributes of SQLAlchemy's declarative base."""
    return f'field_{name}' if name in ('metadata', 'registry') else name


def needs_fetched_default(c: ColumnInfo) -> bool:
    """Whether the column has a database default the ORM must be told about."""
    if not c.has_default or c.is_identity:
        return False
    # SQLAlchemy already handles serial primary keys
    return not (c.primary and str(c.default).startswith('nextval('))


# FastAPI


class SqlAlchemyFastAPIClassWriter(AbstractClassWriter):
    def __init__(
        self,
        table: TableInfo,
        class_type: WriterClassType = WriterClassType.BASE,
        null_defaults: bool = False,
        singular_names: bool = False,
        database_type: DatabaseType = DatabaseType.POSTGRES,
        tables: dict[tuple[str, str], TableInfo] | None = None,
        relationships: list[str] | None = None,
    ):
        """Set up the writer.

        Args:
            table: The table to write.
            class_type: Which variant of the model to write.
            null_defaults: Whether to make every column nullable.
            singular_names: Whether to singularize class names.
            database_type: The source database.
            tables: Every table in the output file, keyed by (schema, name). When given, foreign keys
                pointing outside the file are left out.
            relationships: Relationship lines for this class, built from the whole schema.
        """
        super().__init__(table, class_type, null_defaults, singular_names, database_type)
        self.tables = tables
        self.relationships = relationships or []
        self._tname = self._generate_class_name(self.table.name)
        # Access schema from the table object
        self.schema = self.table.schema
        self.separated_columns: SortedColumns = self.table.sort_and_separate_columns(
            separate_nullable=True, separate_primary_key=True
        )

    def write_name(self) -> str:
        """Method to generate the header for the base class."""
        base_name = self._tname
        result: str = base_name

        # Add appropriate suffix for different model types
        if self.class_type == WriterClassType.INSERT:
            result = f'{base_name}Insert'
        elif self.class_type == WriterClassType.UPDATE:
            result = f'{base_name}Update'
        elif self.class_type == WriterClassType.BASE:
            result = base_name
        else:
            result = base_name

        return result

    def write_metaclass(self, metaclasses: list[str] | None = None) -> str | None:
        """Method to generate the metaclasses for the class."""
        return 'Base'

    def write_docs(self) -> str:
        """Method to generate class documentation."""
        # Base class
        tablename_str = ''

        if self.class_type in [WriterClassType.BASE, WriterClassType.BASE_WITH_PARENT]:
            qualifier = 'base class'
            if self.schema != 'public':
                tablename_str = f'{self.schema}.{self.table.name}'
            else:
                tablename_str = f'{self.table.name}'

        # Derived classes that support CRUD operations
        elif self.class_type == WriterClassType.INSERT:
            qualifier = 'Insert model'
            tablename_str = f'\n\n\t# Use this model for inserting new records into {self.table.name} table.\n'
            tablename_str += '\t# Auto-generated and identity fields are excluded.\n'
            tablename_str += '\t# Fields with defaults are optional.\n'
            primary_keys = [c.name for c in self.table.columns if c.primary]
            if primary_keys:
                tablename_str += f'\t# Primary key field(s): {", ".join(primary_keys)}\n'
            required_fields = [
                c.name
                for c in self.table.columns
                if not (c.is_nullable or c.has_default or c.is_identity or c.is_generated or c.is_computed)
            ]
            if required_fields:
                tablename_str += f'\t# Required fields: {", ".join(required_fields)}'
        elif self.class_type == WriterClassType.UPDATE:
            qualifier = 'Update model'
            tablename_str = f'\n\n\t# Use this model for updating existing records in {self.table.name} table.\n'
            tablename_str += '\t# All fields are optional to support partial updates.\n'
            primary_keys = [c.name for c in self.table.columns if c.primary]
            if primary_keys:
                pk_str = ', '.join(primary_keys)
                tablename_str += f'\t# Primary key field(s) should be used to identify records: {pk_str}'
        else:
            qualifier = 'model'

        if self.class_type in [WriterClassType.BASE, WriterClassType.BASE_WITH_PARENT]:
            table_comment = '' if not tablename_str else '\n\n\t# Class for table: ' + tablename_str
            return f'\n\t"""{self._tname} {qualifier}."""{table_comment}'
        else:
            return f'\n\t"""{self._tname} {qualifier}."""{tablename_str}'

    def write_column(self, c: ColumnInfo) -> str:
        """Method to generate column definition for the class."""
        # Skip auto-generated fields for Insert and Update models
        if (self.class_type in [WriterClassType.INSERT, WriterClassType.UPDATE]) and (c.is_identity or c.is_computed):
            return ''

        # A column whose name clashes with a Python name keeps its database name.
        db_name = c.alias or c.name
        is_derived = self.class_type in [WriterClassType.INSERT, WriterClassType.UPDATE]

        base_type, pyth_type, _ = column_type(c, self.database_type)
        attribute = attribute_name(c.name)

        # For Update models, all fields are optional
        force_optional = self.class_type == WriterClassType.UPDATE

        # For Insert models, fields with defaults or auto-generated are optional
        if self.class_type == WriterClassType.INSERT and (c.has_default or c.is_generated):
            force_optional = True

        # Determine if type should be nullable
        make_nullable = c.is_nullable or self._null_defaults or force_optional
        col_dtype = f'{pyth_type}' + (' | None' if make_nullable else '')

        if is_derived:
            if db_name != attribute:
                return f"{attribute}: Mapped[{col_dtype}] = __table__.c['{db_name}']"
            return f'{attribute}: Mapped[{col_dtype}]'

        positional = [f'"{db_name}"'] if db_name != attribute else []
        positional.append(base_type)
        positional.extend(f'ForeignKey("{target}")' for target in self._foreign_key_targets(c))

        field_values = dict()
        if c.primary:
            field_values['primary_key'] = 'True'
        # Otherwise the ORM sends NULL (or demands a key) instead of letting the database fill it in
        if needs_fetched_default(c) or c.is_computed:
            field_values['server_default'] = 'FetchedValue()'
        if c.is_computed:
            field_values['server_onupdate'] = 'FetchedValue()'
        if c.is_unique:
            field_values['unique'] = 'True'
        # Always add nullable property if applicable
        if make_nullable:
            field_values['nullable'] = 'True'

        arguments = positional + [f'{k}={v}' for k, v in field_values.items()]
        return f'{attribute}: Mapped[{col_dtype}] = mapped_column({", ".join(arguments)})'

    def _foreign_keys_by_constraint(self) -> dict[str, list[ForeignKeyInfo]]:
        """Group this table's own foreign keys by constraint, skipping targets outside the file."""
        grouped: dict[str, list[ForeignKeyInfo]] = {}
        for fk in self.table.foreign_keys + self.table.external_foreign_keys:
            if fk.is_reverse:
                continue
            if self.tables is not None and (fk.foreign_table_schema, fk.foreign_table_name) not in self.tables:
                continue
            columns = grouped.setdefault(fk.constraint_name, [])
            if all(fk.column_name != other.column_name for other in columns):
                columns.append(fk)
        return grouped

    def _target_name(self, fk: ForeignKeyInfo) -> str:
        """Return the schema-qualified database name of the column a foreign key points at."""
        column_name = fk.foreign_column_alias or fk.foreign_column_name
        target = (self.tables or {}).get((fk.foreign_table_schema, fk.foreign_table_name))
        if target is not None:
            column_name = next(
                (c.alias or c.name for c in target.columns if c.name == fk.foreign_column_name), column_name
            )
        return f'{fk.foreign_table_schema}.{fk.foreign_table_name}.{column_name}'

    def _foreign_key_targets(self, c: ColumnInfo) -> list[str]:
        """Return the targets of the single-column foreign keys on a column."""
        return [
            self._target_name(fks[0])
            for fks in self._foreign_keys_by_constraint().values()
            if len(fks) == 1 and fks[0].column_name == c.name
        ]

    def write_primary_keys(self) -> str | None:
        """Method to generate primary key definitions for the class."""
        cols = [self.write_column(c) for c in self.separated_columns.primary_keys]
        return AbstractClassWriter.column_section('Primary Keys', cols) if len(cols) > 0 else None

    def write_primary_columns(self) -> str | None:
        """Method to generate column definitions for the class."""
        cols = [self.write_column(c) for c in self.separated_columns.non_nullable + self.separated_columns.nullable]
        if len(cols) == 0:
            return None
        result: str = AbstractClassWriter.column_section('Columns', cols)
        return result

    def write_table_args(self) -> str | None:
        """Method to generate table arguments for the class.

        This method handles the table-level arguments like PrimaryKeyConstraint and schema.
        Originally part of write_foreign_columns, this was split out for better separation of concerns.
        """
        # Insert and Update models share the base class's table
        if self.class_type in [WriterClassType.INSERT, WriterClassType.UPDATE]:
            return None

        # Collect table arguments
        table_args = []

        # Add primary key constraints
        for con in self.table.constraints:
            if con.constraint_type() == 'PRIMARY KEY':
                primary_cols = ', '.join([f"'{self._db_name(c)}'" for c in con.columns])
                name_str = f"name='{con.constraint_name}'"
                table_args.append(f'PrimaryKeyConstraint({primary_cols}, {name_str}),')

        # Composite foreign keys cannot be declared column by column
        for name, fks in self._foreign_keys_by_constraint().items():
            if len(fks) > 1:
                local = ', '.join(f"'{self._db_name(fk.column_name)}'" for fk in fks)
                remote = ', '.join(f"'{self._target_name(fk)}'" for fk in fks)
                table_args.append(f"ForeignKeyConstraint([{local}], [{remote}], name='{name}'),")

        # Use the actual schema from the table info instead of hardcoding 'public'
        table_args.append(f"{{ 'schema': '{self.schema}' }}")

        table_args_str = '\t# Table Args\n\t__table_args__ = (\n'
        table_args_str += '\n'.join([f'\t\t{a}' for a in table_args]) + '\n\t)'
        return table_args_str

    def _db_name(self, column_name: str) -> str:
        """Return the database name of one of this table's columns."""
        return next((c.alias or c.name for c in self.table.columns if column_name in (c.name, c.alias)), column_name)

    def write_table_name(self) -> str:
        """Method to bind the class to its table."""
        if self.class_type in [WriterClassType.INSERT, WriterClassType.UPDATE]:
            return f'\t__table__ = {self._tname}.__table__'
        return f"\t__tablename__ = '{self.table.name}'"

    def write_mapper_args(self) -> str | None:
        """SQLAlchemy cannot map a class without a primary key, so name one for tables and views lacking it."""
        if not self.table.columns or any(c.primary for c in self.table.columns):
            return None
        # JSON and array values cannot be part of an identity key
        usable = [
            c
            for c in self.table.columns
            if 'json' not in c.post_gres_datatype.lower()
            and not c.post_gres_datatype.lower().endswith('[]')
            and c.post_gres_datatype.lower() != 'array'
        ]
        if self.class_type in [WriterClassType.INSERT, WriterClassType.UPDATE]:
            usable = [c for c in usable if not c.is_identity]
            names = [f"__table__.c['{c.alias or c.name}']" for c in usable or self.table.columns]
        else:
            names = [attribute_name(c.name) for c in usable or self.table.columns]
        return (
            '\t# No primary key in the database: rows are identified by their column values.\n'
            f"\t__mapper_args__ = {{'primary_key': [{', '.join(names)}]}}"
        )

    def write_relationships(self) -> str | None:
        """Method to generate relationship definitions for the class."""
        if self.class_type in [WriterClassType.INSERT, WriterClassType.UPDATE] or not self.relationships:
            return None
        return '\t# Relationships\n' + '\n'.join(f'\t{r}' for r in self.relationships)

    def write_operational_class(self) -> str | None:
        """Method to generate operational class definitions."""
        return None

    def write_foreign_columns(self, use_base: bool = False) -> str | None:
        """Method to generate foreign column definitions for the class.

        DEVELOPER NOTE:
        This method is deprecated and only maintained for test compatibility.
        Its functionality has been split into two more focused methods:
        - write_table_args: Handles table-level arguments
        - write_relationships: Handles SQLAlchemy relationship definitions

        New code should use write_table_args() and write_relationships() directly instead.
        This method may be removed in a future version.
        """
        sections = []
        table_args = self.write_table_args()
        relationships = self.write_relationships()

        if table_args:
            sections.append(table_args)
        if relationships:
            sections.append(relationships)

        result = '\n\n'.join(sections) if sections else None
        return result + '\n' if result else None

    def write_columns(self, add_fk: bool = False) -> str:
        """Method to generate column definitions for the class."""
        keys = self.write_primary_keys()
        cols = self.write_primary_columns()

        columns = [x for x in [keys, cols] if x is not None]
        result = '\n\n'.join(columns)
        return result + '\n' if result else ''

    def write_class(self, add_fk: bool = False) -> str:
        """Method to generate the class definition."""
        name = self.write_name()
        metaclass = self.write_metaclass()
        docs = self.write_docs()
        cols = self.write_columns(add_fk)
        relationships = self.write_relationships()
        table_args = self.write_table_args()

        # Build class definition
        parts = []

        # Class declaration
        class_decl = f'class {name}'
        if metaclass is not None:
            class_decl += f'({metaclass})'
        class_decl += ':'
        class_decl += docs or '\n\t"""Base class."""'
        parts.append(class_decl)

        # Add extra newline for better spacing
        parts.append('')
        parts.append(self.write_table_name())
        parts.append('')

        # Class body
        if cols is not None:
            parts.append(cols.rstrip())  # Remove trailing newlines
        if relationships is not None:
            # Add extra spacing before relationships
            parts.append('')  # Empty line for spacing
            parts.append(relationships.rstrip())  # Remove trailing newlines
        if table_args is not None:
            # Add extra spacing before table args
            parts.append('')  # Empty line for spacing
            parts.append(table_args.rstrip())  # Remove trailing newlines
        mapper_args = self.write_mapper_args()
        if mapper_args is not None:
            parts.append('')
            parts.append(mapper_args)

        return '\n'.join(parts)


class SqlAlchemyFastAPIWriter(AbstractFileWriter):
    def __init__(
        self,
        tables: list[TableInfo],
        file_path: str,
        writer: type[AbstractClassWriter] = SqlAlchemyFastAPIClassWriter,
        add_null_parent_classes: bool = False,
        singular_names: bool = False,
        database_type: DatabaseType = DatabaseType.POSTGRES,
    ):
        super().__init__(tables, file_path, writer, add_null_parent_classes, singular_names, database_type)

    def write(self) -> str:
        """Override the base write method to handle newlines correctly."""
        parts = [
            self.write_imports(),
            self.write_custom_classes(),
            self.write_base_classes(),
            self.write_operational_classes(),
        ]
        result: str = self.jstr.join(p for p in parts if p is not None)
        return result

    def write_imports(self) -> str:
        """Method to generate the imports for the file."""
        imports = {
            'from __future__ import annotations',
            '',
            'from sqlalchemy import ForeignKey',
            'from sqlalchemy.orm import DeclarativeBase',
            'from sqlalchemy.orm import Mapped',
            'from sqlalchemy.orm import mapped_column',
            'from sqlalchemy.orm import relationship',
        }
        if any(len(t.primary_key()) > 0 for t in self.tables):
            imports.add('from sqlalchemy import PrimaryKeyConstraint')
        if any(len(fks) > 1 for t in self.tables for fks in self._composite_keys(t)):
            imports.add('from sqlalchemy import ForeignKeyConstraint')
        if any(needs_fetched_default(c) or c.is_computed for t in self.tables for c in t.columns):
            imports.add('from sqlalchemy import FetchedValue')
        if any(c.enum_info is not None for t in self.tables for c in t.columns):
            imports.add('from enum import Enum as PyEnum')

        if self._external_tables():
            imports.update(['from sqlalchemy import Column', 'from sqlalchemy import Table'])

        for table in self.tables:
            for column in table.columns:
                imports.update(column_type(column, self.database_type)[2])

        return '\n'.join(sorted(imports))

    def _external_tables(self) -> dict[tuple[str, str], TableInfo]:
        """Describe the tables in other schemas that foreign keys here point at, with the referenced columns only."""
        local = {(t.schema, t.name) for t in self.tables}
        external: dict[tuple[str, str], TableInfo] = {}
        for table in self.tables:
            by_name = {c.name: c for c in table.columns}
            for fk in table.foreign_keys + table.external_foreign_keys:
                key = (fk.foreign_table_schema, fk.foreign_table_name)
                if fk.is_reverse or key in local or fk.column_name not in by_name:
                    continue
                target = external.setdefault(key, TableInfo(name=key[1], schema=key[0], columns=[]))
                if all(c.name != fk.foreign_column_name for c in target.columns):
                    # A referenced column has the type of the column that references it
                    source = by_name[fk.column_name]
                    target.columns.append(
                        ColumnInfo(
                            name=fk.foreign_column_name,
                            alias=fk.foreign_column_alias,
                            post_gres_datatype=source.post_gres_datatype,
                            datatype=source.datatype,
                            enum_info=source.enum_info,
                            array_element_type=source.array_element_type,
                            type_definition=source.type_definition,
                        )
                    )
        return external

    def _known_tables(self) -> dict[tuple[str, str], TableInfo]:
        """Return every table a foreign key in this file can point at."""
        return {**self._external_tables(), **{(t.schema, t.name): t for t in self.tables}}

    def _external_table_declarations(self) -> list[str]:
        """Declare the other schemas' tables, so that SQLAlchemy can resolve the foreign keys."""
        declarations = []
        for (schema, name), table in sorted(self._external_tables().items()):
            columns = ''.join(
                f"    Column('{c.alias or c.name}', {column_type(c, self.database_type)[0]}),\n" for c in table.columns
            )
            declarations.append(
                f"Table(\n    '{name}',\n    Base.metadata,\n{columns}    schema='{schema}',\n"
                "    info={'skip_autogenerate': True},\n)"
            )
        return declarations

    def _composite_keys(self, table: TableInfo) -> list[list[ForeignKeyInfo]]:
        """Group a table's own foreign keys by constraint, keeping targets that are in this file."""
        known = self._known_tables()
        grouped: dict[str, dict[str, ForeignKeyInfo]] = {}
        for fk in table.foreign_keys + table.external_foreign_keys:
            if not fk.is_reverse and (fk.foreign_table_schema, fk.foreign_table_name) in known:
                grouped.setdefault(fk.constraint_name, {}).setdefault(fk.column_name, fk)
        return [list(columns.values()) for columns in grouped.values()]

    def _class_writer_helper(
        self,
        comment_title: str,
        comments: list[str] = [],
        classes_override: list[str] = [],
        is_base: bool = True,
        **kwargs: Any,
    ) -> str:
        sxn = get_section_comment(comment_title, comments)
        classes = classes_override
        if len(classes_override) == 0:
            attr = 'write_class' if is_base else 'write_operational_class'

            def _method(t: TableInfo) -> Any:
                writer_instance = self._class_writer(t)
                return getattr(writer_instance, attr)

            if 'add_fk' in kwargs:
                classes = [_method(t)(add_fk=kwargs['add_fk']) for t in self.tables]
            else:
                classes = [_method(t)() for t in self.tables]

        result: str = self.join([sxn, *classes])
        return result

    def _class_writer(
        self, table: TableInfo, class_type: WriterClassType = WriterClassType.BASE
    ) -> AbstractClassWriter:
        """Build a class writer that knows about the other tables in the file."""
        return self.writer(
            table,
            class_type=class_type,
            database_type=self.database_type,
            singular_names=self.singular_names,
            tables=self._known_tables(),  # type: ignore[call-arg]  # SQLAlchemy writers only
            relationships=self._relationships().get((table.schema, table.name)),
        )

    def _relationships(self) -> dict[tuple[str, str], list[str]]:
        """Build both ends of every relationship from the foreign keys, so back_populates always match."""
        tables = {(t.schema, t.name): t for t in self.tables}
        lines: dict[tuple[str, str], list[str]] = {}
        taken = {key: {attribute_name(c.name) for c in t.columns} for key, t in tables.items()}

        def _unique(key: tuple[str, str], name: str) -> str:
            candidate, number = name, 1
            while candidate in taken[key]:
                candidate = f'{name}_rel' if number == 1 else f'{name}_rel{number}'
                number += 1
            taken[key].add(candidate)
            return candidate

        def _class(table: TableInfo) -> str:
            return str(SqlAlchemyFastAPIClassWriter(table, singular_names=self.singular_names)._tname)

        for key, child in sorted(tables.items()):
            grouped: dict[str, list] = {}
            for fk in child.foreign_keys:
                if not fk.is_reverse and (fk.foreign_table_schema, fk.foreign_table_name) in tables:
                    columns = grouped.setdefault(fk.constraint_name, [])
                    if all(fk.column_name != other.column_name for other in columns):
                        columns.append(fk)
            targets = [(fks[0].foreign_table_schema, fks[0].foreign_table_name) for fks in grouped.values()]

            for name, fks in sorted(grouped.items()):
                parent_key = (fks[0].foreign_table_schema, fks[0].foreign_table_name)
                parent = tables[parent_key]
                columns = [c for c in child.columns if c.name in {fk.column_name for fk in fks}]
                if len(columns) != len(fks) or not any(c.primary for c in child.columns + parent.columns):
                    continue
                if not any(c.primary for c in child.columns) or not any(c.primary for c in parent.columns):
                    continue

                primary = {c.name for c in child.columns if c.primary}
                one_to_one = {c.name for c in columns} == primary or (len(columns) == 1 and columns[0].is_unique)

                # author_id -> author; otherwise name it after the referenced table
                stem = re.sub(r'_id$', '', columns[0].name) if len(columns) == 1 else ''
                forward = stem if stem and stem != columns[0].name else singularize(parent.name.lower())
                forward = _unique(key, forward)

                backward = singularize(child.name.lower()) if one_to_one else pluralize(child.name.lower())
                if targets.count(parent_key) > 1 or parent_key == key:
                    backward = f'{backward}_as_{forward}'
                backward = _unique(parent_key, backward)

                child_class, parent_class = _class(child), _class(parent)
                foreign = ', '.join(f'{child_class}.{attribute_name(c.name)}' for c in columns)
                foreign = f'"[{foreign}]"'
                remote = ''
                if parent_key == key:
                    referenced = ', '.join(f'{parent_class}.{attribute_name(fk.foreign_column_name)}' for fk in fks)
                    remote = f', remote_side="[{referenced}]"'
                optional = ' | None' if any(c.is_nullable for c in columns) else ''

                lines.setdefault(key, []).append(
                    f'{forward}: Mapped[{parent_class}{optional}] = relationship('
                    f'"{parent_class}", foreign_keys={foreign}{remote}, back_populates="{backward}")'
                )
                back_type = f'{child_class} | None' if one_to_one else f'list[{child_class}]'
                lines.setdefault(parent_key, []).append(
                    f'{backward}: Mapped[{back_type}] = relationship('
                    f'"{child_class}", foreign_keys={foreign}, back_populates="{forward}")'
                )
        return lines

    def _collect_enum_infos(self) -> list[EnumInfo]:
        """Collect all unique enum infos from all tables."""
        enum_infos = {}
        for table in self.tables:
            for column in table.columns:
                if column.enum_info is not None:
                    enum_key = f'{column.enum_info.schema}.{column.enum_info.name}'
                    if enum_key not in enum_infos:
                        enum_infos[enum_key] = column.enum_info
        return list(enum_infos.values())

    def _generate_enum_classes(self) -> list[str]:
        """Generate Python enum classes for database enum types."""
        enum_classes: list[str] = []
        enum_infos = self._collect_enum_infos()

        if not enum_infos:
            return enum_classes

        for enum_info in enum_infos:
            class_name = enum_info.python_class_name()
            enum_class = [f'class {class_name}(PyEnum):', f'\t"""Enum for {enum_info.schema}.{enum_info.name}."""']

            # Add enum members
            members: set[str] = set()
            for value in enum_info.values:
                member_name = enum_info.python_member_name(value).upper()
                while member_name in members:
                    member_name += '_'
                members.add(member_name)
                enum_class.append(f'\t{member_name} = {value!r}')

            enum_classes.append('\n'.join(enum_class))
        return enum_classes

    def write_custom_classes(self, add_fk: bool = False) -> str:
        """Method to write the complete class definition."""
        classes = []

        # Generate enum classes first
        enum_classes = self._generate_enum_classes()
        if enum_classes:
            enums_section = get_section_comment('Enum Classes', ['Database enum types as Python classes'])
            classes.extend([enums_section] + enum_classes)

        # Add base class
        declarative_base_class = (
            'class Base(DeclarativeBase):\n\t"""Declarative Base Class."""\n\t# type_annotation_map = {}\n\n\tpass'
        )
        base_section = get_section_comment('Declarative Base', [])
        classes.extend([base_section, declarative_base_class])

        if external := self._external_table_declarations():
            comments = ['Only the columns referenced from this file, so that foreign keys resolve']
            classes.extend([get_section_comment('Tables in Other Schemas', comments), *external])

        return '\n\n'.join(classes)

    def write_base_classes(self) -> str:
        """Method to write the base classes."""
        return self._class_writer_helper('Base Classes')

    def write_operational_classes(self) -> str | None:
        """Method to write the operational classes.

        This includes Insert and Update models that follow the CRUD pattern.
        """
        # Generate Insert models
        insert_models = self._generate_crud_models(WriterClassType.INSERT, 'Insert Models')

        # Generate Update models
        update_models = self._generate_crud_models(WriterClassType.UPDATE, 'Update Models')

        # Combine them if any exist
        parts = []
        if insert_models:
            parts.append(insert_models)
        if update_models:
            parts.append(update_models)

        return '\n\n'.join(parts) if parts else None

    def _generate_crud_models(self, class_type: WriterClassType, title: str) -> str | None:
        """Helper method to generate CRUD models (Insert or Update)."""
        comments = []
        if class_type == WriterClassType.INSERT:
            comments.extend(
                [
                    'Models for inserting new records',
                    'These models exclude auto-generated fields and make fields with defaults optional',
                    'Use these models when creating new database entries',
                ]
            )
        elif class_type == WriterClassType.UPDATE:
            comments.extend(
                [
                    'Models for updating existing records',
                    'All fields are optional to support partial updates',
                    'Use these models for PATCH/PUT operations to modify existing records',
                ]
            )

        classes = []
        for table in self.tables:
            # Create writer with the specified class type
            writer = self._class_writer(table, class_type)
            class_def = writer.write_class()
            if class_def:
                classes.append(class_def)

        if not classes:
            return None

        return self._class_writer_helper(comment_title=title, comments=comments, classes_override=classes)
