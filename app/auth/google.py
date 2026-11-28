"""Continue with Google: verify Google's ID token, then log in or sign up."""

import asyncio
from typing import Callable

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.password import unusable_password_hash
from app.auth.schemas import TokenResponse
from app.auth.sessions import end_all_sessions, issue_tokens
from app.common.email_client import send_notice
from app.common.exceptions import ServiceUnavailableError, UnauthorizedError
from app.users import repo
from app.users.models import User
from config.settings import get_settings


def _verify_with_google(token: str) -> dict:
    """Checks the token's signature, expiry and issuer with Google's keys (blocking HTTP)."""
    from google.auth.transport import requests as google_requests
    from google.oauth2 import id_token as google_id_token

    return google_id_token.verify_oauth2_token(token, google_requests.Request())


# The seam tests replace (set_verifier) instead of calling Google.
_verifier: Callable[[str], dict] = _verify_with_google


def set_verifier(verifier: Callable[[str], dict] | None) -> None:
    global _verifier
    _verifier = verifier or _verify_with_google


async def login_with_google(db: AsyncSession, token: str) -> TokenResponse:
    allowed = get_settings().google_client_ids_list
    if not allowed:
        raise ServiceUnavailableError("Google sign-in is not set up on the server yet")

    invalid = UnauthorizedError("Google sign-in failed. Please try again.")
    try:
        info = await asyncio.to_thread(_verifier, token)
    except Exception:
        raise invalid from None

    if info.get("aud") not in allowed:
        raise invalid
    if not info.get("email") or not info.get("email_verified"):
        raise UnauthorizedError("Your Google account email is not verified")

    email = info["email"].strip().lower()
    user = await repo.get_by_email(db, email)

    if user is None:
        # New user. Their password is unusable; they can set one with "Forgot password".
        user = User(
            email=email,
            hashed_password=await unusable_password_hash(),
            full_name=(info.get("name") or None) and info["name"][:255],
            is_email_verified=True,  # Google has already verified this email
        )
        db.add(user)
        try:
            await db.commit()
        except IntegrityError:  # created by a parallel request
            await db.rollback()
            user = await repo.get_by_email(db, email)
            if user is None:
                raise invalid from None
    elif not user.is_active:
        raise UnauthorizedError("This account has been deactivated")
    elif not user.is_email_verified:
        # Someone signed up with this address but never proved they own it,
        # so the password on the account may be an attacker's. The real owner
        # (proven by Google) takes it over: that password stops working and
        # any session it opened is ended.
        user.hashed_password = await unusable_password_hash()
        user.is_email_verified = True
        await end_all_sessions(db, user)
        await db.commit()
        await send_notice(
            user.email,
            "You signed in to Smart Legal Advisory with Google",
            "You signed in with Google. The password that was set on this account before the email "
            "address was confirmed has been removed, to keep the account safe. To log in with a password "
            "as well, use \"Forgot password\" to set a new one.",
        )

    # Same email already registered and verified: Google has proven the user
    # owns that email, so this logs into the existing account.
    return await issue_tokens(db, user)
