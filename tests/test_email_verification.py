"""Sign-up email verification (6-digit code) and the Brevo email sender."""

import re
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select, update

from app.auth.models import EmailVerificationCode
from app.common import email_client
from app.users.models import User
from config.settings import get_settings
from db.session import AsyncSessionLocal

pytestmark = pytest.mark.asyncio

PASSWORD = "signuppass123"


@pytest.fixture(autouse=True)
def verification_on(monkeypatch):
    monkeypatch.setattr(get_settings(), "email_verification_required", True)


def _code(mail) -> str:
    return re.search(r"\b(\d{6})\b", mail["body"]).group(1)


async def _register(client, email):
    return await client.post("/auth/register", json={"email": email, "password": PASSWORD, "full_name": "New Person"})


async def _login(client, email, password=PASSWORD):
    return await client.post("/auth/login", json={"email": email, "password": password})


async def _backdate_codes(email, minutes_ago=2):
    """Make this user's codes look older, to get past the 1-minute resend wait (or expire them)."""
    lifetime = get_settings().password_reset_code_minutes
    issued = datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
    async with AsyncSessionLocal() as db:
        user = (await db.execute(select(User).where(User.email == email))).scalar_one()
        await db.execute(
            update(EmailVerificationCode)
            .where(EmailVerificationCode.user_id == user.id)
            .values(created_at=issued, expires_at=issued + timedelta(minutes=lifetime))
        )
        await db.commit()


async def test_signup_sends_code_and_blocks_login_until_verified(client, outbox):
    email = "verify.flow@example.com"
    r = await _register(client, email)
    assert r.status_code == 201
    assert r.json()["is_email_verified"] is False
    assert len(outbox) == 1 and outbox[0]["to"] == email

    blocked = await _login(client, email)
    assert blocked.status_code == 403
    assert "verify your email" in blocked.json()["detail"]

    r = await client.post("/auth/verify-email", json={"email": email, "code": _code(outbox[0])})
    assert r.status_code == 200 and "access_token" in r.json()
    me = await client.get("/users/me", headers={"Authorization": f"Bearer {r.json()['access_token']}"})
    assert me.json()["is_email_verified"] is True

    assert (await _login(client, email)).status_code == 200


async def test_wrong_password_still_401_for_unverified(client, outbox):
    email = "verify.wrongpass@example.com"
    await _register(client, email)
    assert (await _login(client, email, "not-the-password")).status_code == 401


async def test_wrong_code_rejected_and_five_misses_kill_the_code(client, outbox):
    email = "verify.guess@example.com"
    await _register(client, email)
    code = _code(outbox[0])
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(5):
        r = await client.post("/auth/verify-email", json={"email": email, "code": wrong})
        assert r.status_code == 400
    r = await client.post("/auth/verify-email", json={"email": email, "code": code})
    assert r.status_code == 400


async def test_expired_code_rejected(client, outbox):
    email = "verify.expired@example.com"
    await _register(client, email)
    await _backdate_codes(email, minutes_ago=get_settings().password_reset_code_minutes + 1)
    r = await client.post("/auth/verify-email", json={"email": email, "code": _code(outbox[0])})
    assert r.status_code == 400


async def test_resend_waits_a_minute_and_replaces_old_code(client, outbox):
    email = "verify.resend@example.com"
    await _register(client, email)
    first = _code(outbox[0])

    r = await client.post("/auth/resend-verification", json={"email": email})
    assert r.status_code == 200
    assert len(outbox) == 1  # too soon: no second email

    await _backdate_codes(email)
    await client.post("/auth/resend-verification", json={"email": email})
    assert len(outbox) == 2
    second = _code(outbox[1])

    if first != second:
        r = await client.post("/auth/verify-email", json={"email": email, "code": first})
        assert r.status_code == 400  # only the newest code works
    r = await client.post("/auth/verify-email", json={"email": email, "code": second})
    assert r.status_code == 200


async def test_resend_is_quiet_for_unknown_or_verified_email(client, outbox):
    r = await client.post("/auth/resend-verification", json={"email": "nobody.here@example.com"})
    assert r.status_code == 200 and outbox == []

    email = "verify.already@example.com"
    await _register(client, email)
    await client.post("/auth/verify-email", json={"email": email, "code": _code(outbox[0])})
    await _backdate_codes(email)
    await client.post("/auth/resend-verification", json={"email": email})
    assert len(outbox) == 1


async def test_verify_twice_fails_without_saying_why(client, outbox):
    email = "verify.twice@example.com"
    await _register(client, email)
    body = {"email": email, "code": _code(outbox[0])}
    assert (await client.post("/auth/verify-email", json=body)).status_code == 200
    r = await client.post("/auth/verify-email", json=body)
    assert r.status_code == 400 and r.json()["detail"] == "Invalid or expired code"


async def test_registering_again_is_a_plain_conflict(client, outbox):
    email = "verify.again@example.com"
    await _register(client, email)
    r = await _register(client, email)
    assert r.status_code == 409 and r.json()["detail"] == "An account with this email already exists"


async def test_password_reset_also_verifies_the_email(client, outbox):
    email = "verify.byreset@example.com"
    await _register(client, email)
    await client.post("/auth/forgot-password", json={"email": email})
    reset_code = _code(outbox[-1])
    r = await client.post(
        "/auth/reset-password", json={"email": email, "code": reset_code, "new_password": "resetpass123"}
    )
    assert r.status_code == 200
    assert (await _login(client, email, "resetpass123")).status_code == 200


async def test_signup_still_works_when_email_sending_fails(client, mailer):
    mailer.fail = True
    r = await _register(client, "verify.mailfail@example.com")
    assert r.status_code == 201


async def test_no_code_needed_when_verification_is_off(client, outbox, monkeypatch):
    monkeypatch.setattr(get_settings(), "email_verification_required", False)
    email = "verify.off@example.com"
    await _register(client, email)
    assert outbox == []
    assert (await _login(client, email)).status_code == 200


async def test_brevo_sender_builds_the_right_request(monkeypatch):
    calls = []

    class FakeResponse:
        status_code = 201
        text = ""

    def fake_post(url, headers, json, timeout):
        calls.append({"url": url, "headers": headers, "json": json})
        return FakeResponse()

    monkeypatch.setattr(email_client.requests, "post", fake_post)
    mailer = email_client.BrevoMailer("xkeysib-test", "Smart Legal Advisory <sender@example.com>")
    await mailer.send("someone@example.com", "Hi", "Your code is: 123456")

    assert calls[0]["url"] == email_client.BREVO_URL
    assert calls[0]["headers"]["api-key"] == "xkeysib-test"
    assert calls[0]["json"]["sender"] == {"name": "Smart Legal Advisory", "email": "sender@example.com"}
    assert calls[0]["json"]["to"] == [{"email": "someone@example.com"}]
    assert "123456" in calls[0]["json"]["textContent"]


async def test_brevo_error_is_raised(monkeypatch):

    class FakeResponse:
        status_code = 401
        text = "Key not found"

    monkeypatch.setattr(email_client.requests, "post", lambda *a, **k: FakeResponse())
    with pytest.raises(RuntimeError, match="401"):
        await email_client.BrevoMailer("xkeysib-test", "sender@example.com").send("someone@example.com", "Hi", "body")
