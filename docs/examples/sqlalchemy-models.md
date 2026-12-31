# Working with SQLAlchemy Models

This guide demonstrates how to generate and use SQLAlchemy models with `supabase-pydantic`. The SQLAlchemy generator creates comprehensive ORM models that include Insert and Update variants for better type safety and validation.

## Prerequisites

You will need to have:

- Python 3.10 or higher
- A Supabase project or PostgreSQL database
- The `supabase-pydantic` package installed

## Generating SQLAlchemy Models

To generate SQLAlchemy models from your database:

```bash
$ sb-pydantic gen --type sqlalchemy --local
```

Or with a database URL:

```bash
$ sb-pydantic gen --type sqlalchemy --db-url postgresql://postgres:postgres@127.0.0.1:54322/postgres
```

### Customizing Output

You can customize the output directory and specify schemas:

```bash
$ sb-pydantic gen --type sqlalchemy --local --dir ./my_models --schema public --schema auth
```

## Generated Model Structure

The SQLAlchemy generator creates three types of models for each table:

1. **Base Models**: Complete table representation
2. **Insert Models**: For creating new records
3. **Update Models**: For modifying existing records

### Example Output

For a `users` table that references `organizations`, generated with `--singular-names` (without it, the classes are named `Users`, `UsersInsert`, and so on). The `Organization` classes are left out here:

```python
from __future__ import annotations

from pydantic import UUID4
from sqlalchemy import FetchedValue, ForeignKey, Integer, PrimaryKeyConstraint, Text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    """Declarative Base Class."""

    pass


class User(Base):
    """User base class."""

    # Class for table: public.users

    __tablename__ = 'users'

    # Primary Keys
    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    # Columns
    name: Mapped[str] = mapped_column(Text)
    organization_id: Mapped[UUID4] = mapped_column(UUID(as_uuid=True), ForeignKey('public.organizations.id'))
    email: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Relationships
    organization: Mapped[Organization] = relationship(
        'Organization', foreign_keys='[User.organization_id]', back_populates='users'
    )

    # Table Args
    __table_args__ = (PrimaryKeyConstraint('id', name='users_pkey'), {'schema': 'public'})


class UserInsert(Base):
    """User Insert model."""

    # Use this model for inserting new records into users table.
    # Auto-generated and identity fields are excluded.
    # Fields with defaults are optional.
    # Primary key field(s): id
    # Required fields: name, organization_id

    __table__ = User.__table__

    # Primary Keys
    id: Mapped[int | None]

    # Columns
    name: Mapped[str]
    organization_id: Mapped[UUID4]
    email: Mapped[str | None]


class UserUpdate(Base):
    """User Update model."""

    # Use this model for updating existing records in users table.
    # All fields are optional to support partial updates.
    # Primary key field(s) should be used to identify records: id

    __table__ = User.__table__

    # Primary Keys
    id: Mapped[int | None]

    # Columns
    name: Mapped[str | None]
    organization_id: Mapped[UUID4 | None]
    email: Mapped[str | None]
```

## Key Features

### 1. Base Models

- Complete representation of table structure
- Proper handling of primary keys
- Relationships, defined on both sides of each foreign key
- Table arguments including schema

### 2. Insert Models

- Designed for creating new records
- Required fields remain required
- Auto-generated fields are optional
- Clear documentation about primary keys and required fields

### 3. Update Models

- All fields are optional to support partial updates
- Primary key fields are included but nullable
- Map to the base model's table, so they carry no relationships of their own
- Optimized for PATCH/PUT operations

## Using SQLAlchemy Models with FastAPI

The generated classes are SQLAlchemy models, not Pydantic models, so FastAPI cannot use them as request bodies or as
`response_model`. Define Pydantic schemas for the API and use the generated classes for the database. (To generate the
schemas as well, run `sb-pydantic gen --type pydantic`.)

The example assumes the output shown above is saved as `models.py`:

```python
from uuid import UUID

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel, ConfigDict
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from models import User

engine = create_engine('postgresql://postgres:postgres@127.0.0.1:54322/postgres')
app = FastAPI()


def get_db():
    with Session(engine) as session:
        yield session


class UserCreate(BaseModel):
    name: str
    organization_id: UUID
    email: str | None = None


class UserChange(BaseModel):
    name: str | None = None
    organization_id: UUID | None = None
    email: str | None = None


class UserRead(UserCreate):
    model_config = ConfigDict(from_attributes=True)

    id: int


@app.post('/users/', response_model=UserRead)
def create_user(user: UserCreate, db: Session = Depends(get_db)):
    db_user = User(**user.model_dump())
    db.add(db_user)
    db.commit()
    db.refresh(db_user)
    return db_user


@app.get('/users/{user_id}', response_model=UserRead)
def read_user(user_id: int, db: Session = Depends(get_db)):
    db_user = db.get(User, user_id)
    if db_user is None:
        raise HTTPException(status_code=404, detail='User not found')
    return db_user


@app.patch('/users/{user_id}', response_model=UserRead)
def update_user(user_id: int, change: UserChange, db: Session = Depends(get_db)):
    db_user = db.get(User, user_id)
    if db_user is None:
        raise HTTPException(status_code=404, detail='User not found')
    for key, value in change.model_dump(exclude_unset=True).items():
        setattr(db_user, key, value)
    db.commit()
    db.refresh(db_user)
    return db_user
```

## Best Practices

1. **Keep API and database models apart**:
   - Use Pydantic schemas for requests and responses
   - Use the base models for queries, inserts and updates

2. **Partial Updates**:
   - Use `model_dump(exclude_unset=True)` to only include fields that were explicitly set

3. **Relationship Handling**:
   - Consider using dedicated endpoints for managing relationships
   - Be careful with cascading operations

4. **Database Migrations**:
   - Use Alembic for schema migrations
   - Keep generated models in sync with your database schema

## Advanced Usage

### Custom Validation

You can extend the generated models with custom validation:

```python
from sqlalchemy.orm import validates

class User(Base):
    # ... existing code ...
    
    @validates('email')
    def validate_email(self, key, email):
        if email and '@' not in email:
            raise ValueError("Invalid email format")
        return email
```

### Adding Business Logic

Extend the models with business logic methods:

```python
class User(Base):
    # ... existing code ...
    
    def is_admin(self):
        return self.role == 'admin'
    
    def get_full_name(self):
        return f"{self.first_name} {self.last_name}"
```

## Conclusion

The SQLAlchemy model generator in `supabase-pydantic` provides a comprehensive solution for interacting with your database using modern SQLAlchemy features. The specialized Insert and Update models ensure type safety while maintaining flexibility for different database operations.
