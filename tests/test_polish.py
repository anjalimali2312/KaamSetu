"""Tests for the polish-for-judges features:
1. i18n strings across en/hi/mr on key pages
2. Writer agent extras: translate_message, client<->entrepreneur chat, portfolio_story + rated photo
3. Quotation edit & send flow with server-side total recalculation + voice editing hooks
4. ReadyPath retrieval service (TF-IDF / FAISS / Chroma) + official_link & verified_on in UI
5. Deployment config files present and .env ignored
"""
import io
import json
import os
import tempfile

from PIL import Image

_tmp = tempfile.mkdtemp()
os.environ["DB_PATH"] = os.path.join(_tmp, "polish.db")
os.environ["UPLOAD_DIR"] = os.path.join(_tmp, "uploads")
os.environ["LLM_PROVIDER"] = "mock"

import pytest  # noqa: E402

import config  # noqa: E402
import db  # noqa: E402
import i18n  # noqa: E402
import llm  # noqa: E402
from agents import advisor_agent, job_agent, writer_agent  # noqa: E402
from app import create_app  # noqa: E402
from services import retrieval  # noqa: E402


def _png_bytes():
    img = Image.new("RGB", (200, 120), color=(240, 248, 244))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "polish.db"))
    monkeypatch.setattr(config, "UPLOAD_DIR", str(tmp_path / "uploads"))
    monkeypatch.setattr(config, "LLM_PROVIDER", "mock")
    app = create_app()
    app.config["TESTING"] = True
    with app.test_client() as c:
        yield c


# ------------------------------------------------------------ 1. i18n everywhere
def test_i18n_keys_complete_and_render_hi_mr(client):
    for key, vals in i18n.STRINGS.items():
        for code in ("en", "hi", "mr"):
            assert vals.get(code), f"Missing {code} translation for i18n key '{key}'"

    client.get("/lang/mr")
    home_mr = client.get("/").get_data(as_text=True)
    assert "कौशल्याला व्यवसायाशी जोडूया" in home_mr
    assert "मला काम हवे आहे" in home_mr
    assert 'class="top-nav"' not in home_mr

    client.get("/switch/1")
    jobs_mr = client.get("/jobs").get_data(as_text=True)
    assert "अर्ज करण्यास तयार" in jobs_mr
    assert "निविदा" in jobs_mr

    client.get("/lang/hi")
    profile_hi = client.get("/profile").get_data(as_text=True)
    assert "व्यवसाय की तैयारी" in profile_hi
    assert "पोर्टफोलियो" in profile_hi

    client.get("/lang/en")


# ------------------------------------------------------------ 2. Writer extras + chat
def test_writer_translate_message_and_chat_routes(client, monkeypatch):
    mock_res = writer_agent.translate_message("उद्या काम सुरू करूया का?", target_lang="en", source_lang="mr")
    assert mock_res["mode"] == "mock"
    assert "उद्या काम सुरू करूया का?" in mock_res["text"]

    monkeypatch.setattr(writer_agent.llm, "is_mock", lambda: False)
    monkeypatch.setattr(
        writer_agent.llm,
        "complete_json",
        lambda system, user, images=None, max_tokens=1800: {
            "text": "Can we start the work tomorrow?",
            "source_lang": "mr",
        },
    )
    res = client.post("/api/translate", json={"text": "उद्या काम सुरू करूया का?", "target_lang": "en"})
    assert res.status_code == 200
    assert res.get_json()["text"] == "Can we start the work tomorrow?"

    client.get("/switch/1")
    r = client.post("/jobs/1/messages", data={"sender_role": "entrepreneur", "text": "मी उद्या येते."})
    assert r.status_code == 302
    html = client.get("/jobs/1").get_data(as_text=True)
    assert "मी उद्या येते." in html
    assert "translate-btn" in html


