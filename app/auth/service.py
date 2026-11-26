"""
Accounts with a password: sign up, email verification, log in, forgot password.
Google sign-in lives in app/auth/google.py, sessions in app/auth/sessions.py,
and the 6-digit codes in app/auth/codes.py.
"""

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import codes
from app.auth.password import burn_time, hash_password, verify_password
from app.auth.schemas import TokenResponse
from app.auth.sessions import end_all_sessions, issue_tokens
from app.common.email_client import send_code
from app.common.exceptions import ConflictError, ForbiddenError, InvalidCodeError, UnauthorizedError
from app.users import repo
from app.users.models import User
from config.settings import get_settings

EMAIL_NOT_VERIFIED_MESSAGE = (
    "Please verify your email first. Enter the 6-digit code we emailed you, or ask for a new one."
)
ACCOUNT_EXISTS_MESSAGE = "An account with this email already exists"


def verification_required() -> bool:
    return get_settings().email_verification_required


async def register_user(db: AsyncSession, email: str, password: str, full_name: str | None) -> User:
    if await repo.email_taken(db, email):
        raise ConflictError(ACCOUNT_EXISTS_MESSAGE)

    user = User(email=email, hashed_password=hash_password(password), full_name=full_name)
    db.add(user)
    try:
        await db.commit()
    except IntegrityError:  # the same email registered by a parallel request
        await db.rollback()
        raise ConflictError(ACCOUNT_EXISTS_MESSAGE)
    await db.refresh(user)

    if verification_required():
        await _send_verification_code(db, user)
    return user


async def authenticate_user(db: AsyncSession, email: str, password: str) -> User:
    user = await repo.get_by_email(db, email)
    if user is None:
        burn_time(password)  # same response time as a wrong password
        raise UnauthorizedError("Incorrect email or password")
    if not verify_password(password, user.hashed_password):
        # Deliberately vague: don't reveal whether the email or password was wrong.
        raise UnauthorizedError("Incorrect email or password")
    if not user.is_active:
        raise UnauthorizedError("This account has been deactivated")
    # 403 (not 401): the password was right, the email just isn't confirmed yet.
    if verification_required() and not user.is_email_verified:
        raise ForbiddenError(EMAIL_NOT_VERIFIED_MESSAGE)
    return user


# --------------------------------------------------------- email verification

async def _send_verification_code(db: AsyncSession, user: User) -> None:
    code = await codes.issue(db, user.id, "verify_email")
    if code is not None:
        await send_code(user.email, "verify_email", code, name=user.full_name)


async def verify_email(db: AsyncSession, email: str, code: str) -> TokenResponse:
    """Check the sign-up code. On success the account is verified and logged in."""
    user = await repo.get_by_email(db, email)
    if user is None or not user.is_active or user.is_email_verified:
        raise InvalidCodeError()
    await codes.redeem(db, user.id, "verify_email", code)
    user.is_email_verified = True
    await db.commit()
    return await issue_tokens(db, user)


async def resend_verification(db: AsyncSession, email: str) -> None:
    """Send a new sign-up code. Quiet whatever the outcome, like forgot-password."""
    user = await repo.get_by_email(db, email)
    if user is None or not user.is_active or user.is_email_verified:
        return
    await _send_verification_code(db, user)


# ------------------------------------------------------------ forgot password

async def request_password_reset(db: AsyncSession, email: str) -> None:
    """
    Email a reset code if an active account exists. Always returns quietly,
    so the API never reveals which emails are registered.
    """
    user = await repo.get_by_email(db, email)
    if user is None or not user.is_active:
        return
    code = await codes.issue(db, user.id, "reset_password")
    if code is not None:
        await send_code(user.email, "reset_password", code, name=user.full_name)


async def reset_password(db: AsyncSession, email: str, code: str, new_password: str) -> None:
    user = await repo.get_by_email(db, email)
    if user is None or not user.is_active:
        raise InvalidCodeError()
    await codes.redeem(db, user.id, "reset_password", code)
    user.hashed_password = hash_password(new_password)
    # The code reached their inbox, so this also proves they own the email.
    user.is_email_verified = True
    # Whoever knew the old password is logged out everywhere.
    await end_all_sessions(db, user)
    await db.commit()
