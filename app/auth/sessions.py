"""
Login sessions: issuing, refreshing (with rotation) and ending them.

- An access token is valid while its `ver` equals the user's token_version.
- A refresh token is valid while its row in refresh_tokens is not revoked and
  its `ver` still matches. Using it revokes it and issues a new pair.
- Presenting an already-used refresh token means it leaked: every token in
  its family is revoked, so the thief and the victim both have to log in again.
- end_all_sessions() bumps token_version: every token the user holds stops working.
"""

import uuid

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.jwt import TokenError, TokenType, create_token, decode_token
from app.auth.models import RefreshToken
from app.auth.schemas import TokenResponse
from app.common.exceptions import UnauthorizedError
from app.common.time import as_utc, utcnow
from app.users.models import User
from config.logging import get_logger

logger = get_logger("auth.sessions")

SESSION_EXPIRED = "Your session has ended. Please log in again."


async def issue_tokens(db: AsyncSession, user: User, family_id: str | None = None) -> TokenResponse:
    """New access + refresh token pair. Commits."""
    access, _, _ = create_token(user.id, TokenType.ACCESS, user.token_version)
    refresh, jti, expires_at = create_token(user.id, TokenType.REFRESH, user.token_version)
    db.add(RefreshToken(id=jti, user_id=user.id, family_id=family_id or jti, expires_at=expires_at))
    await db.commit()
    return TokenResponse(access_token=access, refresh_token=refresh)


async def user_for_access_token(db: AsyncSession, token: str) -> User:
    """The active user an access token belongs to, or UnauthorizedError."""
    try:
        payload = decode_token(token, TokenType.ACCESS)
    except TokenError:
        raise UnauthorizedError("Invalid or expired access token")
    user = await db.get(User, payload["sub"])
    if user is None:
        raise UnauthorizedError("User no longer exists")
    if not user.is_active:
        raise UnauthorizedError("This account has been deactivated")
    if payload["ver"] != user.token_version:
        raise UnauthorizedError(SESSION_EXPIRED)
    return user


async def refresh_session(db: AsyncSession, refresh_token: str) -> TokenResponse:
    try:
        payload = decode_token(refresh_token, TokenType.REFRESH)
    except TokenError:
        raise UnauthorizedError("Invalid or expired refresh token")

    row = await db.get(RefreshToken, payload["jti"])
    if row is None or row.user_id != payload["sub"]:
        raise UnauthorizedError(SESSION_EXPIRED)

    # Revoke atomically: of two requests racing with the same token, only one wins.
    claimed = await db.execute(
        update(RefreshToken)
        .where(RefreshToken.id == row.id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=utcnow())
        .returning(RefreshToken.id)
    )
    if claimed.scalar_one_or_none() is None:
        await _revoke_family(db, row.family_id)
        await db.commit()
        logger.warning("refresh_token_reused", user_id=row.user_id)
        raise UnauthorizedError(SESSION_EXPIRED)

    user = await db.get(User, row.user_id)
    if user is None or not user.is_active or payload["ver"] != user.token_version:
        await db.commit()
        raise UnauthorizedError(SESSION_EXPIRED)
    if as_utc(row.expires_at) <= utcnow():
        await db.commit()
        raise UnauthorizedError("Invalid or expired refresh token")

    return await issue_tokens(db, user, family_id=row.family_id)


async def logout(db: AsyncSession, refresh_token: str) -> None:
    """End the session this refresh token belongs to. Quiet if the token is invalid."""
    try:
        payload = decode_token(refresh_token, TokenType.REFRESH)
    except TokenError:
        return
    row = await db.get(RefreshToken, payload["jti"])
    if row is not None:
        await _revoke_family(db, row.family_id)
        await db.commit()


async def end_all_sessions(db: AsyncSession, user: User) -> None:
    """Every access and refresh token the user holds stops working. Does not commit."""
    user.token_version = (user.token_version or 0) + 1
    await db.execute(
        update(RefreshToken)
        .where(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=utcnow())
    )


async def _revoke_family(db: AsyncSession, family_id: str) -> None:
    await db.execute(
        update(RefreshToken)
        .where(RefreshToken.family_id == family_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=utcnow())
    )


def new_family_id() -> str:
    return str(uuid.uuid4())
