"""Email verification at sign-up: a 6-digit code must be entered before login works."""

import re
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select, update

from app.auth import service as auth_service
from app.auth.models import EmailVerificationCode
from app.users.models import User
from db.session import AsyncSessionLocal

pytestmark = pytest.mark.asyncio

PASSWORD = "studentpass123"


@pytest.fixture
def email():
    """A fresh address per test, since the test database is shared across the run."""
    return f"student.{uuid.uuid4().hex[:10]}@example.com"


@pytest.fixture
def outbox(monkeypatch):
    """Capture emails instead of sending them."""
    sent = []

    async def fake_send_email(to, subject, body):
        sent.append({"to": to, "subject": subject, "body": body})

    monkeypatch.setattr(auth_service, "send_email", fake_send_email)
    return sent


def _code(mail) -> str:
    return re.search(r"\b(\d{6})\b", mail["body"]).group(1)


async def _register(client, email):
    return await client.post("/auth/register", json={"email": email, "password": PASSWORD})


async def _login(client, email):
    return await client.post("/auth/login", json={"email": email, "password": PASSWORD})


async def _verify(client, email, code):
    return await client.post("/auth/verify-email", json={"email": email, "code": code})


async def _rewind_last_send(email: str, seconds: int) -> None:
    """Pretend the newest code was sent `seconds` ago, to get past the resend cooldown."""
    async with AsyncSessionLocal() as db:
        user_id = (await db.execute(select(User.id).where(User.email == email))).scalar_one()
        past = datetime.now(timezone.utc) - timedelta(seconds=seconds)
        await db.execute(
            update(EmailVerificationCode)
            .where(EmailVerificationCode.user_id == user_id)
            .values(created_at=past)
        )
        await db.commit()


async def test_register_emails_a_code_and_login_is_blocked_until_verified(client, outbox, email):
    r = await _register(client, email)
    assert r.status_code == 201
    assert len(outbox) == 1 and outbox[0]["to"] == email

    login = await _login(client, email)
    assert login.status_code == 403
    assert "verify your email" in login.json()["detail"].lower()


async def test_correct_code_verifies_and_login_works(client, outbox, email):
    await _register(client, email)

    r = await _verify(client, email, _code(outbox[0]))
    assert r.status_code == 200

    login = await _login(client, email)
    assert login.status_code == 200
    assert "access_token" in login.json()


async def test_wrong_code_is_rejected(client, outbox, email):
    await _register(client, email)
    real = _code(outbox[0])
    wrong = "000000" if real != "000000" else "111111"

    r = await _verify(client, email, wrong)
    assert r.status_code == 400
    assert (await _login(client, email)).status_code == 403


async def test_code_dies_after_too_many_wrong_attempts(client, outbox, email):
    await _register(client, email)
    real = _code(outbox[0])
    wrong = "000000" if real != "000000" else "111111"

    for _ in range(auth_service.MAX_CODE_ATTEMPTS):
        await _verify(client, email, wrong)

    # Even the right code stops working once the attempts are used up.
    assert (await _verify(client, email, real)).status_code == 400


async def test_expired_code_is_rejected(client, outbox, email):
    await _register(client, email)
    code = _code(outbox[0])

    async with AsyncSessionLocal() as db:
        await db.execute(
            update(EmailVerificationCode).values(
                expires_at=datetime.now(timezone.utc) - timedelta(minutes=1)
            )
        )
        await db.commit()

    assert (await _verify(client, email, code)).status_code == 400


async def test_resend_sends_a_new_code_and_old_code_stops_working(client, outbox, email):
    await _register(client, email)
    old_code = _code(outbox[0])
    await _rewind_last_send(email, seconds=120)

    r = await client.post("/auth/resend-verification", json={"email": email})
    assert r.status_code == 200
    assert len(outbox) == 2
    new_code = _code(outbox[1])

    if new_code != old_code:
        assert (await _verify(client, email, old_code)).status_code == 400
    assert (await _verify(client, email, new_code)).status_code == 200


async def test_resend_is_rate_limited(client, outbox, email):
    await _register(client, email)

    # The code went out less than a minute ago: the API still answers OK,
    # but no second email is sent.
    r = await client.post("/auth/resend-verification", json={"email": email})
    assert r.status_code == 200
    assert len(outbox) == 1


async def test_resend_does_nothing_for_unknown_or_verified_accounts(client, outbox, email):
    # Unknown email: same answer, no email.
    r = await client.post("/auth/resend-verification", json={"email": f"nobody.{email}"})
    assert r.status_code == 200
    assert len(outbox) == 0

    # Already verified: same answer, no email.
    await _register(client, email)
    await _verify(client, email, _code(outbox[0]))
    await _rewind_last_send(email, seconds=120)
    before = len(outbox)
    r = await client.post("/auth/resend-verification", json={"email": email})
    assert r.status_code == 200
    assert len(outbox) == before
