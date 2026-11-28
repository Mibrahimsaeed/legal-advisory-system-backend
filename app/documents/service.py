from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.common.exceptions import OcrUnavailableError, PayloadTooLargeError
from app.common.ownership import get_owned
from app.common.storage_client import delete_file, upload_file
from app.common.text import clean_filename
from app.documents.file_types import PICTURE_TYPES, detect_document_type
from app.documents.ocr import get_ocr
from app.documents.models import Document, DocumentStatus
from app.documents.parser import extract_text_async
from config.settings import get_settings

NO_TEXT_MESSAGE = "No readable text was found in this file."


def validate_upload(filename: str, file_bytes: bytes) -> str:
    """Check size, extension and contents. Returns the file's real MIME type (the
    client-supplied content-type is ignored: it can be faked). Pictures are
    refused up front when this server can't read them (no OCR installed)."""
    settings = get_settings()
    if len(file_bytes) > settings.max_upload_bytes:
        raise PayloadTooLargeError(f"File exceeds the {settings.max_upload_size_mb}MB upload limit.")
    mime_type = detect_document_type(filename, file_bytes)
    if mime_type in PICTURE_TYPES and not get_ocr().available():
        raise OcrUnavailableError()
    return mime_type


async def upload_document(db: AsyncSession, user_id: str, filename: str | None, file_bytes: bytes) -> Document:
    name = clean_filename(filename)
    mime_type = validate_upload(name, file_bytes)
    text = await extract_text_async(file_bytes, mime_type)

    storage_key = upload_file(file_bytes, name)
    document = Document(
        user_id=user_id,
        original_filename=name,
        mime_type=mime_type,
        size_bytes=len(file_bytes),
        storage_key=storage_key,
        status=DocumentStatus.READY.value if text.strip() else DocumentStatus.FAILED.value,
        extracted_text=text or None,
        error_message=None if text.strip() else NO_TEXT_MESSAGE,
    )
    db.add(document)
    try:
        await db.commit()
    except BaseException:
        delete_file(storage_key)  # don't leave an orphan file behind
        raise
    await db.refresh(document)
    return document


async def list_documents(db: AsyncSession, user_id: str) -> list[Document]:
    result = await db.execute(
        select(Document).where(Document.user_id == user_id).order_by(Document.created_at.desc())
    )
    return list(result.scalars().all())


async def get_document_or_404(db: AsyncSession, document_id: str, user_id: str) -> Document:
    return await get_owned(db, Document, document_id, user_id, "Document")


async def delete_document(db: AsyncSession, document: Document) -> None:
    await db.delete(document)
    await db.commit()
    delete_file(document.storage_key)  # after the commit: a failed delete loses nothing
