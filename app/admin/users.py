"""
Managing people from the dashboard. Every change is written to the audit log.
Admins can't change or delete themselves or other admins here.
"""

from sqlalchemy import delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin.models import AdminAuditLog
from app.auth.sessions import end_all_sessions
from app.billing.service import active_plans
from app.common.exceptions import BadRequestError, NotFoundError
from app.common.storage_client import delete_file
from app.common.text import like_contains
from app.conversations.models import Conversation, Message
from app.documents.models import Document
from app.generated_docs.models import GeneratedDocument
from app.users.models import User


async def _scalar(db: AsyncSession, stmt) -> int:
    return (await db.execute(stmt)).scalar_one() or 0


async def list_users(db: AsyncSession, q: str | None, status: str | None, limit: int, offset: int) -> dict:
    stmt = select(User)
    if q:
        pattern = like_contains(q)
        stmt = stmt.where(
            or_(func.lower(User.email).like(pattern, escape="\\"), func.lower(User.full_name).like(pattern, escape="\\"))
        )
    if status == "active":
        stmt = stmt.where(User.is_active.is_(True))
    elif status == "deactivated":
        stmt = stmt.where(User.is_active.is_(False))

    total = await _scalar(db, select(func.count()).select_from(stmt.subquery()))
    users = (await db.execute(stmt.order_by(User.created_at.desc()).limit(limit).offset(offset))).scalars().all()
    return {"items": await enrich_users(db, list(users)), "total": total}


async def enrich_users(db: AsyncSession, users: list[User]) -> list[dict]:
    """Adds per-user counts (conversations, documents, questions, last activity) and plan."""
    ids = [u.id for u in users]
    if not ids:
        return []
    conv_counts = dict((await db.execute(
        select(Conversation.user_id, func.count()).where(Conversation.user_id.in_(ids)).group_by(Conversation.user_id)
    )).all())
    doc_counts = dict((await db.execute(
        select(Document.user_id, func.count()).where(Document.user_id.in_(ids)).group_by(Document.user_id)
    )).all())
    last_msg = dict((await db.execute(
        select(Conversation.user_id, func.max(Message.created_at))
        .join(Message, Message.conversation_id == Conversation.id)
        .where(Conversation.user_id.in_(ids))
        .group_by(Conversation.user_id)
    )).all())
    chat_counts = dict((await db.execute(
        select(Conversation.user_id, func.count())
        .join(Message, Message.conversation_id == Conversation.id)
        .where(Conversation.user_id.in_(ids), Message.role == "user")
        .group_by(Conversation.user_id)
    )).all())
    plans = await active_plans(db, ids)
    return [
        {
            "id": u.id,
            "email": u.email,
            "full_name": u.full_name,
            "is_active": u.is_active,
            "is_admin": u.is_admin,
            "created_at": u.created_at,
            "conversations": conv_counts.get(u.id, 0),
            "documents": doc_counts.get(u.id, 0),
            "last_active": last_msg.get(u.id),
            "plan": plans.get(u.id, "free"),
            "chats_used": chat_counts.get(u.id, 0),
        }
        for u in users
    ]


async def _target(db: AsyncSession, admin: User, user_id: str, verb: str) -> User:
    if user_id == admin.id:
        raise BadRequestError(f"You can't {verb} your own account")
    user = await db.get(User, user_id)
    if user is None:
        raise NotFoundError("User not found")
    return user


async def set_user_active(db: AsyncSession, admin: User, user_id: str, is_active: bool) -> User:
    user = await _target(db, admin, user_id, "change the status of")
    if user.is_admin and not is_active:
        raise BadRequestError("Another admin can't be deactivated from the dashboard")

    if user.is_active != is_active:
        user.is_active = is_active
        if not is_active:
            await end_all_sessions(db, user)  # logged out at once, not when the token expires
        db.add(AdminAuditLog(
            admin_id=admin.id,
            action="user_reactivated" if is_active else "user_deactivated",
            target_user_id=user.id,
            detail=user.email,
        ))
        await db.commit()
        await db.refresh(user)
    return user


async def delete_user(db: AsyncSession, admin: User, user_id: str) -> None:
    """
    Permanently delete a person and everything they own: chats, uploaded and
    generated files, codes, sessions, plan and allowance (ON DELETE CASCADE in
    the database, see docs/adr/0002). Payment records are kept for revenue
    history. The deletion itself is written to the audit log.
    """
    user = await _target(db, admin, user_id, "delete")
    if user.is_admin:
        raise BadRequestError("Another admin can't be deleted from the dashboard")

    file_keys = list((await db.execute(select(Document.storage_key).where(Document.user_id == user_id))).scalars().all())
    file_keys += list(
        (await db.execute(select(GeneratedDocument.storage_key).where(GeneratedDocument.user_id == user_id))).scalars().all()
    )
    email = user.email

    await db.execute(delete(User).where(User.id == user_id))
    db.add(AdminAuditLog(admin_id=admin.id, action="user_deleted", target_user_id=user_id, detail=email))
    await db.commit()
    db.expunge_all()  # the deleted rows' objects are stale now

    # Files go last: if the database step had failed, nothing would be lost.
    for key in file_keys:
        delete_file(key)


async def list_audit(db: AsyncSession, limit: int, offset: int) -> dict:
    total = await _scalar(db, select(func.count()).select_from(AdminAuditLog))
    rows = (
        await db.execute(
            select(AdminAuditLog, User.email)
            .outerjoin(User, User.id == AdminAuditLog.admin_id)
            .order_by(AdminAuditLog.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
    ).all()
    return {
        "items": [
            {
                "id": log.id,
                "admin_email": email or "(deleted admin)",
                "action": log.action,
                "target": log.detail,
                "detail": None,
                "created_at": log.created_at,
            }
            for log, email in rows
        ],
        "total": total,
    }
