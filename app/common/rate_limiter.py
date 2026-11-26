"""
Request limits shared by every server process.

Counters live in the rate_limit_counters table (fixed windows): one atomic
INSERT ... ON CONFLICT DO UPDATE per request, so 4 uvicorn workers or several
Render instances all see the same count (docs/adr/0001). Swapping to Redis
later means another class with the same hit() method.

Keys look like "login:ip:1.2.3.4" or "chat:user:<id>".
"""

import random
from datetime import datetime, timedelta, timezone

from sqlalchemy import case, delete
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.common.exceptions import RateLimitedError
from app.common.models import RateLimitCounter
from config.settings import get_settings

# (limit, window seconds) per action. Generous enough for a classroom demo
# behind one NAT address, tight enough to stop guessing and email floods.
LIMITS: dict[str, tuple[int, int]] = {
    "login:ip": (30, 300),
    "login:email": (10, 900),
    "register:ip": (20, 3600),
    "email_code:ip": (20, 3600),       # forgot-password, resend-verification, change-email
    "email_code:email": (5, 3600),
    "code_check:ip": (30, 900),        # verify-email, reset-password, confirm email change
    "code_check:email": (10, 900),
    "google:ip": (30, 300),
    "refresh:ip": (60, 300),
    "chat:user": (20, 60),
    "upload:user": (30, 600),
    "generate:user": (30, 600),
}


class DbRateLimiter:
    def __init__(self, session_factory: async_sessionmaker):
        self._session_factory = session_factory

    async def hit(self, key: str, limit: int, window_seconds: int) -> None:
        now = datetime.now(timezone.utc)
        window_start = datetime.fromtimestamp(
            int(now.timestamp()) // window_seconds * window_seconds, tz=timezone.utc
        )
        async with self._session_factory() as db:
            dialect = db.bind.dialect.name
            insert = postgresql.insert if dialect == "postgresql" else sqlite.insert
            stmt = insert(RateLimitCounter).values(key=key, window_start=window_start, count=1)
            stmt = stmt.on_conflict_do_update(
                index_elements=[RateLimitCounter.key],
                set_={
                    "count": _case_same_window(stmt, RateLimitCounter.count + 1, 1),
                    "window_start": stmt.excluded.window_start,
                },
            ).returning(RateLimitCounter.count)
            count = (await db.execute(stmt)).scalar_one()
            if random.random() < 0.01:  # occasional clean-up of finished windows
                await db.execute(delete(RateLimitCounter).where(RateLimitCounter.window_start < now - timedelta(days=1)))
            await db.commit()

        if count > limit:
            retry_after = int((window_start + timedelta(seconds=window_seconds) - now).total_seconds()) + 1
            raise RateLimitedError(retry_after=max(retry_after, 1))


def _case_same_window(stmt, same, otherwise):
    return case((RateLimitCounter.window_start == stmt.excluded.window_start, same), else_=otherwise)


_limiter: DbRateLimiter | None = None


def get_rate_limiter() -> DbRateLimiter:
    global _limiter
    if _limiter is None:
        from db.session import AsyncSessionLocal

        _limiter = DbRateLimiter(AsyncSessionLocal)
    return _limiter


async def enforce(action: str, identifier: str | None) -> None:
    """Count one request for `action` (a key of LIMITS) by `identifier`; 429 when over the limit."""
    if not identifier or not get_settings().rate_limit_enabled:
        return
    limit, window = LIMITS[action]
    await get_rate_limiter().hit(f"{action}:{identifier.lower()}"[:255], limit, window)
