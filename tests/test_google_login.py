"""Continue with Google: Google's token check is replaced with a fake in tests."""

import pytest

from app.auth import google as google_auth
from app.users.models import User
from db.session import AsyncSessionLocal
from sqlalchemy import update
from config.settings import get_settings

pytestmark = pytest.mark.asyncio

CLIENT_ID = "test-web-client.apps.googleusercontent.com"


@pytest.fixture
def google(monkeypatch):
    monkeypatch.setattr(get_settings(), "google_client_ids", CLIENT_ID)
    tokens = {}

    def fake_verify(token):
        if token not in tokens:
            raise ValueError("bad token")
        return tokens[token]

    google_auth.set_verifier(fake_verify)
    return tokens


async def test_google_creates_account_then_logs_in(client, google):
    google["tok-new-user"] = {"aud": CLIENT_ID, "email": "G.User@gmail.com", "email_verified": True, "name": "G User"}
    r = await client.post("/auth/google", json={"id_token": "tok-new-user"})
    assert r.status_code == 200 and "access_token" in r.json()
    me = await client.get("/users/me", headers={"Authorization": f"Bearer {r.json()['access_token']}"})
    assert me.json()["email"] == "g.user@gmail.com" and me.json()["full_name"] == "G User"
    # second time: same account, no duplicate
    r2 = await client.post("/auth/google", json={"id_token": "tok-new-user"})
    me2 = await client.get("/users/me", headers={"Authorization": f"Bearer {r2.json()['access_token']}"})
    assert me2.json()["id"] == me.json()["id"]


async def test_google_joins_existing_verified_account(client, google):
    await client.post("/auth/register", json={"email": "both@gmail.com", "password": "password123"})
    async with AsyncSessionLocal() as db:
        await db.execute(update(User).where(User.email == "both@gmail.com").values(is_email_verified=True))
        await db.commit()
    google["tok-both-accounts"] = {"aud": CLIENT_ID, "email": "both@gmail.com", "email_verified": True}
    r = await client.post("/auth/google", json={"id_token": "tok-both-accounts"})
    assert r.status_code == 200
    # password login still works too
    assert (await client.post("/auth/login", json={"email": "both@gmail.com", "password": "password123"})).status_code == 200


async def test_google_takes_over_unverified_account_from_a_squatter(client, google, outbox):
    """Someone registers the victim's address with their own password and never verifies it.
    When the real owner signs in with Google, the squatter's password and sessions stop working."""
    await client.post("/auth/register", json={"email": "victim@gmail.com", "password": "attackerpass1"})
    squatter = (await client.post("/auth/login", json={"email": "victim@gmail.com", "password": "attackerpass1"})).json()

    google["tok-victim"] = {"aud": CLIENT_ID, "email": "victim@gmail.com", "email_verified": True}
    r = await client.post("/auth/google", json={"id_token": "tok-victim"})
    assert r.status_code == 200

    assert (await client.post("/auth/login", json={"email": "victim@gmail.com", "password": "attackerpass1"})).status_code == 401
    assert (await client.get("/users/me", headers={"Authorization": f"Bearer {squatter['access_token']}"})).status_code == 401
    assert (await client.post("/auth/refresh", json={"refresh_token": squatter["refresh_token"]})).status_code == 401
    assert outbox[-1]["to"] == "victim@gmail.com"
    me = await client.get("/users/me", headers={"Authorization": f"Bearer {r.json()['access_token']}"})
    assert me.json()["is_email_verified"] is True


async def test_google_rejects_bad_tokens(client, google):
    google["tok-wrong-aud"] = {"aud": "someone-else", "email": "x@gmail.com", "email_verified": True}
    google["tok-unverified"] = {"aud": CLIENT_ID, "email": "y@gmail.com", "email_verified": False}
    assert (await client.post("/auth/google", json={"id_token": "tok-garbage-xyz"})).status_code == 401
    assert (await client.post("/auth/google", json={"id_token": "tok-wrong-aud"})).status_code == 401
    assert (await client.post("/auth/google", json={"id_token": "tok-unverified"})).status_code == 401


async def test_google_disabled_without_client_ids(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "google_client_ids", "")
    r = await client.post("/auth/google", json={"id_token": "anything-long"})
    assert r.status_code == 503
