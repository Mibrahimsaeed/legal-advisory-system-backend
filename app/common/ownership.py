"""
One rule for "this row belongs to the caller".

A row that does not exist and a row owned by someone else get the same 404,
so ids belonging to other users cannot be discovered (docs/adr/0003).
"""

from typing import TypeVar

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.common.exceptions import NotFoundError

T = TypeVar("T")


async def get_owned(db: AsyncSession, model: type[T], row_id: str, user_id: str, label: str) -> T:
    row = (
        await db.execute(select(model).where(model.id == row_id, model.user_id == user_id))  # type: ignore[attr-defined]
    ).scalar_one_or_none()
    if row is None:
        raise NotFoundError(f"{label} not found")
    return row


async def get_owned_many(db: AsyncSession, model: type[T], row_ids: list[str], user_id: str, label: str) -> list[T]:
    """All the given rows, in the order asked for; 404 if any is missing or not the caller's."""
    unique_ids = list(dict.fromkeys(row_ids))
    if not unique_ids:
        return []
    rows = (
        await db.execute(select(model).where(model.id.in_(unique_ids), model.user_id == user_id))  # type: ignore[attr-defined]
    ).scalars().all()
    by_id = {r.id: r for r in rows}  # type: ignore[attr-defined]
    if len(by_id) != len(unique_ids):
        raise NotFoundError(f"{label} not found")
    return [by_id[i] for i in unique_ids]
