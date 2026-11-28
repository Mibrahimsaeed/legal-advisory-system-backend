"""
Security and data-integrity rules added in the hardening pass: rate limits,
code brute force, the free allowance under concurrency, cascading deletes,
Postgres-only constraints, upload limits, the chat turn and settings checks.
"""

import asyncio
import io
import zipfile

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select

from app.admin.models import AdminAuditLog
from app.auth import codes
from app.auth.models import EmailVerificationCode, PasswordResetCode, RefreshToken
from app.billing.models import FreeUsage, Payment, Subscription
from app.chat import pipeline_client
from app.common import rate_limiter
from app.conversations.models import Conversation, Message
from app.documents.models import Document
from app.main import app
from config.constants import FREE_QUERY_LIMIT
from config.settings import Settings, get_settings
from db.session import AsyncSessionLocal
from tests.helpers import bearer, code_sent_to

PASSWORD = "hardenpass123"


async def _user(client, email: str) -> dict:
    await client.post("/auth/register", json={"email": email, "password": PASSWORD, "full_name": "H User"})
    r = await client.post("/auth/login", json={"email": email, "password": PASSWORD})
    return bearer(r.json()["access_token"])


async def _count(model, *where) -> int:
    async with AsyncSessionLocal() as db:
        return (await db.execute(select(func.count()).select_from(model).where(*where))).scalar_one()


# ----------------------------------------------------------------- rate limits

async def test_login_is_rate_limited_per_email(client, monkeypatch):
    monkeypatch.setitem(rate_limiter.LIMITS, "login:email", (3, 900))
    await client.post("/auth/register", json={"email": "limited@example.com", "password": PASSWORD})
    for _ in range(3):
        await client.post("/auth/login", json={"email": "limited@example.com", "password": "wrong-password"})
    r = await client.post("/auth/login", json={"email": "LIMITED@example.com", "password": PASSWORD})
    assert r.status_code == 429
    assert int(r.headers["retry-after"]) > 0
    # Another account from the same address is not affected.
    await client.post("/auth/register", json={"email": "fine@example.com", "password": PASSWORD})
    assert (await client.post("/auth/login", json={"email": "fine@example.com", "password": PASSWORD})).status_code == 200


async def test_forgot_password_is_rate_limited(client, monkeypatch):
    monkeypatch.setitem(rate_limiter.LIMITS, "email_code:email", (2, 3600))
    for _ in range(2):
        assert (await client.post("/auth/forgot-password", json={"email": "x@example.com"})).status_code == 200
    assert (await client.post("/auth/forgot-password", json={"email": "x@example.com"})).status_code == 429


async def test_chat_is_rate_limited_once_per_message(client, monkeypatch):
    monkeypatch.setitem(rate_limiter.LIMITS, "chat:user", (2, 60))
    h = await _user(client, "chatty@example.com")
    conv = (await client.post("/conversations", headers=h, json={})).json()["id"]
    for _ in range(2):
        assert (await client.post(f"/chat/{conv}/message", headers=h, json={"question": "hi"})).status_code == 200
    assert (await client.post(f"/chat/{conv}/message", headers=h, json={"question": "hi"})).status_code == 429


# ------------------------------------------------------------ one-time codes

async def test_parallel_code_guesses_cannot_exceed_five(client, outbox):
    email = "parallel@example.com"
    await client.post("/auth/register", json={"email": email, "password": PASSWORD})
    await client.post("/auth/forgot-password", json={"email": email})
    real = code_sent_to(outbox, email)
    wrong = "000000" if real != "000000" else "111111"

    body = {"email": email, "code": wrong, "new_password": "newpassword1"}
    results = await asyncio.gather(*(client.post("/auth/reset-password", json=body) for _ in range(9)))
    assert all(r.status_code == 400 for r in results)
    async with AsyncSessionLocal() as db:
        row = (await db.execute(select(PasswordResetCode))).scalar_one()
        assert row.attempts == codes.MAX_ATTEMPTS and row.used is True
    ok = await client.post("/auth/reset-password", json={**body, "code": real})
    assert ok.status_code == 400  # the code is dead


async def test_daily_cap_on_codes(client, outbox, monkeypatch):
    monkeypatch.setattr(codes, "RESEND_COOLDOWN_SECONDS", 0)
    monkeypatch.setattr(codes, "MAX_CODES_PER_DAY", 3)
    email = "capped@example.com"
    await client.post("/auth/register", json={"email": email, "password": PASSWORD})
    for _ in range(5):
        await client.post("/auth/forgot-password", json={"email": email})
    assert len([m for m in outbox if m.to == email]) == 3


