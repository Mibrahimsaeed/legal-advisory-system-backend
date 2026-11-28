from sqlalchemy import MetaData
from sqlalchemy.orm import DeclarativeBase

# Constraint names match PostgreSQL's own defaults, so constraints created by
# older migrations (which relied on those defaults) and new ones line up, and
# a migration can always drop a constraint by a predictable name.
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "%(table_name)s_%(column_0_name)s_key",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "%(table_name)s_%(column_0_name)s_fkey",
    "pk": "%(table_name)s_pkey",
}


class Base(DeclarativeBase):
    """
    Shared declarative base for all SQLAlchemy models.
    Import this in every models.py (e.g. app/users/models.py) so that
    Alembic autogenerate can discover all tables via Base.metadata.
    """

    metadata = MetaData(naming_convention=NAMING_CONVENTION)
