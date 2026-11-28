"""Pictures (PNG/JPEG) and scanned PDF pages are read with OCR."""

import shutil

import pytest

from app.documents import ocr
from app.documents.parser import MAX_PICTURE_PIXELS
from config.settings import get_settings
from tests.helpers import FakeOcr, pdf_bytes, picture_bytes



async def _upload(client, headers, name, data, content_type="application/octet-stream"):
    return await client.post("/documents/upload", headers=headers, files={"file": (name, data, content_type)})


async def _stored(client, headers, doc_id):
    return next(d for d in (await client.get("/documents", headers=headers)).json() if d["id"] == doc_id)


@pytest.mark.parametrize("name,fmt,mime", [
    ("photo.png", "PNG", "image/png"), ("scan.jpg", "JPEG", "image/jpeg"), ("SCAN.JPEG", "JPEG", "image/jpeg"),
])
async def test_picture_is_read_with_ocr(client, make_user, name, fmt, mime):
    h, _ = await make_user("ocr.pic@example.com")
    r = await _upload(client, h, name, picture_bytes(fmt))
    assert r.status_code == 201, r.text
    assert r.json()["mime_type"] == mime and r.json()["status"] == "ready"


async def test_picture_text_reaches_the_chat(client, make_user, monkeypatch):
    from app.chat import pipeline_client

    seen = {}

    class Recorder(pipeline_client.SimulatedPipeline):
        async def query(self, question, context_docs, history):
            seen["docs"] = context_docs
            return await super().query(question, context_docs, history)

    pipeline_client.set_pipeline(Recorder())
    try:
        ocr.set_ocr(FakeOcr("Section 10 of the Contract Act"))
        h, _ = await make_user("ocr.chat@example.com")
        doc = (await _upload(client, h, "page.png", picture_bytes())).json()
        conv = (await client.post("/conversations", json={"title": "t"}, headers=h)).json()["id"]
        r = await client.post(f"/chat/{conv}/message", json={"question": "Explain", "document_ids": [doc["id"]]}, headers=h)
        assert r.status_code == 200
        assert seen["docs"] == ["Section 10 of the Contract Act"]
    finally:
        pipeline_client.set_pipeline(None)


async def test_scanned_pdf_pages_are_read_with_ocr(client, make_user):
    engine = FakeOcr("Scanned page text")
    ocr.set_ocr(engine)
    h, _ = await make_user("ocr.scan@example.com")
    r = await _upload(client, h, "scan.pdf", pdf_bytes(["", ""]))
    assert r.status_code == 201 and r.json()["status"] == "ready"
    assert engine.calls == 2  # one OCR pass per page without a text layer


async def test_text_pdf_skips_ocr_and_mixed_pdf_only_reads_blank_pages(client, make_user):
    engine = FakeOcr("Scanned page text")
    ocr.set_ocr(engine)
    h, _ = await make_user("ocr.text@example.com")
    assert (await _upload(client, h, "typed.pdf", pdf_bytes(["Typed page one", "Typed page two"]))).status_code == 201
    assert engine.calls == 0
    assert (await _upload(client, h, "mixed.pdf", pdf_bytes(["Typed page", ""]))).status_code == 201
    assert engine.calls == 1


async def test_ocr_reads_at_most_the_page_limit(client, make_user, monkeypatch):
    monkeypatch.setattr(get_settings(), "ocr_max_pages", 3)
    engine = FakeOcr("page")
    ocr.set_ocr(engine)
    h, _ = await make_user("ocr.limit@example.com")
    assert (await _upload(client, h, "long-scan.pdf", pdf_bytes([""] * 6))).status_code == 201
    assert engine.calls == 3


async def test_picture_without_text_is_marked_failed(client, make_user):
    ocr.set_ocr(FakeOcr("   "))
    h, _ = await make_user("ocr.blank@example.com")
    r = await _upload(client, h, "blank.png", picture_bytes())
    assert r.status_code == 201 and r.json()["status"] == "failed"
    assert "No readable text" in (await _stored(client, h, r.json()["id"]))["error_message"]


