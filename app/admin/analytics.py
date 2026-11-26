"""
Dashboard numbers. Counts and sums run in SQL; only the last 30 days of
question text is read into Python, for topic classification.

Privacy: questions are returned without answers and without the asker's
identity (an anonymous "User xxxx" label); documents as metadata only.
"""

from collections import Counter
from datetime import datetime, timedelta, timezone

from sqlalchemy import distinct, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin.topics import MIME_LABELS, anonymize, classify_topic
from app.billing.models import Payment
from app.billing.service import active_plans
from app.common.text import like_contains
from app.common.time import as_utc, utcnow
from app.conversations.models import Conversation, Message
from app.documents.models import Document
from app.rag.models import RagDocument
from app.users.models import User

MONTH_LABELS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
OVERVIEW_MONTHS = 6
# Without a topic filter, questions are paged in SQL. With one, the topic is
# worked out in Python, so only this many recent questions are searched.
TOPIC_SCAN_LIMIT = 5000

_questions = (
    select(Message.id, Message.content, Message.created_at, Conversation.user_id)
    .join(Conversation, Conversation.id == Message.conversation_id)
    .where(Message.role == "user")
)


async def _scalar(db: AsyncSession, stmt) -> int:
    return (await db.execute(stmt)).scalar_one() or 0


def _per_day(dates: list[datetime], days: int, now: datetime) -> list[dict]:
    start = (now - timedelta(days=days - 1)).date()
    counts = Counter(as_utc(d).date() for d in dates if d is not None)
    return [
        {"date": (start + timedelta(days=i)).isoformat(), "count": counts.get(start + timedelta(days=i), 0)}
        for i in range(days)
    ]


async def get_stats(db: AsyncSession) -> dict:
    now = utcnow()
    d7, d30 = now - timedelta(days=7), now - timedelta(days=30)

    signups_30d = (await db.execute(select(User.created_at).where(User.created_at >= d30))).scalars().all()
    questions_30d = (
        await db.execute(select(Message.content, Message.created_at).where(Message.role == "user", Message.created_at >= d30))
    ).all()
    topic_counts = Counter(classify_topic(q.content) for q in questions_30d)
    docs_by_type = (await db.execute(select(Document.mime_type, func.count()).group_by(Document.mime_type))).all()

    return {
        "total_users": await _scalar(db, select(func.count()).select_from(User)),
        "active_users": await _scalar(db, select(func.count()).select_from(User).where(User.is_active.is_(True))),
        "new_users_7d": sum(1 for d in signups_30d if as_utc(d) >= d7),
        "total_conversations": await _scalar(db, select(func.count()).select_from(Conversation)),
        "total_questions": await _scalar(db, select(func.count()).select_from(Message).where(Message.role == "user")),
        "questions_7d": sum(1 for q in questions_30d if as_utc(q.created_at) >= d7),
        "total_documents": await _scalar(db, select(func.count()).select_from(Document)),
        "storage_bytes": await _scalar(db, select(func.coalesce(func.sum(Document.size_bytes), 0))),
        "questions_per_day": _per_day([q.created_at for q in questions_30d], 30, now),
        "signups_per_day": _per_day(list(signups_30d), 30, now),
        "topics": [{"label": k, "count": v} for k, v in topic_counts.most_common()],
        "documents_by_type": sorted(
            ({"label": MIME_LABELS.get(m, "Other"), "count": c} for m, c in docs_by_type),
            key=lambda x: -x["count"],
        ),
    }


def _question_item(row) -> dict:
    return {
        "id": row.id,
        "user_ref": anonymize(row.user_id),
        "question": row.content,
        "topic": classify_topic(row.content),
        "created_at": row.created_at,
    }


async def list_questions(db: AsyncSession, q: str | None, topic: str | None, limit: int, offset: int) -> dict:
    stmt = _questions
    if q:
        stmt = stmt.where(func.lower(Message.content).like(like_contains(q), escape="\\"))

    if not topic:
        total = await _scalar(db, select(func.count()).select_from(stmt.subquery()))
        rows = (await db.execute(stmt.order_by(Message.created_at.desc()).limit(limit).offset(offset))).all()
        return {"items": [_question_item(r) for r in rows], "total": total}

    rows = (await db.execute(stmt.order_by(Message.created_at.desc()).limit(TOPIC_SCAN_LIMIT))).all()
    items = [i for i in map(_question_item, rows) if i["topic"] == topic]
    return {"items": items[offset : offset + limit], "total": len(items)}