async def test_codes_are_stored_hashed(client, outbox, monkeypatch):
    monkeypatch.setattr(get_settings(), "email_verification_required", True)
    email = "hashed@example.com"
    await client.post("/auth/register", json={"email": email, "password": PASSWORD})
    code = code_sent_to(outbox, email)
    async with AsyncSessionLocal() as db:
        row = (await db.execute(select(EmailVerificationCode))).scalar_one()
    assert code not in row.code_hash and len(row.code_hash) == 64


# ------------------------------------------------------------------- billing

async def test_checkout_is_off_without_demo_mode(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "billing_demo_mode", False)
    h = await _user(client, "nopay@example.com")
    r = await client.post("/billing/checkout", headers=h, json={"plan_id": "monthly"})
    assert r.status_code == 403
    assert (await client.get("/billing/subscription", headers=h)).json()["plan_id"] == "free"
    assert await _count(Payment) == 0


async def test_parallel_questions_cannot_overspend_the_free_allowance(client):
    h = await _user(client, "racer@example.com")
    conv = (await client.post("/conversations", headers=h, json={})).json()["id"]
    for _ in range(FREE_QUERY_LIMIT - 1):
        assert (await client.post(f"/chat/{conv}/message", headers=h, json={"question": "q"})).status_code == 200

    results = await asyncio.gather(
        *(client.post(f"/chat/{conv}/message", headers=h, json={"question": "last"}) for _ in range(5))
    )
    assert sorted(r.status_code for r in results) == [200, 402, 402, 402, 402]
    usage = (await client.get("/usage/me", headers=h)).json()
    assert usage["used"] == FREE_QUERY_LIMIT and usage["remaining"] == 0 and usage["reset_at"]


async def test_failed_answer_saves_nothing_and_refunds_the_question(client):
    class BrokenPipeline(pipeline_client.SimulatedPipeline):
        async def query(self, question, context_docs, history):
            raise RuntimeError("pipeline down")

    h = await _user(client, "unlucky@example.com")
    conv = (await client.post("/conversations", headers=h, json={})).json()["id"]
    pipeline_client.set_pipeline(BrokenPipeline())
    try:
        # Like a real server: the error becomes a 500 response instead of reaching the test.
        transport = ASGITransport(app=app, raise_app_exceptions=False)
        async with AsyncClient(transport=transport, base_url="http://test") as server:
            r = await server.post(f"/chat/{conv}/message", headers=h, json={"question": "hello?"})
    finally:
        pipeline_client.set_pipeline(None)
    assert r.status_code == 500
    assert "pipeline down" not in r.text
    assert await _count(Message) == 0
    assert (await client.get("/usage/me", headers=h)).json()["used"] == 0


# ------------------------------------------------------------------ chat turn

async def test_history_sent_to_the_pipeline_is_the_most_recent(client, monkeypatch):
    seen = {}

    class SpyPipeline(pipeline_client.SimulatedPipeline):
        async def query(self, question, context_docs, history):
            seen["history"] = history
            return await super().query(question, context_docs, history)

    monkeypatch.setitem(rate_limiter.LIMITS, "chat:user", (100, 60))
    h = await _user(client, "historian@example.com")
    await client.post("/billing/checkout", headers=h, json={"plan_id": "monthly"})  # unlimited questions
    conv = (await client.post("/conversations", headers=h, json={})).json()["id"]
    for i in range(12):
        await client.post(f"/chat/{conv}/message", headers=h, json={"question": f"question {i}"})

    pipeline_client.set_pipeline(SpyPipeline())
    try:
        await client.post(f"/chat/{conv}/message", headers=h, json={"question": "the newest one"})
    finally:
        pipeline_client.set_pipeline(None)
    history = seen["history"]
    assert len(history) == 20
    assert history[-1] == {"role": "user", "content": "the newest one"}
    assert history[-3]["content"] == "question 11"


async def test_cannot_attach_someone_elses_document(client):
    owner = await _user(client, "doc.owner@example.com")
    thief = await _user(client, "doc.thief@example.com")
    files = {"file": ("secret.txt", b"private facts", "text/plain")}
    doc_id = (await client.post("/documents/upload", headers=owner, files=files)).json()["id"]
    conv = (await client.post("/conversations", headers=thief, json={})).json()["id"]

    r = await client.post(f"/chat/{conv}/message", headers=thief, json={"question": "q", "document_ids": [doc_id]})
    assert r.status_code == 404
    assert (await client.delete(f"/documents/{doc_id}", headers=thief)).status_code == 404
    r = await client.post("/documents/generated", headers=thief,
                          json={"source": "conversation", "conversation_id": "x" * 36, "format": "pdf"})
    assert r.status_code == 404


