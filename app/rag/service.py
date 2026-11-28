"""Admin-submitted legal sources for the AI knowledge base."""

from pathlib import PurePath

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.chat.pipeline_client import get_pipeline
from app.common.exceptions import NotFoundError, UnprocessableError
from app.common.storage_client import upload_file
from app.common.text import clean_filename, strip_nul
from app.common.time import utcnow
from app.documents.file_types import EXTENSION_TYPES
from app.documents.parser import extract_text_async
from app.documents.service import validate_upload
from app.rag.models import RagDocument
from config.logging import get_logger
from db.session import AsyncSessionLocal

logger = get_logger("rag")

NO_TEXT = "No readable text found in the document"
FAILED = "Processing failed. Check the file and submit it again."


class _NoTextError(ValueError):
    """The file held no readable text (shown to the admin as NO_TEXT)."""


async def submit_document(
    db: AsyncSession,
    admin_id: str,
    fields: dict,
    content: str,
    file_name: str | None,
    file_bytes: bytes | None,
) -> RagDocument:
    content = strip_nul(content or "").strip()
    if not content and not file_bytes:
        raise UnprocessableError("Add the document text or attach a file")

    storage_key = name = None
    if file_bytes:
        name = clean_filename(file_name)
        validate_upload(name, file_bytes)
        storage_key = upload_file(file_bytes, name)

    doc = RagDocument(
        **{k: strip_nul(v).strip() for k, v in fields.items()},
        content=content or None,
        file_name=name,
        file_size=len(file_bytes) if file_bytes else None,
        storage_key=storage_key,
        status="submitted",
        submitted_by=admin_id,
    )
    db.add(doc)
    await db.commit()
    await db.refresh(doc)
    return doc


async def get_job_or_404(db: AsyncSession, job_id: str) -> RagDocument:
    doc = (await db.execute(select(RagDocument).where(RagDocument.id == job_id))).scalar_one_or_none()
    if doc is None:
        raise NotFoundError("Ingestion job not found")
    return doc


async def process_job(
    job_id: str, file_bytes: bytes | None, session_factory: async_sessionmaker = AsyncSessionLocal
) -> None:
    """
    Background task: read the text, hand it to the AI pipeline's ingest hook, and
    record the outcome. Uses its own DB session because the request's has closed.
    The job always ends as completed or failed, never stuck in processing.
    """
    async with session_factory() as db:
        doc = await get_job_or_404(db, job_id)
        doc.status = "processing"
        await db.commit()
        try:
            text = doc.content or ""
            if file_bytes:
                mime_type = EXTENSION_TYPES[PurePath(doc.file_name or "").suffix.lower()]
                text = await extract_text_async(file_bytes, mime_type)
                doc.content = text or None
            if not text.strip():
                raise _NoTextError(NO_TEXT)
            await get_pipeline().ingest(
                doc.title,
                text,
                {
                    "document_type": doc.document_type, "jurisdiction": doc.jurisdiction, "year": doc.year,
                    "category": doc.category, "description": doc.description, "source": doc.source,
                },
            )
            doc.status = "completed"
            doc.completed_at = utcnow()
            await db.commit()
        except Exception as exc:
            await db.rollback()
            logger.error("rag_job_failed", job_id=job_id, error=str(exc)[:300])
            doc = await get_job_or_404(db, job_id)
            doc.status = "failed"
            doc.error_message = NO_TEXT if isinstance(exc, _NoTextError) else FAILED
            await db.commit()
