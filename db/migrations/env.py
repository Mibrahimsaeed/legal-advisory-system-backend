import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

from config.settings import get_settings
from db.base import Base

# --- Import every model module here so Base.metadata is fully populated
# for autogenerate. Add new imports as new feature modules gain models. ---
from app.users.models import AccountDeletionCode, EmailChangeCode, User  # noqa: F401
from app.conversations.models import Conversation, Message  # noqa: F401
from app.documents.models import Document  # noqa: F401
from app.auth.models import EmailVerificationCode, PasswordResetCode  # noqa: F401
from app.admin.models import AdminAuditLog  # noqa: F401
from app.generated_docs.models import GeneratedDocument  # noqa: F401
from app.billing.models import Subscription, Payment, FreeUsage  # noqa: F401
from app.rag.models import RagDocument  # noqa: F401

config = context.config
settings = get_settings()
config.set_main_option("sqlalchemy.url", settings.database_url)

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    url = settings.database_url
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata)
    with context.begin_transaction():
        context.run_migrations()


async def run_migrations_online() -> None:
    connectable = async_engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)

    await connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_migrations_online())
