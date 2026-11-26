"""
Extracts plain text from uploaded documents (PDF, Word .docx, plain text) so
it can be fed into the AI/RAG pipeline.

Parsing is CPU-bound and runs in a worker thread (extract_text_async), so a
large or hostile file can't freeze the server. A .docx is a zip file: its
uncompressed size is checked first, so a "zip bomb" is refused before it is
expanded.
"""

import asyncio
import io
import zipfile

from app.common.exceptions import UnsupportedMediaTypeError
from app.common.text import strip_nul
from app.documents.file_types import DOCX, PDF, TXT

MAX_DOCX_UNCOMPRESSED = 100 * 1024 * 1024
MAX_TEXT_CHARS = 2_000_000  # far more than any prompt can use


def _check_docx_size(file_bytes: bytes) -> None:
    with zipfile.ZipFile(io.BytesIO(file_bytes)) as archive:
        if sum(info.file_size for info in archive.infolist()) > MAX_DOCX_UNCOMPRESSED:
            raise UnsupportedMediaTypeError("This Word file expands to an unreasonable size and can't be read.")


def extract_text(file_bytes: bytes, mime_type: str) -> str:
    """Plain text of the document ("" when no text can be read)."""
    text = ""
    if mime_type == TXT:
        text = file_bytes.decode("utf-8", errors="ignore")
    elif mime_type == PDF:
        try:
            from pypdf import PdfReader

            reader = PdfReader(io.BytesIO(file_bytes))
            text = "\n".join(page.extract_text() or "" for page in reader.pages)
        except Exception:
            text = ""
    elif mime_type == DOCX:
        _check_docx_size(file_bytes)
        try:
            from docx import Document

            doc = Document(io.BytesIO(file_bytes))
            text = "\n".join(p.text for p in doc.paragraphs)
        except Exception:
            text = ""
    # Postgres can't store NUL characters (SQLite can), and they carry no meaning.
    return strip_nul(text)[:MAX_TEXT_CHARS]


async def extract_text_async(file_bytes: bytes, mime_type: str) -> str:
    return await asyncio.to_thread(extract_text, file_bytes, mime_type)