async def list_documents(db: AsyncSession, q: str | None, limit: int, offset: int) -> dict:
    stmt = select(Document)
    if q:
        stmt = stmt.where(func.lower(Document.original_filename).like(like_contains(q), escape="\\"))
    total = await _scalar(db, select(func.count()).select_from(stmt.subquery()))
    docs = (await db.execute(stmt.order_by(Document.created_at.desc()).limit(limit).offset(offset))).scalars().all()
    return {
        "items": [
            {
                "id": d.id,
                "user_ref": anonymize(d.user_id),
                "original_filename": d.original_filename,
                "file_type": MIME_LABELS.get(d.mime_type, "Other"),
                "size_bytes": d.size_bytes,
                "status": d.status,
                "created_at": d.created_at,
            }
            for d in docs
        ],
        "total": total,
    }


# ------------------------------------------------------------------ overview

def _month_starts(now: datetime, count: int) -> list[datetime]:
    """First instant of each of the last `count` calendar months, oldest first, ending with this month."""
    year, month = now.year, now.month
    starts = []
    for _ in range(count):
        starts.append(datetime(year, month, 1, tzinfo=timezone.utc))
        month -= 1
        if month == 0:
            year, month = year - 1, 12
    return list(reversed(starts))


def _next_month(dt: datetime) -> datetime:
    return datetime(dt.year + (dt.month == 12), 1 if dt.month == 12 else dt.month + 1, 1, tzinfo=timezone.utc)


async def get_overview(db: AsyncSession) -> dict:
    now = utcnow()
    starts = _month_starts(now, OVERVIEW_MONTHS)
    this_month = starts[-1]
    d30 = now - timedelta(days=30)

    plans = await active_plans(db)
    paid_ids = set(plans)
    admin_ids = set((await db.execute(select(User.id).where(User.is_admin.is_(True)))).scalars().all())
    total_users = await _scalar(db, select(func.count()).select_from(User))
    total_queries = await _scalar(db, select(func.count()).select_from(_questions.subquery()))
    paid_queries = 0
    if paid_ids:
        paid_queries = await _scalar(
            db, select(func.count()).select_from(_questions.where(Conversation.user_id.in_(paid_ids)).subquery())
        )
    plan_counts = Counter(plans.values())

    user_growth, revenue, queries = [], [], []
    for start in starts:
        end = _next_month(start)
        label = MONTH_LABELS[start.month - 1]
        user_growth.append({"month": label, "value": await _scalar(
            db, select(func.count()).select_from(User).where(User.created_at < end))})
        revenue.append({"month": label, "value": await _scalar(
            db, select(func.coalesce(func.sum(Payment.amount_pkr), 0)).where(Payment.paid_at >= start, Payment.paid_at < end))})
        queries.append({"month": label, "value": await _scalar(
            db, select(func.count()).select_from(
                _questions.where(Message.created_at >= start, Message.created_at < end).subquery()))})

    return {
        "stats": {
            "total_users": total_users,
            "active_users": await _scalar(
                db,
                select(func.count(distinct(Conversation.user_id)))
                .join(Message, Message.conversation_id == Conversation.id)
                .where(Message.role == "user", Message.created_at >= d30),
            ),
            "new_users": await _scalar(db, select(func.count()).select_from(User).where(User.created_at >= this_month)),
            "total_queries": total_queries,
            "free_chats_used": total_queries - paid_queries,
            "paid_users": len(paid_ids),
            "monthly_revenue": revenue[-1]["value"],
            "rag_documents": await _scalar(
                db, select(func.count()).select_from(RagDocument).where(RagDocument.status == "completed")
            ),
        },
        "user_growth": user_growth,
        "revenue": revenue,
        "queries": queries,
        "user_distribution": [
            {"label": "Free users", "value": total_users - len(paid_ids | admin_ids)},
            {"label": "Paid users", "value": len(paid_ids - admin_ids)},
            {"label": "Admins", "value": len(admin_ids)},
        ],
        "subscribers_by_plan": [
            {"label": "Monthly plan", "value": plan_counts.get("monthly", 0)},
            {"label": "Quarterly plan", "value": plan_counts.get("quarterly", 0)},
        ],
    }
