"""The logged-in user's own account: profile, password, email, deletion."""

from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import codes
from app.auth.password import hash_password, verify_password
from app.auth.sessions import end_all_sessions
from app.common.email_client import send_code, send_notice
from app.common.exceptions import BadRequestError, ConflictError, ForbiddenError
from app.users import repo
from app.users.models import User

ACCOUNT_EXISTS_MESSAGE = "An account with this email already exists"


def _check_password(user: User, password: str) -> None:
    # 403, not 401: the user IS logged in, the password check failed.
    if not verify_password(password, user.hashed_password):
        raise ForbiddenError("Password is incorrect")


async def update_user_profile(db: AsyncSession, user: User, full_name: str | None) -> User:
    if full_name is not None:
        user.full_name = full_name.strip() or None
    await db.commit()
    await db.refresh(user)
    return user


async def request_account_deletion(db: AsyncSession, user: User, email: str, password: str) -> None:
    """Delete account, step 1: re-check identity (the logged-in session alone is not
    enough), then email a 6-digit code to the account's address. During the
    one-minute resend wait nothing new is sent; the earlier code still works."""
    if email != user.email or not verify_password(password, user.hashed_password):
        raise ForbiddenError("Email or password is incorrect")
    code = await codes.issue(db, user.id, "delete_account")
    if code is not None:
        await send_code(user.email, "delete_account", code, name=user.full_name)


async def confirm_account_deletion(db: AsyncSession, user: User, code: str) -> None:
    """Delete account, step 2: the emailed code. The account is closed (deactivated:
    history and audit trails stay intact) and logged out everywhere."""
    await codes.redeem(db, user.id, "delete_account", code)
    user.is_active = False
    await end_all_sessions(db, user)
    await db.commit()


async def change_password(db: AsyncSession, user: User, current_password: str, new_password: str) -> None:
    """Changes the password and ends every session, this one included: log in again."""
    _check_password(user, current_password)
    if verify_password(new_password, user.hashed_password):
        raise BadRequestError("New password must be different from the current one")
    user.hashed_password = hash_password(new_password)
    await end_all_sessions(db, user)
    await db.commit()


async def request_email_change(db: AsyncSession, user: User, new_email: str, password: str) -> None:
    _check_password(user, password)
    if new_email == user.email:
        raise BadRequestError("That is already your email")
    if await repo.email_taken(db, new_email):
        raise ConflictError(ACCOUNT_EXISTS_MESSAGE)

    code = await codes.issue(db, user.id, "change_email", new_email=new_email)
    if code is not None:
        await send_code(new_email, "change_email", code, new_email=new_email)


async def confirm_email_change(db: AsyncSession, user: User, code: str) -> User:
    pending = await codes.redeem(db, user.id, "change_email", code)

    # Someone may have registered the address since the code was sent.
    if await repo.email_taken(db, pending.new_email):
        await db.commit()  # the code is used up either way
        raise ConflictError(ACCOUNT_EXISTS_MESSAGE)

    old_email = user.email
    user.email = pending.new_email
    await end_all_sessions(db, user)
    await db.commit()
    await db.refresh(user)

    # Let the old address know, in case this wasn't the owner.
    await send_notice(
        old_email,
        "Your Smart Legal Advisory email was changed",
        f"The email on your account was changed to {user.email}.\n\n"
        "If you didn't do this, please contact support right away.",
    )
    return user
