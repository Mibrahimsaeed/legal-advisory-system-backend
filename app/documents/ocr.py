"""
OCR: reading text from pictures (photos of documents, scanned PDF pages).

The app talks to whatever get_ocr() returns. In production that is
TesseractOcr, which runs the free Tesseract program inside the server (the
Docker image installs it), so documents never leave the server. Tests swap in a
fake with set_ocr().

If Tesseract is not installed (e.g. a developer laptop without it), the engine
reports itself unavailable: picture uploads are refused with a clear message
instead of failing deep inside.
"""

import shutil
from typing import Protocol

from config.logging import get_logger
from config.settings import get_settings

logger = get_logger("ocr")

# Tesseract reads best when text is about 30 px high; pages are rendered at this DPI.
RENDER_DPI = 200
# Pictures larger than this (longest side, px) are shrunk first: faster, same accuracy.
MAX_SIDE = 3000
PAGE_TIMEOUT_SECONDS = 60


class OcrEngine(Protocol):
    name: str

    def available(self) -> bool: ...

    def image_to_text(self, image) -> str:
        """Text in a Pillow image ("" if none). Called in a worker thread."""
        ...

    def status(self) -> dict:
        """{"status": "ok" | "not_configured", "detail": str} for the admin system page."""
        ...


class TesseractOcr:
    name = "tesseract"

    def __init__(self, languages: str | None = None, command: str | None = None):
        settings = get_settings()
        self.languages = languages or settings.ocr_languages
        self.command = command or settings.tesseract_cmd or shutil.which("tesseract")

    def available(self) -> bool:
        return bool(self.command)

    def image_to_text(self, image) -> str:
        import pytesseract

        pytesseract.pytesseract.tesseract_cmd = self.command
        image = _upright(_prepare(image))
        try:
            text = pytesseract.image_to_string(image, lang=self.languages, timeout=PAGE_TIMEOUT_SECONDS)
            if not text.strip():
                # The default page layout finds nothing in a lone word or short caption;
                # reading the picture as one block of text does.
                text = pytesseract.image_to_string(
                    image, lang=self.languages, config="--psm 6", timeout=PAGE_TIMEOUT_SECONDS
                )
            return text
        except RuntimeError:  # pytesseract raises RuntimeError on timeout
            logger.warning("ocr_page_timeout", seconds=PAGE_TIMEOUT_SECONDS)
            return ""

    def status(self) -> dict:
        if not self.available():
            return {"status": "not_configured", "detail": "Tesseract is not installed: picture uploads are refused"}
        return {"status": "ok", "detail": f"Tesseract ({self.languages})"}


def _prepare(image):
    """Upright, greyscale and not needlessly huge: what Tesseract reads best."""
    from PIL import ImageOps

    image = ImageOps.exif_transpose(image)  # phone photos carry their rotation in EXIF
    if max(image.size) > MAX_SIDE:
        image = image.copy()
        image.thumbnail((MAX_SIDE, MAX_SIDE))
    return image.convert("L")


def _upright(image):
    """Turn a sideways or upside-down page the right way up. Phone photos usually say
    how they were held (EXIF, handled in _prepare); scans and screenshots don't, so
    Tesseract's orientation detection (OSD) decides. Too little text to tell: leave as is."""
    import pytesseract

    try:
        osd = pytesseract.image_to_osd(image, output_type=pytesseract.Output.DICT, timeout=PAGE_TIMEOUT_SECONDS)
        angle = int(osd.get("rotate", 0))
    except Exception:
        return image
    if angle % 360 == 0:
        return image
    return image.rotate(-angle, expand=True, fillcolor=255)  # OSD's angle is clockwise; PIL turns counter-clockwise


_ocr: OcrEngine | None = None


def get_ocr() -> OcrEngine:
    global _ocr
    if _ocr is None:
        _ocr = TesseractOcr()
    return _ocr


def set_ocr(engine: OcrEngine | None) -> None:
    global _ocr
    _ocr = engine