def test_writer_portfolio_story_with_rated_photo(client, monkeypatch):
    job = {"card": {"title": "School uniforms: 300 sets", "work_type": "tailoring", "quantity": "300 sets"}}
    story_mock = writer_agent.portfolio_story(job, score=5, note="Delivered on time", photos=["a.png"])
    assert "School uniforms: 300 sets" in story_mock
    assert "5/5" in story_mock
    assert "1 work photo" in story_mock

    monkeypatch.setattr(writer_agent.llm, "is_mock", lambda: False)
    monkeypatch.setattr(
        writer_agent.llm,
        "complete_json",
        lambda system, user, images=None, max_tokens=1800: {
            "story": "Delivered 300 school uniform sets on time with a 5/5 client rating."
        },
    )
    story_llm = writer_agent.portfolio_story(job, score=5, note="Delivered on time", photos=[{"caption": "done.png"}])
    assert "300 school uniform sets" in story_llm

    monkeypatch.setattr(writer_agent.llm, "is_mock", lambda: True)
    client.get("/client/switch/1")
    r = client.post("/client/post", data={"text": "Need 50 aprons in Pune. Budget Rs 10,000 to Rs 15,000."})
    assert r.status_code == 302
    with client.application.app_context():
        jid = db.query("SELECT id FROM jobs ORDER BY id DESC LIMIT 1", one=True)["id"]
    client.get("/switch/1")
    qr = client.post(f"/jobs/{jid}/quote", data={"description": "Stitch in 5 days"})
    qid = int(qr.headers["Location"].rstrip("/").split("/")[-1])
    assert client.post(f"/client/quotations/{qid}/accept").status_code == 302
    rate_r = client.post(
        f"/jobs/{jid}/rate",
        data={
            "score": "5",
            "note": "Very neat aprons",
            "photos": (io.BytesIO(_png_bytes()), "aprons.png"),
        },
        content_type="multipart/form-data",
    )
    assert rate_r.status_code == 302
    prof_html = client.get("/profile").get_data(as_text=True)
    assert "Very neat aprons" in prof_html
    assert "1 work photo" in prof_html


def test_client_post_falls_back_to_transparent_basic_draft(client, monkeypatch):
    client.get("/client/switch/1")
    text = "Need 50 aprons in Pune by 15 March. Budget Rs 10,000 to Rs 15,000."

    def fail_job_card(*args, **kwargs):
        raise llm.LLMError("LLM provider request timed out")

    monkeypatch.setattr(job_agent, "make_job_card", fail_job_card)
    response = client.post("/client/post", data={"text": text}, follow_redirects=True)
    assert response.status_code == 200
    page = response.get_data(as_text=True)
    assert "basic draft" in page.lower()
    assert text in page

    with client.application.app_context():
        job = db.get_job(db.query(
            "SELECT id FROM jobs WHERE source='private' ORDER BY id DESC LIMIT 1", one=True
        )["id"])
    assert job["card"]["basic_draft"] is True
    assert job["card"]["client_description"] == text


def test_llm_transport_timeout_is_normalized(monkeypatch):
    def timeout(*args, **kwargs):
        raise llm.requests.Timeout()

    monkeypatch.setattr(llm.requests, "post", timeout)
    with pytest.raises(llm.LLMError, match="request timed out"):
        llm._post("https://example.test", {})


