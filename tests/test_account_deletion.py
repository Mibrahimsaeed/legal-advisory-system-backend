"""Delete account: email + password, then a 6-digit code emailed to the account."""

from datetime import timedelta

from sqlalchemy import select, update

from app.common.time import utcnow
from app.users.models import AccountDeletionCode, User
from db.session import AsyncSessionLocal
from tests.helpers import bearer, code_sent_to

PASSWORD = "deletepass123"


async def _user(client, email):
    await client.post("/auth/register", json={"email": email, "password": PASSWORD})
    r = await client.post("/auth/login", json={"email": email, "password": PASSWORD})
    return bearer(r.json()["access_token"])


async def _ask(client, h, email, password=PASSWORD):
    return await client.post("/users/me/delete", headers=h, json={"email": email, "password": password})


async def _confirm(client, h, body):
    return await client.request("DELETE", "/users/me", headers=h, json=body)


async def test_delete_account_with_emailed_code(client, outbox):
    email = "leaver@example.com"
    h = await _user(client, email)

    assert (await _ask(client, h, email)).status_code == 200
    assert len(outbox) == 1 and outbox[0].to == email
    assert "deleting your" in outbox[0].subject

    # Nothing is deleted until the code is entered.
    assert (await client.get("/users/me", headers=h)).status_code == 200

    assert (await _confirm(client, h, {"code": code_sent_to(outbox, email)})).status_code == 204
    assert (await client.post("/auth/login", json={"email": email, "password": PASSWORD})).status_code == 401
    assert (await client.get("/users/me", headers=h)).status_code == 401


async def test_wrong_email_or_password_sends_no_code(client, outbox):
    email = "careful@example.com"
    h = await _user(client, email)
    assert (await _ask(client, h, email, "wrongpass1")).status_code == 403
    assert (await _ask(client, h, "other@example.com")).status_code == 403
    assert outbox == []


async def test_delete_needs_a_code_first(client, outbox):
    h = await _user(client, "nocode@example.com")
    assert (await _confirm(client, h, {"code": "123456"})).status_code == 400
    assert (await _confirm(client, h, {})).status_code == 422
    assert (await _confirm(client, h, {"code": "12ab"})).status_code == 422
    assert (await client.get("/users/me", headers=h)).status_code == 200


async def test_five_wrong_codes_cancel_the_code(client, outbox):
    email = "guess.delete@example.com"
    h = await _user(client, email)
    await _ask(client, h, email)
    real = code_sent_to(outbox, email)
    wrong = "000000" if real != "000000" else "111111"
    for _ in range(5):
        assert (await _confirm(client, h, {"code": wrong})).status_code == 400
    assert (await _confirm(client, h, {"code": real})).status_code == 400
    assert (await client.get("/users/me", headers=h)).status_code == 200  # still there


async def test_expired_code_rejected_and_resend_waits_a_minute(client, outbox):
    email = "slow.delete@example.com"
    h = await _user(client, email)
    await _ask(client, h, email)
    await _ask(client, h, email)
    assert len(outbox) == 1  # second request within a minute sends nothing

    async with AsyncSessionLocal() as db:
        user = (await db.execute(select(User).where(User.email == email))).scalar_one()
        await db.execute(
            update(AccountDeletionCode)
            .where(AccountDeletionCode.user_id == user.id)
            .values(expires_at=utcnow() - timedelta(minutes=1))
        )
        await db.commit()
    assert (await _confirm(client, h, {"code": code_sent_to(outbox, email)})).status_code == 400


async def test_codes_belong_to_one_account(client, outbox):
    a_email, b_email = "owner.a@example.com", "owner.b@example.com"
    a = await _user(client, a_email)
    b = await _user(client, b_email)
    await _ask(client, a, a_email)
    # B can't use A's code.
    assert (await _confirm(client, b, {"code": code_sent_to(outbox, a_email)})).status_code == 400
    assert (await client.get("/users/me", headers=b)).status_code == 200
