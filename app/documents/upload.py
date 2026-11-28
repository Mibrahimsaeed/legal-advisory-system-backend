"""Reading an uploaded file safely: never more than the size limit into memory."""

from fastapi import UploadFile

from app.common.exceptions import PayloadTooLargeError
from config.settings import get_settings

_CHUNK = 1024 * 1024


async def read_limited(file: UploadFile) -> bytes:
    """The file's bytes, or 413 as soon as it passes MAX_UPLOAD_SIZE_MB."""
    settings = get_settings()
    limit = settings.max_upload_bytes
    too_large = PayloadTooLargeError(f"File exceeds the {settings.max_upload_size_mb}MB upload limit.")
    if file.size is not None and file.size > limit:
        raise too_large
    chunks, total = [], 0
    while chunk := await file.read(_CHUNK):
        total += len(chunk)
        if total > limit:
            raise too_large
        chunks.append(chunk)
    return b"".join(chunks)
