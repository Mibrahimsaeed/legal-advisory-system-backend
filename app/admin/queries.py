"""Small query helpers shared by the admin modules."""

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession


async def scalar(db: AsyncSession, stmt) -> int:
    """Run a single-value query (count/sum); None counts as 0."""
    return (await db.execute(stmt)).scalar_one() or 0


async def count_rows(db: AsyncSession, models: dict[str, type]) -> dict[str, int]:
    """{label: row count} for each model, in one round trip."""
    stmt = select(*[select(func.count()).select_from(m).scalar_subquery() for m in models.values()])
    return dict(zip(models, (await db.execute(stmt)).one(), strict=True))
