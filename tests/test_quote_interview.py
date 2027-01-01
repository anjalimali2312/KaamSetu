"""Tests for the guided quotation interview flow."""
import os
import tempfile

_tmp = tempfile.mkdtemp()
os.environ.setdefault("DB_PATH", os.path.join(_tmp, "qi_init.db"))
os.environ.setdefault("UPLOAD_DIR", os.path.join(_tmp, "qi_uploads"))
os.environ["LLM_PROVIDER"] = "mock"

import pytest  # noqa: E402

import config  # noqa: E402
import db  # noqa: E402
from agents import quote_interviewer  # noqa: E402
from app import create_app  # noqa: E402


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "qi.db"))
    monkeypatch.setattr(config, "UPLOAD_DIR", str(tmp_path / "uploads"))
    monkeypatch.setattr(config, "LLM_PROVIDER", "mock")
    monkeypatch.setattr(config, "OTP_MODE", "demo")
    app = create_app()
    app.config["TESTING"] = True
    with app.test_client() as c:
        yield c


def test_quote_interview_mock_full_flow_to_pdf(client):
    client.get("/switch/1", headers={"Referer": "http://localhost/"})  # Rekha (tailoring, team_size=6)

    # Guided view is default and includes "Write it myself" fallback link
    page = client.get("/jobs/1/quote").get_data(as_text=True)
    assert "Write it myself" in page
    assert "qi-summary" in page
    assert "data-voice" in page

    # Fallback free-text form still works
    manual = client.get("/jobs/1/quote?manual=1").get_data(as_text=True)
    assert 'name="description"' in manual
    assert "Use guided questions instead" in manual

    # Step through every question via POST /api/quote-interview/next
    answers = {}
    step = client.post("/api/quote-interview/next", json={"job_id": 1, "answers": answers}).get_json()
    assert not step["done"]
    assert step["total"] <= 8
    assert step["field"]["key"] == "scope"
    assert step["prefilled"] == "300 sets"

    given = {
        "scope": "300 school uniform sets",
        "materials": "Cotton fabric & thread",
        "workers": "6",
        "days": "21 days",
        "price": "98000",
        "warranty": "30 days rework",
        "start_date": "Tomorrow",
    }
    saw_prefilled_workers = False
    saw_suggested_price = False
    while not step["done"]:
        key = step["field"]["key"]
        if key == "workers" and step["prefilled"] == "6":
            saw_prefilled_workers = True
        if key == "price" and "Suggested, please check" in step["suggested_note"]:
            saw_suggested_price = True
        step = client.post(
            "/api/quote-interview/next",
            json={"job_id": 1, "answers": answers, "field_key": key, "answer": given[key]},
        ).get_json()
        answers = step["answers"]

    assert saw_prefilled_workers
    assert saw_suggested_price
    assert step["done"] is True

    # Confirm summary (preview only)
    preview = client.post(
        "/api/quote-interview/confirm",
        json={"job_id": 1, "answers": answers, "generate": False},
    )
    assert preview.status_code == 200
    assert preview.get_json()["ok"] is True

    # Confirm & generate quotation + PDF
    gen = client.post(
        "/api/quote-interview/confirm",
        json={"job_id": 1, "answers": answers, "generate": True},
    )
    assert gen.status_code == 200
    data = gen.get_json()
    qid = data["quotation_id"]
    quotation_page = client.get(f"/quotations/{qid}").get_data(as_text=True)
    assert "See it on the client side" not in quotation_page
    with client.application.app_context():
        q = db.quotation_dict(db.query("SELECT * FROM quotations WHERE id=?", (qid,), one=True))
        assert q["body"]["total"] == 98000
        assert "Cotton fabric & thread" in q["body"]["items"][0]["description"]
    pdf = client.get(f"/quotations/{qid}/pdf")
    assert pdf.status_code == 200 and pdf.data.startswith(b"%PDF")


def test_quote_interview_skip_path_uses_safe_defaults(client):
    client.get("/switch/1", headers={"Referer": "http://localhost/"})
    answers = {}
    step = client.post("/api/quote-interview/next", json={"job_id": 1, "answers": answers}).get_json()
    while not step["done"]:
        key = step["field"]["key"]
        step = client.post(
            "/api/quote-interview/next",
            json={"job_id": 1, "answers": answers, "field_key": key, "answer": "I don't know", "skip": True},
        ).get_json()
        answers = step["answers"]

    assert step["done"] is True
    assert answers["scope"] == "300 sets"
    assert answers["workers"] == "6"
    assert answers["materials"]  # filled with tailoring default
    assert answers["warranty"]  # safe default

    res = client.post(
        "/api/quote-interview/confirm",
        json={"job_id": 1, "answers": answers, "generate": False},
    )
    assert res.status_code == 200 and res.get_json()["ok"] is True


def test_quote_interview_missing_required_field_rejected(client):
    client.get("/switch/1", headers={"Referer": "http://localhost/"})
    # Missing materials and price
    incomplete = {"scope": "300 sets", "workers": "6", "days": "21 days"}
    res = client.post(
        "/api/quote-interview/confirm",
        json={"job_id": 1, "answers": incomplete, "generate": True},
    )
    assert res.status_code == 400
    body = res.get_json()
    assert body["ok"] is False
    missing_keys = {m["key"] for m in body["missing"]}
    assert {"materials", "price"} <= missing_keys


def test_tender_includes_extra_question_capped_at_8(client):
    with client.application.app_context():
        rekha = db.get_entrepreneur(1)
        tender = db.get_job(8)  # demo uniform tender with EMD
        fields = quote_interviewer.build_fields(rekha, tender, "en")
        assert len(fields) == 8
        assert any(f["key"] == "tender_note" for f in fields)

        suresh = db.get_entrepreneur(2)
        fab_job = db.get_job(3)
        fab_fields = quote_interviewer.build_fields(suresh, fab_job, "mr")
        mat = next(f for f in fab_fields if f["key"] == "materials")
        assert any("स्टील" in c for c in mat["choices"])
