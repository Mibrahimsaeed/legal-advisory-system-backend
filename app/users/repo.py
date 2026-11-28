from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.users.models import User


async def get_by_email(db: AsyncSession, email: str) -> User | None:
    """Emails are stored lowercased; the lookup lowercases too."""
    return (await db.execute(select(User).where(User.email == email.strip().lower()))).scalar_one_or_none()


async def email_taken(db: AsyncSession, email: str) -> bool:
    return await get_by_email(db, email) is not None
