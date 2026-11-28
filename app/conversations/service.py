from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.common.exceptions import ConflictError
from app.common.ownership import get_owned
from app.conversations.models import Conversation, Message


async def create_conversation(
    db: AsyncSession,
    user_id: str,
    title: str | None,
    domain: str = "general",
    archetype: str | None = None,
    conversation_id: str | None = None,
) -> Conversation:
    if conversation_id is not None and await db.get(Conversation, conversation_id) is not None:
        raise ConflictError("A conversation with this id already exists")
    conversation = Conversation(
        user_id=user_id, title=title or "New Conversation", domain=domain, archetype=archetype
    )
    if conversation_id is not None:
        conversation.id = conversation_id
    db.add(conversation)
    try:
        await db.commit()
    except IntegrityError:  # the same client-chosen id created by a parallel request
        await db.rollback()
        raise ConflictError("A conversation with this id already exists") from None
    await db.refresh(conversation)
    return conversation


async def get_conversation_or_404(db: AsyncSession, conversation_id: str, user_id: str) -> Conversation:
    """The caller's conversation; 404 if it doesn't exist or belongs to someone else."""
    return await get_owned(db, Conversation, conversation_id, user_id, "Conversation")


async def list_conversations(
    db: AsyncSession, user_id: str, limit: int, offset: int, with_messages: bool = False
) -> tuple[list[Conversation], int]:
    count_result = await db.execute(
        select(func.count()).select_from(Conversation).where(Conversation.user_id == user_id)
    )
    total = count_result.scalar_one()

    stmt = (
        select(Conversation)
        .where(Conversation.user_id == user_id)
        .order_by(Conversation.updated_at.desc())
        .limit(limit)
        .offset(offset)
    )
    if with_messages:
        stmt = stmt.options(selectinload(Conversation.messages))
    result = await db.execute(stmt)
    conversations = list(result.scalars().all())
    return conversations, total


async def delete_conversation(db: AsyncSession, conversation: Conversation) -> None:
    await db.delete(conversation)
    await db.commit()


async def list_messages(
    db: AsyncSession, conversation_id: str, limit: int, offset: int
) -> tuple[list[Message], int]:
    count_result = await db.execute(
        select(func.count()).select_from(Message).where(Message.conversation_id == conversation_id)
    )
    total = count_result.scalar_one()

    result = await db.execute(
        select(Message)
        .where(Message.conversation_id == conversation_id)
        .order_by(Message.created_at.asc())
        .limit(limit)
        .offset(offset)
    )
    messages = list(result.scalars().all())
    return messages, total
