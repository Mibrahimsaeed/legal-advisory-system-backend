"""
Signing and checking JWTs (PyJWT, HS256 only).

Every token carries: sub (user id), type (access | refresh), ver (the user's
token_version), jti (unique id), iss, aud, iat, exp. decode_token() pins the
algorithm, issuer and audience, and requires all of them.
"""

import uuid
from datetime import datetime, timedelta, timezone
from enum import Enum

import jwt as pyjwt

from config.settings import get_settings

ISSUER = "smart-legal-advisory-api"
AUDIENCE = "smart-legal-advisory-app"
_REQUIRED = ["sub", "type", "ver", "jti", "iss", "aud", "iat", "exp"]


class TokenError(Exception):
    """The token is malformed, tampered with, expired or of the wrong kind."""


class TokenType(str, Enum):
    ACCESS = "access"
    REFRESH = "refresh"


def create_token(
    user_id: str, token_type: TokenType, token_version: int, jti: str | None = None
) -> tuple[str, str, datetime]:
    """Returns (token, jti, expires_at)."""
    settings = get_settings()
    now = datetime.now(timezone.utc)
    lifetime = (
        timedelta(minutes=settings.access_token_expire_minutes)
        if token_type is TokenType.ACCESS
        else timedelta(days=settings.refresh_token_expire_days)
    )
    jti = jti or str(uuid.uuid4())
    payload = {
        "sub": user_id,
        "type": token_type.value,
        "ver": token_version,
        "jti": jti,
        "iss": ISSUER,
        "aud": AUDIENCE,
        "iat": now,
        "exp": now + lifetime,
    }
    token = pyjwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)
    return token, jti, now + lifetime


def decode_token(token: str, expected_type: TokenType) -> dict:
    settings = get_settings()
    try:
        payload = pyjwt.decode(
            token,
            settings.jwt_secret_key,
            algorithms=[settings.jwt_algorithm],
            audience=AUDIENCE,
            issuer=ISSUER,
            options={"require": _REQUIRED},
        )
    except pyjwt.PyJWTError as exc:
        raise TokenError(str(exc)) from exc
    if payload.get("type") != expected_type.value:
        raise TokenError(f"Not an {expected_type.value} token")
    if not isinstance(payload.get("ver"), int):
        raise TokenError("Malformed token version")
    return payload