async def test_picture_refused_when_ocr_is_not_installed(client, make_user):
    ocr.set_ocr(FakeOcr(available=False))
    h, _ = await make_user("ocr.off@example.com")
    r = await _upload(client, h, "photo.png", picture_bytes())
    assert r.status_code == 503 and "pictures" in r.json()["detail"]
    assert (await client.get("/documents", headers=h)).json() == []  # nothing half-stored


async def test_oversized_picture_refused_before_ocr(client, make_user):
    engine = FakeOcr()
    ocr.set_ocr(engine)
    side = int(MAX_PICTURE_PIXELS ** 0.5) + 100
    h, _ = await make_user("ocr.huge@example.com")
    r = await _upload(client, h, "huge.png", picture_bytes("PNG", (side, side), mode="1"))
    assert r.status_code == 422 and "too large" in r.json()["detail"]
    assert engine.calls == 0


@pytest.mark.parametrize("name,data", [
    ("fake.png", b"this is text, not a picture"),
    ("fake.jpg", b"%PDF-1.4 a pdf renamed to jpg"),
    ("broken.png", b"\x89PNG\r\n\x1a\n" + b"\x00" * 40),  # right signature, unreadable picture
])
async def test_fake_or_broken_pictures_rejected(client, make_user, name, data):
    h, _ = await make_user("ocr.fake@example.com")
    r = await _upload(client, h, name, data)
    assert r.status_code == 415, (name, r.text)


async def test_admin_legal_source_can_be_a_picture(client, make_user):
    ocr.set_ocr(FakeOcr("Ordinance text from a photo"))
    admin, _ = await make_user("ocr.admin@example.com", admin=True)
    data = {"title": "Ordinance", "document_type": "ordinance", "year": "2001", "source": "gazette"}
    r = await client.post("/admin/rag/documents", headers=admin, data=data, files={"file": ("ord.jpg", picture_bytes("JPEG"), "image/jpeg")})
    assert r.status_code == 202, r.text
    job = (await client.get(f"/admin/rag/jobs/{r.json()['job_id']}", headers=admin)).json()
    assert job["status"] == "completed", job


async def test_admin_system_page_reports_ocr(client, make_user):
    admin, _ = await make_user("ocr.sys@example.com", admin=True)
    services = (await client.get("/admin/system", headers=admin)).json()["services"]
    assert any(s["name"] == "Picture reading (OCR)" for s in services)


@pytest.mark.skipif(shutil.which("tesseract") is None, reason="Tesseract is not installed here (it is in the Docker image)")
def test_real_tesseract_reads_a_picture():
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("RGB", (900, 160), "white")
    ImageDraw.Draw(image).text((20, 40), "INDEMNITY CLAUSE 42", fill="black", font=ImageFont.load_default(size=64))
    engine = ocr.TesseractOcr(languages="eng")
    assert engine.available()
    assert "INDEMNITY" in engine.image_to_text(image).upper()


@pytest.mark.skipif(shutil.which("tesseract") is None, reason="Tesseract is not installed here (it is in the Docker image)")
@pytest.mark.parametrize("turned", [0, 90, 180, 270])
def test_real_tesseract_straightens_turned_pictures(turned):
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("RGB", (1500, 300), "white")
    draw = ImageDraw.Draw(image)
    draw.text((40, 60), "ROTATED PHONE PHOTO", fill="black", font=ImageFont.load_default(size=52))
    draw.text((40, 170), "Section twelve of the act", fill="black", font=ImageFont.load_default(size=52))
    text = ocr.TesseractOcr(languages="eng").image_to_text(image.rotate(turned, expand=True))
    assert "PHONE PHOTO" in text.upper(), (turned, text)


@pytest.mark.skipif(shutil.which("tesseract") is None, reason="Tesseract is not installed here (it is in the Docker image)")
def test_real_tesseract_reads_a_lone_short_word():
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("RGB", (500, 120), "white")
    ImageDraw.Draw(image).text((10, 30), "OK", fill="black", font=ImageFont.load_default(size=52))
    assert ocr.TesseractOcr(languages="eng").image_to_text(image).strip() == "OK"
