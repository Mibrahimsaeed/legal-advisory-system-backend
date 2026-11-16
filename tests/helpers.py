"""Small helpers shared by the test files (import with: from tests.helpers import ...)."""


async def mark_email_verified(email: str) -> None:
    """
    Tests skip the emailed sign-up code by flipping the flag directly.
    The code flow itself is covered in tests/test_email_verification.py.
    """
    from sqlalchemy import update

    from app.users.models import User
    from db.session import AsyncSessionLocal

    async with AsyncSessionLocal() as db:
        await db.execute(update(User).where(User.email == email).values(is_email_verified=True))
        await db.commit()
