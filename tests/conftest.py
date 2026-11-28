"""
Shared pytest fixtures.

Database
PostgreSQL only: TEST_DATABASE_URL, or by default the local
postgresql+asyncpg://postgres:postgres@localhost:5432/legal_chatbot_test.
Its name must contain "test" (every table is wiped). The schema is built by
running the real Alembic migrations, so the tests also prove the migrations
match the models. Every test starts with empty tables.

Outside services are replaced once, here: email goes to an in-memory outbox
(`outbox` fixture), uploaded files to a temp folder. The AI pipeline is the
built-in simulated one.
"""

import asyncio
import os
import secrets
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

ROOT = Path(__file__).resolve().parent.parent

# --- Configure the app BEFORE importing it: settings are read at import time.
_tmp = tempfile.TemporaryDirectory(prefix="legal-api-tests-")
DEFAULT_TEST_DB = "postgresql+asyncpg://postgres:postgres@localhost:5432/legal_chatbot_test"
_TEST_PG_URL = os.environ.get("TEST_DATABASE_URL") or DEFAULT_TEST_DB
if "test" not in _TEST_PG_URL.rsplit("/", 1)[-1]:
    raise RuntimeError("TEST_DATABASE_URL must name a throwaway database containing 'test': every table is wiped.")
os.environ["DATABASE_URL"] = _TEST_PG_URL
os.environ["APP_ENV"] = "test"
os.environ["DEBUG"] = "false"
os.environ["BCRYPT_ROUNDS"] = "4"  # fast hashing; production uses 12
os.environ["JWT_SECRET_KEY"] = secrets.token_urlsafe(48)
os.environ["CORS_ORIGINS"] = "http://localhost:3000"
os.environ["STORAGE_DIR"] = f"{_tmp.name}/storage"
# Most tests register and log straight in. Sign-up verification is switched on
# by the tests that cover it (tests/test_email_verification.py).
os.environ["EMAIL_VERIFICATION_REQUIRED"] = "false"
os.environ["BILLING_DEMO_MODE"] = "true"
# Never send real email from tests, whatever the developer's .env says.
os.environ["BREVO_API_KEY"] = ""
os.environ["SMTP_HOST"] = ""
os.environ["GOOGLE_CLIENT_IDS"] = ""


def _prepare_postgres(url: str) -> None:
    """Empty schema, then `alembic upgrade head` (in a subprocess: Alembic's env.py runs its own event loop)."""
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    async def reset() -> None:
        engine = create_async_engine(url)
        async with engine.begin() as conn:
            await conn.execute(text("DROP SCHEMA public CASCADE"))
            await conn.execute(text("CREATE SCHEMA public"))
        await engine.dispose()

    try:
        asyncio.run(reset())
    except Exception as exc:
        raise RuntimeError(
            f"Can't reach the test database ({url.rsplit('@', 1)[-1]}): {exc}\n"
            "Start PostgreSQL and create it once with:\n"
            "  docker exec legal-chatbot-postgres createdb -U postgres legal_chatbot_test"
        ) from None
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=ROOT, env=os.environ.copy(), check=True,
                   capture_output=True)


_prepare_postgres(os.environ["DATABASE_URL"])

from app.auth import google  # noqa: E402
from app.common import email_client, storage_client  # noqa: E402
from app.documents import ocr  # noqa: E402
from app.common.email_client import InMemoryMailer  # noqa: E402
from app.main import app  # noqa: E402
from db.models import Base, User  # noqa: E402
from db.session import AsyncSessionLocal, engine  # noqa: E402
from tests.helpers import FakeOcr  # noqa: E402

PASSWORD = "testpassword123"


@pytest_asyncio.fixture(scope="session", autouse=True)
async def _schema():
    yield
    await engine.dispose()
    _tmp.cleanup()


@pytest_asyncio.fixture(autouse=True)
async def _clean_state():
    """Empty every table and reset the swapped-out services before each test."""
    tables = [t.name for t in reversed(Base.metadata.sorted_tables)]
    async with engine.begin() as conn:
        await conn.exec_driver_sql(f"TRUNCATE {', '.join(tables)} RESTART IDENTITY CASCADE")
    email_client.set_mailer(InMemoryMailer())
    storage_client.set_storage(None)
    google.set_verifier(None)
    ocr.set_ocr(FakeOcr())
    yield


@pytest.fixture
def mailer() -> InMemoryMailer:
    """The in-memory mailer every email goes to during a test."""
    return email_client.get_mailer()


@pytest.fixture
def outbox(mailer) -> list:
    """Every email the app sent during this test (live list; mail["to"], mail["body"])."""
    return mailer.outbox


@pytest_asyncio.fixture
async def client():
    """An async HTTP client that talks directly to the FastAPI app in-process."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


@pytest_asyncio.fixture
async def registered_user(client):
    """Registers a fresh user and returns (email, password) for logging in."""
    email = "testuser@example.com"
    await client.post("/auth/register", json={"email": email, "password": PASSWORD, "full_name": "Test User"})
    return email, PASSWORD


@pytest_asyncio.fixture
async def auth_headers(client, registered_user):
    """Logs in and returns headers ready to use for authenticated requests."""
    email, password = registered_user
    response = await client.post("/auth/login", json={"email": email, "password": password})
    token = response.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


@pytest_asyncio.fixture
async def make_user(client):
    """Factory: registers (and optionally promotes to admin) a user, returns (auth headers, user id)."""
    from sqlalchemy import update

    async def _make(email: str, admin: bool = False, password: str = PASSWORD):
        await client.post("/auth/register", json={"email": email, "password": password, "full_name": "Some Person"})
        if admin:
            async with AsyncSessionLocal() as db:
                await db.execute(update(User).where(User.email == email.lower()).values(is_admin=True))
                await db.commit()
        login = await client.post("/auth/login", json={"email": email, "password": password})
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
        profile = (await client.get("/users/me", headers=headers)).json()
        return headers, profile["id"]

    return _make
