from collections.abc import AsyncGenerator

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from config.settings import get_settings

settings = get_settings()


engine = create_async_engine(
    settings.database_url,
    echo=settings.debug and settings.is_development,  # SQL logging: local development only
    hide_parameters=not settings.is_development,  # never log bound values (hashes, codes) outside dev
    pool_pre_ping=True,  # avoids stale-connection errors
    pool_size=settings.db_pool_size,
    max_overflow=settings.db_max_overflow,
    pool_recycle=1800,
)


AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autoflush=False,
)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """
    FastAPI dependency that yields a DB session per request and
    guarantees it's closed afterwards, even if an exception is raised.
    """
    async with AsyncSessionLocal() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise
