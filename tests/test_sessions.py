"""Tokens and sessions: signature, type and expiry checks, refresh rotation, logout."""

from datetime import datetime, timedelta, timezone

import jwt as pyjwt
import pytest

from app.auth.jwt import AUDIENCE, ISSUER
from config.settings import get_settings
from tests.helpers import code_sent_to

pytestmark = pytest.mark.asyncio

EMAIL, PASSWORD = "session.user@example.com", "sessionpass123"


async def _login(client):
    await client.post("/auth/register", json={"email": EMAIL, "password": PASSWORD})
    r = await client.post("/auth/login", json={"email": EMAIL, "password": PASSWORD})
    assert r.status_code == 200
    return r.json()


def _bearer(token):
    return {"Authorization": f"Bearer {token}"}


def _forge(claims: dict, key: str | None = None, algorithm: str = "HS256") -> str:
    return pyjwt.encode(claims, key or get_settings().jwt_secret_key, algorithm=algorithm)


async def test_tampered_expired_and_foreign_tokens_are_rejected(client):
    tokens = await _login(client)
    access = tokens["access_token"]
    claims = pyjwt.decode(access, options={"verify_signature": False})

    head, body, sig = access.split(".")
    tampered = f"{head}.{body}.{sig[:-2]}{'A' if sig[-2] != 'A' else 'B'}{sig[-1]}"
    expired = _forge({**claims, "exp": datetime.now(timezone.utc) - timedelta(minutes=1)})
    other_key = _forge(claims, key="x" * 48)
    wrong_alg = _forge(claims, algorithm="HS512")
    wrong_aud = _forge({**claims, "aud": "someone-else"})
    no_version = _forge({k: v for k, v in claims.items() if k != "ver"})
    unsigned = pyjwt.encode(claims, None, algorithm="none") if "none" in pyjwt.algorithms.get_default_algorithms() else tampered

    assert (await client.get("/users/me", headers=_bearer(access))).status_code == 200
    for bad in (tampered, expired, other_key, wrong_alg, wrong_aud, no_version, unsigned, "not-a-jwt"):
        r = await client.get("/users/me", headers=_bearer(bad))
        assert r.status_code == 401, bad
        assert r.headers["www-authenticate"] == "Bearer"
    assert claims["iss"] == ISSUER and claims["aud"] == AUDIENCE


async def test_token_types_cannot_be_swapped(client):
    tokens = await _login(client)
    assert (await client.get("/users/me", headers=_bearer(tokens["refresh_token"]))).status_code == 401
    assert (await client.post("/auth/refresh", json={"refresh_token": tokens["access_token"]})).status_code == 401


async def test_refresh_rotates_and_reuse_ends_the_whole_session(client):
    first = await _login(client)
    second = (await client.post("/auth/refresh", json={"refresh_token": first["refresh_token"]})).json()
    assert second["refresh_token"] != first["refresh_token"]
    assert (await client.get("/users/me", headers=_bearer(second["access_token"]))).status_code == 200

    # The old refresh token was used up. Presenting it again means it leaked:
    # the newer token from the same session is revoked too.
    assert (await client.post("/auth/refresh", json={"refresh_token": first["refresh_token"]})).status_code == 401
    assert (await client.post("/auth/refresh", json={"refresh_token": second["refresh_token"]})).status_code == 401


async def test_logout_ends_only_that_session(client):
    phone = await _login(client)
    laptop = (await client.post("/auth/login", json={"email": EMAIL, "password": PASSWORD})).json()

    assert (await client.post("/auth/logout", json={"refresh_token": phone["refresh_token"]})).status_code == 204
    assert (await client.post("/auth/refresh", json={"refresh_token": phone["refresh_token"]})).status_code == 401
    assert (await client.post("/auth/refresh", json={"refresh_token": laptop["refresh_token"]})).status_code == 200
    # Logging out with garbage is quiet.
    assert (await client.post("/auth/logout", json={"refresh_token": "garbage"})).status_code == 204


async def test_logout_all_ends_every_session(client):
    phone = await _login(client)
    laptop = (await client.post("/auth/login", json={"email": EMAIL, "password": PASSWORD})).json()

    assert (await client.post("/auth/logout-all", headers=_bearer(phone["access_token"]))).status_code == 204
    for tokens in (phone, laptop):
        assert (await client.get("/users/me", headers=_bearer(tokens["access_token"]))).status_code == 401
        assert (await client.post("/auth/refresh", json={"refresh_token": tokens["refresh_token"]})).status_code == 401
    assert (await client.post("/auth/login", json={"email": EMAIL, "password": PASSWORD})).status_code == 200


async def test_password_reset_ends_existing_sessions(client, outbox):
    tokens = await _login(client)
    await client.post("/auth/forgot-password", json={"email": EMAIL})
    code = code_sent_to(outbox, EMAIL)
    r = await client.post("/auth/reset-password", json={"email": EMAIL, "code": code, "new_password": "brandnew12345"})
    assert r.status_code == 200
    assert (await client.get("/users/me", headers=_bearer(tokens["access_token"]))).status_code == 401
    assert (await client.post("/auth/refresh", json={"refresh_token": tokens["refresh_token"]})).status_code == 401


async def test_deleted_account_tokens_stop_working(client, outbox):
    tokens = await _login(client)
    h = _bearer(tokens["access_token"])
    await client.post("/users/me/delete", headers=h, json={"email": EMAIL, "password": PASSWORD})
    r = await client.request("DELETE", "/users/me", headers=h, json={"code": code_sent_to(outbox, EMAIL)})
    assert r.status_code == 204
    assert (await client.get("/users/me", headers=_bearer(tokens["access_token"]))).status_code == 401
    assert (await client.post("/auth/refresh", json={"refresh_token": tokens["refresh_token"]})).status_code == 401


async def test_missing_token_is_401(client):
    r = await client.get("/users/me")
    assert r.status_code == 401
