"""
A chat turn: one question in, one answer out.

run_turn() is the only entry point; the HTTP route and the WebSocket are thin
adapters around it, so both behave the same (rate limit, ownership, allowance,
history, storage).

Order of work:
1. rate limit, conversation and attached documents must belong to the user
2. reserve a place in the free allowance (atomic; paid plans skip this)
3. ask the pipeline with the recent history and the documents' text
4. save the question and the answer together in ONE commit
If anything fails after step 2, the reserved question is given back and
nothing is saved.
"""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.billing import service as billing
from app.chat.answer import LegalAnswer
from app.chat.pipeline_client import get_pipeline
from app.chat.schemas import ChatRequest
from app.common.ownership import get_owned, get_owned_many
from app.common.rate_limiter import enforce
from app.common.time import utcnow
from app.conversations.models import Conversation, Message
from app.documents.models import Document
from config.constants import MAX_HISTORY_MESSAGES


async def recent_history(db: AsyncSession, conversation_id: str, limit: int = MAX_HISTORY_MESSAGES) -> list[dict]:
    """The last `limit` messages, oldest first, as [{"role", "content"}] for the pipeline."""
    rows = (
        await db.execute(
            select(Message.role, Message.content)
            .where(Message.conversation_id == conversation_id)
            .order_by(Message.created_at.desc())
            .limit(limit)
        )
    ).all()
    return [{"role": role, "content": content} for role, content in reversed(rows)]


async def run_turn(db: AsyncSession, user_id: str, conversation_id: str, payload: ChatRequest) -> Message:
    await enforce("chat:user", user_id)
    conversation = await get_owned(db, Conversation, conversation_id, user_id, "Conversation")
    documents = await get_owned_many(db, Document, payload.document_ids, user_id, "Document")

    reserved = await billing.reserve_question(db, user_id)
    try:
        history = await recent_history(db, conversation.id, MAX_HISTORY_MESSAGES - 1)
        history.append({"role": "user", "content": payload.question})
        context_docs = [d.extracted_text for d in documents if d.extracted_text]
        # End the read transaction so no pooled DB connection sits idle while the
        # AI answers (objects stay usable: the session doesn't expire on commit).
        await db.commit()

        result = await get_pipeline().query(payload.question, context_docs, history)
        structured = result.structured or LegalAnswer.from_text(payload.question, result.content)

        asked_at = utcnow()
        if payload.domain:
            conversation.domain = payload.domain
        if payload.archetype:
            conversation.archetype = payload.archetype
        db.add(Message(conversation_id=conversation.id, role="user", content=payload.question, created_at=asked_at))
        answer = Message(
            conversation_id=conversation.id,
            role="assistant",
            content=result.content,
            answer=structured.to_storage(),
            created_at=utcnow(),
        )
        db.add(answer)
        # Bump the conversation so the history list is ordered by latest activity.
        conversation.updated_at = answer.created_at
        await db.commit()
    except BaseException:
        await db.rollback()
        if reserved:
            await billing.release_question(db, user_id)
        raise

    await db.refresh(answer)
    return answer
