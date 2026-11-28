"""Delete account: email + password, then a 6-digit code emailed to the account."""

import re
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select, update

from app.users import service as users_service
from app.users.models import AccountDeletionCode, User
from db.session import AsyncSessionLocal

pytestmark = pytest.mark.asyncio

PASSWORD = "deletepass123"


@pytest.fixture
def outbox(monkeypatch):
    """Capture emails instead of sending them."""
    sent = []

    async def fake_send_email(to, subject, body):
        sent.append({"to": to, "subject": subject, "body": body})

    monkeypatch.setattr(users_service, "send_email", fake_send_email)
    return sent


def _code(mail) -> str:
    return re.search(r"\b(\d{6})\b", mail["body"]).group(1)


async def _user(client, email):
    await client.post("/auth/register", json={"email": email, "password": PASSWORD})
    r = await client.post("/auth/login", json={"email": email, "password": PASSWORD})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def test_delete_account_with_emailed_code(client, outbox):
    email = "leaver@example.com"
    h = await _user(client, email)

    r = await client.post("/users/me/delete", headers=h, json={"email": email, "password": PASSWORD})
    assert r.status_code == 200
    assert len(outbox) == 1 and outbox[0]["to"] == email
    assert "deleting your" in outbox[0]["subject"]

    # Nothing is deleted until the code is entered.
    assert (await client.get("/users/me", headers=h)).status_code == 200

    r = await client.request("DELETE", "/users/me", headers=h, json={"code": _code(outbox[0])})
    assert r.status_code == 204
    assert (await client.post("/auth/login", json={"email": email, "password": PASSWORD})).status_code == 401
    assert (await client.get("/users/me", headers=h)).status_code == 401


async def test_wrong_email_or_password_sends_no_code(client, outbox):
    email = "careful@example.com"
    h = await _user(client, email)
    r = await client.post("/users/me/delete", headers=h, json={"email": email, "password": "wrongpass1"})
    assert r.status_code == 403
    r = await client.post("/users/me/delete", headers=h, json={"email": "other@example.com", "password": PASSWORD})
    assert r.status_code == 403
    assert outbox == []


async def test_delete_needs_a_code_first(client, outbox):
    h = await _user(client, "nocode@example.com")
    assert (await client.request("DELETE", "/users/me", headers=h, json={"code": "123456"})).status_code == 400
    assert (await client.request("DELETE", "/users/me", headers=h, json={})).status_code == 422
    assert (await client.request("DELETE", "/users/me", headers=h, json={"code": "12ab"})).status_code == 422
    assert (await client.get("/users/me", headers=h)).status_code == 200


async def test_five_wrong_codes_cancel_the_code(client, outbox):
    email = "guess.delete@example.com"
    h = await _user(client, email)
    await client.post("/users/me/delete", headers=h, json={"email": email, "password": PASSWORD})
    real = _code(outbox[-1])
    wrong = "000000" if real != "000000" else "111111"
    for _ in range(5):
        assert (await client.request("DELETE", "/users/me", headers=h, json={"code": wrong})).status_code == 400
    assert (await client.request("DELETE", "/users/me", headers=h, json={"code": real})).status_code == 400
    assert (await client.get("/users/me", headers=h)).status_code == 200  # still there


async def test_expired_code_rejected_and_resend_waits_a_minute(client, outbox):
    email = "slow.delete@example.com"
    h = await _user(client, email)
    body = {"email": email, "password": PASSWORD}
    await client.post("/users/me/delete", headers=h, json=body)
    await client.post("/users/me/delete", headers=h, json=body)
    assert len(outbox) == 1  # second request within a minute sends nothing

    async with AsyncSessionLocal() as db:
        user = (await db.execute(select(User).where(User.email == email))).scalar_one()
        await db.execute(
            update(AccountDeletionCode)
            .where(AccountDeletionCode.user_id == user.id)
            .values(expires_at=datetime.now(timezone.utc) - timedelta(minutes=1))
        )
        await db.commit()
    r = await client.request("DELETE", "/users/me", headers=h, json={"code": _code(outbox[0])})
    assert r.status_code == 400


async def test_codes_belong_to_one_account(client, outbox):
    a_email, b_email = "owner.a@example.com", "owner.b@example.com"
    a = await _user(client, a_email)
    b = await _user(client, b_email)
    await client.post("/users/me/delete", headers=a, json={"email": a_email, "password": PASSWORD})
    a_code = _code(outbox[-1])
    # B can't use A's code.
    assert (await client.request("DELETE", "/users/me", headers=b, json={"code": a_code})).status_code == 400
    assert (await client.get("/users/me", headers=b)).status_code == 200
