"""Small helpers shared by test modules (fixtures live in conftest.py)."""

import io
import re


def code_sent_to(outbox: list, email: str) -> str:
    """The 6-digit code in the latest email to this address."""
    for mail in reversed(outbox):
        if mail.to == email:
            found = re.search(r"\b(\d{6})\b", mail.body)
            if found:
                return found.group(1)
    raise AssertionError(f"no code was emailed to {email}")


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


class FakeOcr:
    """Stands in for Tesseract: returns fixed text and counts the pictures it was given."""

    name = "fake"

    def __init__(self, text: str = "Recognised text from the picture", available: bool = True):
        self.text, self._available, self.calls = text, available, 0

    def available(self) -> bool:
        return self._available

    def image_to_text(self, image) -> str:
        self.calls += 1
        return self.text

    def status(self) -> dict:
        return {"status": "ok" if self._available else "not_configured", "detail": "fake OCR (tests)"}


def picture_bytes(fmt: str = "PNG", size: tuple[int, int] = (240, 80), mode: str = "RGB") -> bytes:
    """A real image file (PNG/JPEG) that Pillow can open."""
    from PIL import Image, ImageDraw

    image = Image.new(mode, size, "white" if mode != "1" else 1)
    if mode == "RGB":
        ImageDraw.Draw(image).text((10, 30), "SECTION 10", fill="black")
    buffer = io.BytesIO()
    image.save(buffer, fmt)
    return buffer.getvalue()


def pdf_bytes(pages: list[str]) -> bytes:
    """A PDF with one page per entry: a page with text, or a blank ("scanned") page for ""."""
    from reportlab.pdfgen import canvas

    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer)
    for text in pages:
        if text:
            pdf.drawString(72, 720, text)
        else:
            pdf.rect(72, 600, 200, 100, fill=1)  # an image-like mark with no text layer
        pdf.showPage()
    pdf.save()
    return buffer.getvalue()
