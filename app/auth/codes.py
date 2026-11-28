"""
One-time codes: the 6-digit codes emailed for sign-up verification, password
reset, email change and account deletion. One module owns the whole life of a code:

- issue(): a fresh code (only its keyed hash is stored). Older open codes of
  the same purpose are closed, so only the newest works. Returns None, and
  sends nothing, during the 60-second resend cooldown or once the daily cap
  is reached.
- redeem(): checks a code. Each check first claims an attempt with one atomic
  UPDATE, so parallel guesses cannot exceed MAX_ATTEMPTS. A correct code is
  marked used (also atomically) and returned; anything else raises
  InvalidCodeError.

Each purpose keeps its own table (no data migration was needed).
"""

import hashlib
import hmac
import secrets
from datetime import timedelta

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import EmailVerificationCode, PasswordResetCode
from app.common.email_client import CodePurpose
from app.common.exceptions import InvalidCodeError
from app.common.time import as_utc, utcnow
from app.users.models import AccountDeletionCode, EmailChangeCode
from config.settings import get_settings

Purpose = CodePurpose  # the one definition lives with the email templates

MAX_ATTEMPTS = 5
RESEND_COOLDOWN_SECONDS = 60
MAX_CODES_PER_DAY = 10

_MODELS = {
    "verify_email": EmailVerificationCode,
    "reset_password": PasswordResetCode,
    "change_email": EmailChangeCode,
    "delete_account": AccountDeletionCode,
}


def hash_code(code: str) -> str:
    # Keyed hash: a leaked database alone is not enough to check codes.
    return hmac.new(get_settings().code_key, code.encode(), hashlib.sha256).hexdigest()


async def issue(db: AsyncSession, user_id: str, purpose: Purpose, *, new_email: str | None = None) -> str | None:
    """A new code for this user and purpose (commits), or None when one may not be sent yet."""
    model = _MODELS[purpose]
    now = utcnow()

    latest = await _latest_open(db, model, user_id)
    if latest is not None and (now - as_utc(latest.created_at)).total_seconds() < RESEND_COOLDOWN_SECONDS:
        if purpose != "change_email" or latest.new_email == new_email:
            return None

    sent_today = (
        await db.execute(
            select(func.count()).select_from(model).where(model.user_id == user_id, model.created_at >= now - timedelta(days=1))
        )
    ).scalar_one()
    if sent_today >= MAX_CODES_PER_DAY:
        return None

    await db.execute(update(model).where(model.user_id == user_id, model.used.is_(False)).values(used=True))

    code = f"{secrets.randbelow(1_000_000):06d}"
    extra = {"new_email": new_email} if purpose == "change_email" else {}
    db.add(
        model(
            user_id=user_id,
            code_hash=hash_code(code),
            expires_at=now + timedelta(minutes=get_settings().password_reset_code_minutes),
            created_at=now,
            **extra,
        )
    )
    await db.commit()
    return code


async def redeem(db: AsyncSession, user_id: str, purpose: Purpose, code: str):
    """The matching open code row, now marked used (not yet committed), or InvalidCodeError."""
    model = _MODELS[purpose]
    row = await _latest_open(db, model, user_id)
    if row is None or as_utc(row.expires_at) <= utcnow():
        raise InvalidCodeError()

    claimed = await db.execute(
        update(model)
        .where(model.id == row.id, model.used.is_(False), model.attempts < MAX_ATTEMPTS)
        .values(attempts=model.attempts + 1)
        .returning(model.attempts)
    )
    attempts = claimed.scalar_one_or_none()
    if attempts is None:
        await db.commit()
        raise InvalidCodeError()

    if not hmac.compare_digest(row.code_hash, hash_code(code)):
        if attempts >= MAX_ATTEMPTS:
            await db.execute(update(model).where(model.id == row.id).values(used=True))  # too many wrong guesses
        await db.commit()
        raise InvalidCodeError()

    used = await db.execute(
        update(model).where(model.id == row.id, model.used.is_(False)).values(used=True).returning(model.id)
    )
    if used.scalar_one_or_none() is None:  # redeemed by a parallel request
        await db.commit()
        raise InvalidCodeError()
    return row


async def _latest_open(db: AsyncSession, model, user_id: str):
    result = await db.execute(
        select(model)
        .where(model.user_id == user_id, model.used.is_(False))
        .order_by(model.created_at.desc(), model.expires_at.desc())
        .limit(1)
        .execution_options(populate_existing=True)
    )
    return result.scalar_one_or_none()
