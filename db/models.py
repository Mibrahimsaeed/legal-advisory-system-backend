"""Imports every model module so Base.metadata knows every table.
Used by Alembic (db/migrations/env.py), the tests and scripts."""

from app.admin.models import AdminAuditLog  # noqa: F401
from app.auth.models import EmailVerificationCode, PasswordResetCode, RefreshToken  # noqa: F401
from app.billing.models import FreeUsage, Payment, Subscription  # noqa: F401
from app.common.models import RateLimitCounter  # noqa: F401
from app.conversations.models import Conversation, Message  # noqa: F401
from app.documents.models import Document  # noqa: F401
from app.generated_docs.models import GeneratedDocument  # noqa: F401
from app.rag.models import RagDocument  # noqa: F401
from app.users.models import AccountDeletionCode, EmailChangeCode, User  # noqa: F401
from db.base import Base  # noqa: F401