async def test_too_many_attached_documents_is_rejected(client):
    h = await _user(client, "hoarder@example.com")
    conv = (await client.post("/conversations", headers=h, json={})).json()["id"]
    r = await client.post(f"/chat/{conv}/message", headers=h, json={"question": "q", "document_ids": ["a"] * 11})
    assert r.status_code == 422


# ------------------------------------------------------ data integrity (Postgres)

async def test_admin_delete_removes_everything_the_user_owns(client, make_user, outbox, monkeypatch):
    admin, _ = await make_user("boss@example.com", admin=True)
    victim, victim_id = await make_user("leaving@example.com")
    conv = (await client.post("/conversations", headers=victim, json={})).json()["id"]
    await client.post(f"/chat/{conv}/message", headers=victim, json={"question": "my question"})
    await client.post("/documents/upload", headers=victim, files={"file": ("a.txt", b"text", "text/plain")})
    await client.post("/documents/generated", headers=victim, json={"source": "conversation", "conversation_id": conv, "format": "pdf"})
    await client.post("/billing/checkout", headers=victim, json={"plan_id": "monthly"})
    await client.post("/auth/forgot-password", json={"email": "leaving@example.com"})
    monkeypatch.setattr(get_settings(), "email_verification_required", True)
    await client.post("/auth/resend-verification", json={"email": "leaving@example.com"})
    await client.patch(f"/admin/users/{victim_id}", headers=admin, json={"is_active": False})
    await client.patch(f"/admin/users/{victim_id}", headers=admin, json={"is_active": True})

    r = await client.delete(f"/admin/users/{victim_id}", headers=admin)
    assert r.status_code == 204
    for model in (Conversation, Document, Subscription, FreeUsage, PasswordResetCode, RefreshToken):
        assert await _count(model, model.user_id == victim_id) == 0, model.__name__
    assert await _count(Message) == 0
    assert await _count(Payment, Payment.user_id == victim_id) == 1  # revenue history is kept
    assert await _count(AdminAuditLog, AdminAuditLog.target_user_id == victim_id) == 3


async def test_email_case_cannot_create_a_second_account(client):
    assert (await client.post("/auth/register", json={"email": "Mixed.Case@Example.com", "password": PASSWORD})).status_code == 201
    r = await client.post("/auth/register", json={"email": "mixed.case@example.com", "password": PASSWORD})
    assert r.status_code == 409
    login = await client.post("/auth/login", json={"email": "MIXED.CASE@EXAMPLE.COM", "password": PASSWORD})
    assert login.status_code == 200
    me = (await client.get("/users/me", headers=bearer(login.json()["access_token"]))).json()
    assert me["email"] == "mixed.case@example.com"


async def test_long_names_and_filenames_do_not_crash(client):
    r = await client.post("/auth/register", json={"email": "long@example.com", "password": PASSWORD, "full_name": "x" * 256})
    assert r.status_code == 422
    h = await _user(client, "long2@example.com")
    assert (await client.patch("/users/me", headers=h, json={"full_name": "y" * 256})).status_code == 422
    assert (await client.patch("/users/me", headers=h, json={"full_name": "Real Name"})).json()["full_name"] == "Real Name"

    name = ("n" * 400) + ".txt"
    r = await client.post("/documents/upload", headers=h, files={"file": (name, b"some text", "text/plain")})
    assert r.status_code == 201
    stored = r.json()["original_filename"]
    assert len(stored) == 255 and stored.endswith(".txt")


async def test_nul_characters_in_documents_are_dropped(client):
    h = await _user(client, "nul@example.com")
    data = b"start " + b"x" * 9000 + b"\x00 hidden end"  # NUL after the first 8 KB, past the type sniffing
    r = await client.post("/documents/upload", headers=h, files={"file": ("nul.txt", data, "text/plain")})
    assert r.status_code == 201 and r.json()["status"] == "ready"
    async with AsyncSessionLocal() as db:
        doc = (await db.execute(select(Document))).scalar_one()
    assert "\x00" not in doc.extracted_text and doc.extracted_text.endswith("hidden end")


async def test_oversized_upload_is_refused_early(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "max_upload_size_mb", 1)
    h = await _user(client, "big@example.com")
    r = await client.post("/documents/upload", headers=h, files={"file": ("big.txt", b"a" * (1024 * 1024 + 1), "text/plain")})
    assert r.status_code == 413
    assert await _count(Document) == 0


async def test_docx_zip_bomb_is_refused(client, monkeypatch):
    from app.documents import parser

    monkeypatch.setattr(parser, "MAX_DOCX_UNCOMPRESSED", 1000)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("word/document.xml", "<w:document>" + "a" * 5000 + "</w:document>")
    h = await _user(client, "bomb@example.com")
    r = await client.post("/documents/upload", headers=h, files={"file": ("bomb.docx", buffer.getvalue(), "application/octet-stream")})
    assert r.status_code == 415


