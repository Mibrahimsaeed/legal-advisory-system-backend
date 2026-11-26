"""
Shared FastAPI Depends() used across multiple routers.
"""

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.sessions import user_for_access_token
from app.common.exceptions import ForbiddenError, UnauthorizedError
from app.users.models import User
from db.session import get_db  # re-exported: `from app.dependencies import get_db`

__all__ = ["get_db", "get_current_user", "get_current_admin"]

_bearer_scheme = HTTPBearer(auto_error=False)


async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    db: AsyncSession = Depends(get_db),
) -> User:
    """
    The logged-in user, from the "Authorization: Bearer <access token>" header.
    401 if the token is missing, invalid, expired, revoked (logout-all, password
    change...) or the account is deactivated.
    """
    if credentials is None:
        raise UnauthorizedError("Not authenticated")
    return await user_for_access_token(db, credentials.credentials)


async def get_current_admin(user: User = Depends(get_current_user)) -> User:
    """Like get_current_user, but only lets admins through (dashboard routes)."""
    if not user.is_admin:
        raise ForbiddenError("Admin access only")
    return user