# ------------------------------------------------------------ 3. Quotation edit
def test_quotation_edit_recalculates_total_and_sends(client):
    client.get("/switch/1")
    r = client.post("/jobs/1/quote", data={"description": "I will stitch 300 sets in 3 weeks"})
    assert r.status_code == 302
    qid = int(r.headers["Location"].rstrip("/").split("/")[-1])

    with client.application.app_context():
        q = db.query("SELECT status FROM quotations WHERE id=?", (qid,), one=True)
        assert q["status"] == "draft"

    edit_html = client.get(f"/quotations/{qid}/edit").get_data(as_text=True)
    assert "data-voice" in edit_html
    assert "add-item-btn" in edit_html

    upd = client.post(
        f"/quotations/{qid}/edit",
        data={
            "intro_message": "Updated professional intro.",
            "item_description": ["Fabric and buttons", "Stitching labour"],
            "item_qty": ["300", "300"],
            "item_unit": ["set", "set"],
            "item_unit_price": ["200", "150"],
            "advance_pct": "50",
            "validity_days": "21",
            "payment_terms": "50% advance; balance on delivery.",
            "action": "send",
        },
        follow_redirects=True,
    )
    assert upd.status_code == 200
    view_html = upd.get_data(as_text=True)
    assert "Updated professional intro." in view_html
    assert "105,000" in view_html  # 300*200 + 300*150 = 105,000
    assert "50%" in view_html

    with client.application.app_context():
        q_after = db.quotation_dict(db.query("SELECT * FROM quotations WHERE id=?", (qid,), one=True))
        assert q_after["status"] == "sent"
        assert q_after["body"]["total"] == 105000.0
        assert len(q_after["body"]["items"]) == 2

    job_html = client.get("/jobs/1").get_data(as_text=True)
    assert "Create quotation" not in job_html
    assert "Applied" in job_html
    assert "Your quotation has been sent to the client." in job_html
    assert "The checks below explain how you match this job." in job_html
    assert "Ready to apply" not in job_html
    assert f"Quotation #{qid}" in job_html
    assert "sent" in job_html
    assert "Applied" in client.get("/jobs").get_data(as_text=True)
    applied_jobs = client.get("/jobs?status=applied").get_data(as_text=True)
    assert "School uniforms: 300 sets" in applied_jobs
    assert "Hospital staff scrubs: 150 sets" not in applied_jobs

    pdf = client.get(f"/quotations/{qid}/pdf")
    assert pdf.status_code == 200 and pdf.data.startswith(b"%PDF")


# ------------------------------------------------------------ 4. ReadyPath retrieval
def test_readypath_retrieval_and_provenance(client):
    udyam_hits = retrieval.retrieve("udyam msme registration", top_k=2)
    assert udyam_hits and udyam_hits[0]["key"] == "udyam"
    assert udyam_hits[0]["official_link"] == "https://udyamregistration.gov.in"
    assert "verified_on" in udyam_hits[0]

    emd_hits = retrieval.retrieve("earnest money deposit exemption udyam", top_k=2)
    assert any(h["key"] == "emd_exemption" for h in emd_hits)

    fssai_hits = retrieval.retrieve("fssai food catering licence", top_k=1)
    assert fssai_hits and fssai_hits[0]["key"] == "fssai"

    rpl_hits = retrieval.retrieve("prior learning skill certificate", top_k=2)
    assert any(h["key"] == "certificate" for h in rpl_hits)

    client.get("/switch/1")
    detail_html = client.get("/jobs/8").get_data(as_text=True)  # demo uniform tender needing Udyam + GST
    assert "Official website" in detail_html
    assert "udyamregistration.gov.in" in detail_html
    assert "Not yet verified against official site" in detail_html
    assert f"retrieval: {retrieval.active_backend()}" not in detail_html
    client.application.config["DEBUG"] = True
    debug_html = client.get("/jobs/8").get_data(as_text=True)
    assert f"retrieval: {retrieval.active_backend()}" in debug_html
    client.application.config["DEBUG"] = False

    # Advisor plan keeps verified_on when present in policy notes
    with client.application.app_context():
        rekha = db.get_entrepreneur(1)
        plan = advisor_agent.plan(
            rekha,
            {
                "requirements": [
                    {"id": "r1", "type": "registration", "name": "udyam", "met": False,
                     "text": "Udyam", "gap": "Missing Udyam"}
                ],
                "money": {"note": "Deposit Rs 25,000 is needed. With Udyam registration it may be exempt."},
            },
            "en",
        )
        assert len(plan["steps"]) >= 1
        assert plan["retrieval_backend"] in ("tfidf", "faiss", "chroma")


# ------------------------------------------------------------ 5. Deployment configs
def test_deployment_files_and_gitignore():
    for name in ("Procfile", "render.yaml", "Dockerfile"):
        assert os.path.exists(os.path.join(config.BASE_DIR, name)), f"Missing {name}"
    with open(os.path.join(config.BASE_DIR, ".gitignore"), encoding="utf-8") as f:
        lines = {line.strip() for line in f}
    assert ".env" in lines