# ------------------------------------------------------------- API surface

async def test_health_reveals_nothing(client):
    r = await client.get("/health")
    assert r.json() == {"status": "ok"}


async def test_security_headers(client, auth_headers):
    r = await client.get("/users/me", headers=auth_headers)
    assert r.headers["content-security-policy"] == "default-src 'none'; frame-ancestors 'none'"
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["cache-control"] == "no-store"


async def test_validation_errors_do_not_echo_passwords(client):
    r = await client.post("/auth/register", json={"email": "not-an-email", "password": "SuperSecret-xyz"})
    assert r.status_code == 422
    assert "SuperSecret-xyz" not in r.text


async def test_password_longer_than_bcrypt_limit_is_rejected(client):
    r = await client.post("/auth/register", json={"email": "toolong@example.com", "password": "é" * 40})  # 80 bytes
    assert r.status_code == 422


async def test_non_admin_cannot_change_users(client, make_user):
    normal, _ = await make_user("plain@example.com")
    _, other_id = await make_user("other.plain@example.com")
    assert (await client.patch(f"/admin/users/{other_id}", headers=normal, json={"is_active": False})).status_code == 403


async def test_admin_deactivation_logs_the_user_out_at_once(client, make_user):
    admin, _ = await make_user("boss2@example.com", admin=True)
    user, user_id = await make_user("kicked@example.com")
    assert (await client.patch(f"/admin/users/{user_id}", headers=admin, json={"is_active": False})).status_code == 200
    assert (await client.get("/users/me", headers=user)).status_code == 401


async def test_admin_search_treats_wildcards_literally(client, make_user):
    admin, _ = await make_user("boss3@example.com", admin=True)
    await make_user("someone@example.com")
    r = await client.get("/admin/users", headers=admin, params={"q": "%"})
    assert r.status_code == 200 and r.json()["total"] == 0


async def test_admin_system_page_reports_each_service(client, make_user):
    admin, _ = await make_user("boss4@example.com", admin=True)
    services = {s["name"]: s for s in (await client.get("/admin/system", headers=admin)).json()["services"]}
    assert services["Email"]["status"] == "ok"  # the in-memory test mailer
    assert services["AI answer pipeline"]["status"] == "simulated"
    assert services["Payments"]["status"] == "simulated"


# ------------------------------------------------------------------ settings

def _settings(**overrides) -> Settings:
    base = {"database_url": "postgresql+asyncpg://u:p@localhost:5432/x", "jwt_secret_key": "k" * 48, "app_env": "production",
            "cors_origins": "https://app.example.com"}
    return Settings(_env_file=None, **(base | overrides))


def test_settings_refuse_unsafe_production_values():
    with pytest.raises(ValueError, match="JWT_SECRET_KEY"):
        _settings(jwt_secret_key="short")
    with pytest.raises(ValueError, match="JWT_SECRET_KEY"):
        _settings(jwt_secret_key="change-this-to-a-long-random-secret")
    with pytest.raises(ValueError, match="CORS_ORIGINS"):
        _settings(cors_origins="*")
    with pytest.warns(UserWarning):
        _settings(app_env="development", jwt_secret_key="short")


def test_settings_defaults_are_safe_and_render_urls_work():
    s = _settings(database_url="postgres://u:p@host:5432/db?sslmode=require")
    assert s.database_url == "postgresql+asyncpg://u:p@host:5432/db?ssl=require"
    defaults = {name: field.default for name, field in Settings.model_fields.items()}
    assert defaults["app_env"] == "production" and defaults["debug"] is False
    assert defaults["billing_demo_mode"] is False and defaults["cors_origins"] == ""
    assert s.code_key != s.jwt_secret_key.encode()


def test_neon_and_supabase_urls_work_with_asyncpg():
    # Neon's copied URL adds channel_binding, which asyncpg does not accept as an option.
    s = _settings(
        database_url="postgresql://u:p@ep-x.ap-southeast-1.aws.neon.tech/neondb?sslmode=require&channel_binding=require"
    )
    assert s.database_url == "postgresql+asyncpg://u:p@ep-x.ap-southeast-1.aws.neon.tech/neondb?ssl=require"
    s = _settings(database_url="postgresql://postgres.ref:p@aws-0.pooler.supabase.com:5432/postgres?sslmode=require")
    assert s.database_url == "postgresql+asyncpg://postgres.ref:p@aws-0.pooler.supabase.com:5432/postgres?ssl=require"
    s = _settings(database_url="postgresql+asyncpg://u:p@localhost:5432/db")
    assert s.database_url == "postgresql+asyncpg://u:p@localhost:5432/db"
