"""The admin "System" page: each service reports its own status."""

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.chat.pipeline_client import get_pipeline
from app.common.email_client import get_mailer
from app.conversations.models import Conversation, Message
from app.documents.models import Document
from app.generated_docs.models import GeneratedDocument
from app.users.models import User
from config.settings import get_settings


def _case_law_status() -> dict:
    from app.caselaw.repository import load_cases

    n = len(load_cases())
    return {
        "name": "Case law data",
        "status": "ok" if n else "not_configured",
        "detail": f"{n:,} cases loaded" if n else "No case law files in data/case_law yet",
    }


async def get_system(db: AsyncSession) -> dict:
    settings = get_settings()
    try:
        await db.execute(select(1))
        db_status = {"name": "Database", "status": "ok", "detail": db.bind.dialect.name}
    except Exception:  # pragma: no cover
        db_status = {"name": "Database", "status": "error", "detail": "Database is not reachable"}

    google_ids = settings.google_client_ids_list
    services = [
        {"name": "API server", "status": "ok", "detail": f"environment: {settings.app_env}"},
        db_status,
        {"name": "AI answer pipeline", **get_pipeline().status()},
        {"name": "Email", **get_mailer().status()},
        {
            "name": "Google sign-in",
            "status": "ok" if google_ids else "not_configured",
            "detail": f"{len(google_ids)} client ID(s)" if google_ids else "GOOGLE_CLIENT_IDS not set",
        },
        {
            "name": "Payments",
            "status": "simulated" if settings.billing_demo_mode else "not_configured",
            "detail": "Demo checkout: no money is charged" if settings.billing_demo_mode else "Checkout is switched off",
        },
        _case_law_status(),
    ]

    async def count(model) -> int:
        return (await db.execute(select(func.count()).select_from(model))).scalar_one()

    tables = {
        "users": await count(User),
        "conversations": await count(Conversation),
        "messages": await count(Message),
        "uploaded documents": await count(Document),
        "generated documents": await count(GeneratedDocument),
    }
    return {"app_env": settings.app_env, "services": services, "database_tables": tables}
