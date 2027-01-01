"""Tests for the must-build features:
1. Photo evidence upload + document_agent.extract_from_image (verified=0)
2. Better tender extraction: multi-page text PDF, scanned image-only PDF, and mixed annexure PDF
3. /profile/edit readiness update + hash-based match re-run
4. Voice replies (TTS): POST /api/tts (Sarvam & Bhashini) + UI hooks
5. Marathi speech input: POST /api/speech (Sarvam & Bhashini) + static/app.js
"""
import base64
import io
import json
import os
import re
import tempfile

from PIL import Image, ImageDraw
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

_tmp = tempfile.mkdtemp()
os.environ["DB_PATH"] = os.path.join(_tmp, "must_build.db")
os.environ["UPLOAD_DIR"] = os.path.join(_tmp, "uploads")
os.environ["LLM_PROVIDER"] = "mock"

import pytest  # noqa: E402

import config  # noqa: E402
import db  # noqa: E402
from agents import document_agent  # noqa: E402
from app import create_app  # noqa: E402
from services import speech as speech_service  # noqa: E402
from services import text_extract  # noqa: E402


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "")).strip().lower()


def _make_image_bytes(text: str = "Bill Rs 45,000 - 150 school uniforms", fmt: str = "PNG") -> bytes:
    img = Image.new("RGB", (640, 260), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.rectangle([10, 10, 630, 250], outline=(31, 111, 92), width=3)
    draw.text((30, 40), text, fill=(20, 20, 20))
    buf = io.BytesIO()
    img.save(buf, format=fmt)
    return buf.getvalue()


def _make_text_pdf(pages_text: list) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    _, height = A4
    for lines in pages_text:
        y = height - 60
        for line in lines:
            c.drawString(50, y, line)
            y -= 20
        c.showPage()
    c.save()
    return buf.getvalue()


def _make_scanned_pdf(pages_lines: list) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    width, height = A4
    for lines in pages_lines:
        img = Image.new("RGB", (1000, 1400), color=(250, 250, 246))
        draw = ImageDraw.Draw(img)
        y = 80
        for line in lines:
            draw.text((60, y), line, fill=(10, 10, 10))
            y += 45
        ibuf = io.BytesIO()
        img.save(ibuf, format="JPEG", quality=85)
        ibuf.seek(0)
        c.drawImage(ImageReader(ibuf), 0, 0, width=width, height=height)
        c.showPage()
    c.save()
    return buf.getvalue()


def _make_mixed_pdf(text_pages: list, scan_pages: list) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    width, height = A4
    for lines in text_pages:
        y = height - 60
        for line in lines:
            c.drawString(50, y, line)
            y -= 20
        c.showPage()
    for lines in scan_pages:
        img = Image.new("RGB", (900, 1200), color=(255, 255, 255))
        draw = ImageDraw.Draw(img)
        y = 80
        for line in lines:
            draw.text((60, y), line, fill=(0, 0, 0))
            y += 40
        ibuf = io.BytesIO()
        img.save(ibuf, format="JPEG", quality=85)
        ibuf.seek(0)
        c.drawImage(ImageReader(ibuf), 0, 0, width=width, height=height)
        c.showPage()
    c.save()
    return buf.getvalue()


@pytest.fixture()
def client():
    app = create_app()
    app.config["TESTING"] = True
    with app.test_client() as c:
        yield c


# ------------------------------------------------------------ 1. Photo evidence
def test_extract_from_image_mock_and_vision(monkeypatch):
    img_bytes = _make_image_bytes("Invoice #104 - 200 shirts - Rs 60,000")
    mock_out = document_agent.extract_from_image(img_bytes, "image/png", "mr", note="School bill")
    assert mock_out["title"] == "School bill"
    assert mock_out["kind"] == "work_photo"

    captured = {}

    def fake_complete(system, user, images=None, max_tokens=1800, json_mode=False, timeout=90):
        captured["images"] = images
        captured["json_mode"] = json_mode
        return json.dumps({
            "title": "Invoice #104 for 200 shirts",
            "kind": "bill",
            "work_type": "tailoring",
            "quantity": "200 shirts",
            "amount_rs": 60000,
            "date": "2026-10-12",
            "issuer": "Sunrise School",
            "summary": "Bill for 200 stitched shirts.",
            "client_note": "",
        })

    monkeypatch.setattr(document_agent.llm, "is_mock", lambda: False)
    monkeypatch.setattr(document_agent.llm, "complete", fake_complete)
    out = document_agent.extract_from_image(img_bytes, "image/png", "en")
    assert captured["images"] == [("image/png", img_bytes)]
    assert captured["json_mode"] is True
    assert out["kind"] == "bill"
    assert out["amount_rs"] == 60000.0
    assert out["work_type"] == "tailoring"


def test_profile_photo_evidence_upload_is_self_reported(client):
    client.get("/switch/1")
    img_bytes = _make_image_bytes("Past work bill - Rs 25,000")
    resp = client.post(
        "/profile/evidence",
        data={"photo": (io.BytesIO(img_bytes), "bill.png"), "note": "Boutique blouse order"},
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert "Boutique blouse order" in html
    assert "Self-reported" in html
    with client.application.app_context():
        row = db.query("SELECT * FROM portfolio WHERE entrepreneur_id=1 ORDER BY id DESC LIMIT 1", one=True)
        assert row["verified"] == 0
        details = json.loads(row["details"])
        assert details["image_file"].endswith(".png")
    served = client.get(f"/uploads/{details['image_file']}")
    assert served.status_code == 200 and served.data.startswith(b"\x89PNG")
    assert client.get("/uploads/../app.py").status_code == 404


# ------------------------------------------------------------ 2. Tender extraction (3 PDFs)
def test_tender_pdf_1_multipage_text(client):
    pdf1 = _make_text_pdf([
        ["DEMO TENDER NOTICE - Supply of 800 school uniform sets.",
         "Location: Pune. Delivery within 60 days of work order."],
        ["Bidders must be registered on the Udyam portal.",
         "Bidders must hold a valid GST registration.",
         "The bidder must have a PAN card.",
         "The bidder's annual turnover must be at least Rs 5 lakh.",
         "The bidder must have at least 3 years of experience in garment stitching."],
        ["Earnest money deposit of Rs 25,000 is required.",
         "Micro and small enterprises registered on Udyam are exempt from the earnest money deposit.",
         "Payment within 45 days of delivery."],
    ])
    doc = text_extract.extract_document("uniform_tender.pdf", pdf1)
    assert doc["page_count"] == 3
    assert doc["is_scanned"] is False
    card = document_agent.extract_requirements(doc["text"])
    types = {(r["type"], r.get("name", "")) for r in card["requirements"]}
    assert ("registration", "udyam") in types
    assert ("registration", "gst") in types
    assert ("registration", "pan") in types
    assert ("turnover", "") in types
    assert ("experience", "") in types
    assert card["money"]["emd_rs"] == 25000
    assert card["money"]["emd_exempt_if_udyam"] is True
    assert card["money"]["payment_days"] == 45
    for r in card["requirements"]:
        assert _norm(r["source_quote"]) in _norm(doc["text"])

    client.get("/switch/1")
    resp = client.post(
        "/tenders",
        data={"file": (io.BytesIO(pdf1), "uniform_tender.pdf")},
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert resp.status_code == 200
    assert "Udyam" in resp.get_data(as_text=True)


def test_tender_pdf_2_scanned_image_only(client, monkeypatch):
    pdf2 = _make_scanned_pdf([
        ["DEMO TENDER NOTICE - Steel gate fabrication.",
         "Bidders must hold a valid GST registration."],
        ["The bidder must have at least 5 years of experience.",
         "Earnest money deposit of Rs 40,000 is required."],
    ])
    doc = text_extract.extract_document("scanned_tender.pdf", pdf2)
    assert doc["page_count"] == 2
    assert doc["is_scanned"] is True
    assert len(doc["page_images"]) == 2

    seen_images = []

    def fake_complete(system, user, images=None, max_tokens=1800, json_mode=False, timeout=90):
        seen_images.extend(images or [])
        return json.dumps({
            "source_text": (
                "DEMO TENDER NOTICE - Steel gate fabrication. "
                "Bidders must hold a valid GST registration. "
                "The bidder must have at least 5 years of experience."
            ),
            "card": {
                "title": "TENDER: Steel gate fabrication",
                "work_type": "fabrication",
                "requirements": [
                    {
                        "id": "r1", "type": "registration", "name": "gst",
                        "text": "Valid GST registration", "severity": "fixable",
                        "source_quote": "Bidders must hold a valid GST registration",
                    },
                    {
                        "id": "r2", "type": "experience", "threshold": 5,
                        "text": "At least 5 years of experience", "severity": "blocking",
                        "source_quote": "This invented quote is not in the scan",
                    },
                ],
                "money": {"emd_rs": 40000, "emd_exempt_if_udyam": False, "payment_days": 30},
            },
        })

    monkeypatch.setattr(document_agent.llm, "is_mock", lambda: False)
    monkeypatch.setattr(document_agent.llm, "complete", fake_complete)
    card, source = document_agent.extract_from_pdf_images(doc["page_images"], "en")
    assert len(seen_images) == 2
    assert card["requirements"][0]["source_quote"] in source
    assert card["requirements"][1]["source_quote"] == ""  # unverifiable quote blanked

    client.get("/switch/2")
    resp = client.post(
        "/tenders",
        data={"file": (io.BytesIO(pdf2), "scanned_tender.pdf")},
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert resp.status_code == 200
    assert "Steel gate fabrication" in resp.get_data(as_text=True)


def test_tender_pdf_3_mixed_multipage_and_chunking(monkeypatch):
    pdf3 = _make_mixed_pdf(
        text_pages=[
            ["DEMO TENDER NOTICE - Daily catering for district office.",
             "Bidders must hold FSSAI registration."],
            ["The bidder's annual turnover must be at least Rs 10 lakh.",
             "The bidder must have completed at least one similar work of value Rs 4 lakh.",
             "Payment within 30 days of invoice."],
        ],
        scan_pages=[
            ["ANNEXURE A: Supervisor must hold a valid hygiene certificate."],
        ],
    )
    doc = text_extract.extract_document("mixed_catering_tender.pdf", pdf3)
    assert doc["page_count"] == 3
    assert doc["is_scanned"] is False
    # Only the scanned annexure page should be extracted as an image
    assert len(doc["page_images"]) == 1
    assert "FSSAI" in doc["text"]

    # Also test chunk merging in extract_requirements for oversized multi-page tenders
    long_text = (
        "Bidders must hold a valid GST registration. "
        + ("General condition line for testing chunk overlap. " * 600)
        + "The bidder must have at least 4 years of experience."
    )
    calls = []

    def fake_complete_json(system, user, images=None, max_tokens=1800):
        calls.append(user)
        if "valid GST" in user and "4 years" in user:
            return {"title": "Long Tender", "requirements": [], "money": {}}
        if "valid GST" in user:
            return {
                "title": "Long Tender",
                "work_type": "other",
                "requirements": [
                    {"id": "r1", "type": "registration", "name": "gst", "text": "GST",
                     "severity": "fixable", "source_quote": "Bidders must hold a valid GST registration"}
                ],
                "money": {"emd_rs": 10000, "emd_exempt_if_udyam": False, "payment_days": 30},
            }
        return {
            "title": "Long Tender",
            "work_type": "other",
            "requirements": [
                {"id": "r1", "type": "experience", "threshold": 4, "text": "4 years",
                 "severity": "blocking", "source_quote": "The bidder must have at least 4 years of experience"}
            ],
            "money": {"emd_rs": 10000, "emd_exempt_if_udyam": False, "payment_days": 45},
        }

    monkeypatch.setattr(document_agent.llm, "is_mock", lambda: False)
    monkeypatch.setattr(document_agent.llm, "complete_json", fake_complete_json)
    merged = document_agent.extract_requirements(long_text)
    assert len(calls) >= 2
    assert len(merged["requirements"]) == 2
    for r in merged["requirements"]:
        assert _norm(r["source_quote"]) in _norm(long_text)


# ------------------------------------------------------------ 3. Profile edit & re-match
def test_profile_edit_updates_readiness_and_reruns_match(client):
    client.get("/switch/1")  # Rekha initially lacks Udyam + GST
    before_html = client.get("/jobs/8").get_data(as_text=True)  # demo school uniform tender
    assert "Preparation required" in before_html

    edit_page = client.get("/profile/edit").get_data(as_text=True)
    assert "I now have <strong>Udyam</strong>" in edit_page
    assert "I now have <strong>GST</strong>" in edit_page

    resp = client.post(
        "/profile/edit",
        data={
            "udyam": "1",
            "gst": "1",
            "pan": "1",
            "bank_account": "1",
            "annual_turnover_lakh": "4.5",
            "working_capital_lakh": "0.8",
            "certificates": "tailoring",
            "district": "Satara",
            "years_experience": "6",
            "team_size": "6",
            "largest_past_job_lakh": "1.0",
            "next": "jobs",
        },
        follow_redirects=True,
    )
    assert resp.status_code == 200
    after_html = client.get("/jobs/8").get_data(as_text=True)
    assert "Ready to apply" in after_html
    with client.application.app_context():
        rekha = db.get_entrepreneur(1)
        assert rekha["readiness"]["udyam"] is True
        assert rekha["readiness"]["gst"] is True
        assert rekha["readiness"]["annual_turnover_lakh"] == 4.5
        assert rekha["readiness"]["certificates"] == ["tailoring"]


# ------------------------------------------------------------ 4 & 5. Speech (STT & TTS)
def test_speech_endpoints_unconfigured_and_validation(client, monkeypatch):
    monkeypatch.setattr(config, "SPEECH_PROVIDER", "none")
    assert client.post("/api/speech").status_code == 400
    r = client.post(
        "/api/speech",
        data={"audio": (io.BytesIO(b"RIFFfakewav"), "test.wav"), "lang": "mr"},
        content_type="multipart/form-data",
    )
    assert r.status_code == 501
    assert r.get_json()["code"] == "not_configured"

    assert client.post("/api/tts", json={"text": ""}).status_code == 400
    t = client.post("/api/tts", json={"text": "नमस्कार", "lang": "mr"})
    assert t.status_code == 501


def test_speech_sarvam_stt_and_tts(client, monkeypatch):
    monkeypatch.setattr(config, "SPEECH_PROVIDER", "sarvam")
    monkeypatch.setattr(config, "SARVAM_API_KEY", "test-sarvam-key")

    class FakeResp:
        def __init__(self, payload, status_code=200):
            self._payload = payload
            self.status_code = status_code
            self.text = json.dumps(payload)

        def json(self):
            return self._payload

    calls = []

    def fake_post(url, headers=None, files=None, data=None, json=None, timeout=60):
        calls.append({"url": url, "headers": headers, "data": data, "json": json})
        if url.endswith("/speech-to-text"):
            return FakeResp({"transcript": "माझे नाव मीना आहे", "language_code": "mr-IN"})
        return FakeResp({"audios": [base64.b64encode(b"RIFFwavdata").decode("ascii")]})

    monkeypatch.setattr(speech_service.requests, "post", fake_post)

    stt = client.post(
        "/api/speech",
        data={"audio": (io.BytesIO(b"fake-audio-bytes"), "clip.webm"), "lang": "mr"},
        content_type="multipart/form-data",
    )
    assert stt.status_code == 200
    body = stt.get_json()
    assert body["text"] == "माझे नाव मीना आहे"
    assert body["provider"] == "sarvam"
    assert calls[0]["headers"]["api-subscription-key"] == "test-sarvam-key"
    assert calls[0]["data"]["language_code"] == "mr-IN"

    tts = client.post("/api/tts", json={"text": "नमस्कार", "lang": "mr"})
    assert tts.status_code == 200
    assert tts.mimetype == "audio/wav"
    assert tts.data == b"RIFFwavdata"
    assert calls[1]["json"]["language_code"] == "mr-IN"


def test_speech_bhashini_stt_and_tts(client, monkeypatch):
    monkeypatch.setattr(config, "SPEECH_PROVIDER", "bhashini")
    monkeypatch.setattr(config, "BHASHINI_INFERENCE_KEY", "test-bhashini-key")
    monkeypatch.setattr(config, "BHASHINI_ASR_SERVICE_ID", "asr-mr")
    monkeypatch.setattr(config, "BHASHINI_TTS_SERVICE_ID", "tts-mr")

    class FakeResp:
        def __init__(self, payload):
            self._payload = payload
            self.status_code = 200
            self.text = json.dumps(payload)

        def json(self):
            return self._payload

    def fake_post(url, headers=None, json=None, timeout=60):
        task_type = json["pipelineTasks"][0]["taskType"]
        if task_type == "asr":
            return FakeResp({"pipelineResponse": [{"output": [{"source": "हो मला काम हवे आहे"}]}]})
        audio_b64 = base64.b64encode(b"RIFFbhashini").decode("ascii")
        return FakeResp({"pipelineResponse": [{"audio": [{"audioContent": audio_b64}]}]})

    monkeypatch.setattr(speech_service.requests, "post", fake_post)

    stt = client.post(
        "/api/speech",
        data={"audio": (io.BytesIO(b"audio"), "note.wav"), "lang": "mr"},
        content_type="multipart/form-data",
    )
    assert stt.status_code == 200
    assert stt.get_json()["text"] == "हो मला काम हवे आहे"
    assert stt.get_json()["provider"] == "bhashini"

    tts = client.post("/api/tts", json={"text": "नमस्कार", "lang": "mr"})
    assert tts.status_code == 200
    assert tts.data == b"RIFFbhashini"


def test_frontend_uses_api_speech_and_tts(client, monkeypatch):
    monkeypatch.setattr(config, "OTP_MODE", "demo")
    client.post("/login", data={"phone": "9876543210"})
    login = client.post(
        "/login/verify",
        data={"otp": "123456", "role": "entrepreneur"},
    )
    assert login.status_code == 302

    js_path = os.path.join(config.BASE_DIR, "static", "app.js")
    with open(js_path, encoding="utf-8") as f:
        js = f.read()
    assert "/api/speech" in js
    assert "MediaRecorder" in js
    assert "!window.SERVER_SPEECH && BrowserRec" in js
    assert "speechSynthesis" in js
    assert "/api/tts" in js

    onboard_html = client.get("/onboard").get_data(as_text=True)
    assert "auto-tts" in onboard_html
    assert "SPEECH_LABELS" in onboard_html
