"""
Extracts plain text from uploaded documents so it can be fed into the AI/RAG
pipeline:

- text (.txt): decoded as UTF-8
- Word (.docx): paragraphs (the uncompressed size is checked first, so a
  "zip bomb" is refused before it is expanded)
- PDF: the text layer of each page; pages without one (scanned pages) are
  rendered to a picture and read with OCR, up to OCR_MAX_PAGES pages
- pictures (PNG/JPEG): OCR

Parsing is CPU-bound and runs in a worker thread (extract_text_async), so a
large or hostile file can't freeze the server. Only one file is parsed at a
time per server process, which keeps memory low on small (512 MB) servers.
"""

import asyncio
import io
import zipfile

from app.common.exceptions import OcrUnavailableError, UnprocessableError, UnsupportedMediaTypeError
from app.common.text import strip_nul
from app.documents.file_types import DOCX, PDF, PICTURE_TYPES, TXT
from app.documents.ocr import MAX_SIDE, RENDER_DPI, get_ocr
from config.logging import get_logger
from config.settings import get_settings

logger = get_logger("parser")

MAX_DOCX_UNCOMPRESSED = 100 * 1024 * 1024
MAX_TEXT_CHARS = 2_000_000  # far more than any prompt can use
MAX_PICTURE_PIXELS = 40_000_000  # 40 megapixels: more than any phone camera; refuses decompression bombs

_one_at_a_time = asyncio.Semaphore(1)


def _check_docx_size(file_bytes: bytes) -> None:
    with zipfile.ZipFile(io.BytesIO(file_bytes)) as archive:
        if sum(info.file_size for info in archive.infolist()) > MAX_DOCX_UNCOMPRESSED:
            raise UnsupportedMediaTypeError("This Word file expands to an unreasonable size and can't be read.")


def _open_picture(file_bytes: bytes):
    from PIL import Image

    try:
        image = Image.open(io.BytesIO(file_bytes))  # reads the header only
    except Image.DecompressionBombError:
        image = None
    if image is None or image.width * image.height > MAX_PICTURE_PIXELS:
        raise UnprocessableError(
            f"This picture is too large to read (over {MAX_PICTURE_PIXELS // 1_000_000} megapixels). Resize it and try again."
        )
    image.load()
    return image


def _read_picture(file_bytes: bytes) -> str:
    engine = get_ocr()
    if not engine.available():
        raise OcrUnavailableError()
    return engine.image_to_text(_open_picture(file_bytes))


def _ocr_pdf_pages(file_bytes: bytes, page_numbers: list[int]) -> dict[int, str]:
    """Render the given (scanned) pages and read them with OCR. {page number: text}."""
    import pypdfium2 as pdfium

    engine = get_ocr()
    found: dict[int, str] = {}
    pdf = pdfium.PdfDocument(file_bytes)
    try:
        for number in page_numbers:
            page = pdf[number]
            try:
                width, height = page.get_size()  # points (1/72 inch)
                scale = min(RENDER_DPI / 72, MAX_SIDE / max(width, height, 1))
                bitmap = page.render(scale=scale, grayscale=True)
                found[number] = engine.image_to_text(bitmap.to_pil())
            except Exception:
                logger.warning("ocr_page_failed", page=number + 1)
            finally:
                page.close()
    finally:
        pdf.close()
    return found


def _read_pdf(file_bytes: bytes) -> str:
    try:
        from pypdf import PdfReader

        pages = [page.extract_text() or "" for page in PdfReader(io.BytesIO(file_bytes)).pages]
    except Exception:
        return ""
    scanned = [i for i, text in enumerate(pages) if not text.strip()]
    if scanned and get_ocr().available():
        limit = get_settings().ocr_max_pages
        if len(scanned) > limit:
            logger.info("ocr_page_limit", scanned_pages=len(scanned), read=limit)
        try:
            for number, text in _ocr_pdf_pages(file_bytes, scanned[:limit]).items():
                pages[number] = text
        except Exception:
            logger.warning("ocr_pdf_failed")
    return "\n".join(pages)


def extract_text(file_bytes: bytes, mime_type: str) -> str:
    """Plain text of the document ("" when no text can be read)."""
    text = ""
    if mime_type == TXT:
        text = file_bytes.decode("utf-8", errors="ignore")
    elif mime_type == PDF:
        text = _read_pdf(file_bytes)
    elif mime_type == DOCX:
        _check_docx_size(file_bytes)
        try:
            from docx import Document

            doc = Document(io.BytesIO(file_bytes))
            text = "\n".join(p.text for p in doc.paragraphs)
        except Exception:
            text = ""
    elif mime_type in PICTURE_TYPES:
        text = _read_picture(file_bytes)
    # Postgres can't store NUL characters, and they carry no meaning.
    return strip_nul(text)[:MAX_TEXT_CHARS]


async def extract_text_async(file_bytes: bytes, mime_type: str) -> str:
    async with _one_at_a_time:
        return await asyncio.to_thread(extract_text, file_bytes, mime_type)
