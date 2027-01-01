"""Smoke test for the whole golden path, run in mock mode (no API key needed).  Run:  pytest -q"""
import itertools
import os
import tempfile

_tmp = tempfile.mkdtemp()
os.environ["DB_PATH"] = os.path.join(_tmp, "test.db")
os.environ["UPLOAD_DIR"] = os.path.join(_tmp, "uploads")
os.environ["LLM_PROVIDER"] = "mock"

import pytest  # noqa: E402

from agents import document_agent, matching_agent, verifier  # noqa: E402
from agents.common import trade_group  # noqa: E402
import config  # noqa: E402
import db  # noqa: E402
from app import create_app  # noqa: E402

_test_phone_numbers = itertools.count(7000000000)


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setattr(config, "OTP_MODE", "demo")
    app = create_app()
    app.config["TESTING"] = True
    with app.test_client() as c:
        phone = str(next(_test_phone_numbers))
        c.post("/login", data={"phone": phone})
        login = c.post("/login/verify", data={"otp": "123456", "role": "entrepreneur"})
        assert login.status_code == 302 and login.headers["Location"].endswith("/onboard")
        yield c


def test_pages_load(client):
    for path in ["/", "/health", "/onboard"]:
        assert client.get(path, follow_redirects=True).status_code == 200


def test_persona_job_board_labels(client):
    client.get("/switch/1")  # Rekha, tailoring
    html = client.get("/jobs").get_data(as_text=True)
    assert "School uniforms: 300 sets" in html
    assert "Ready to apply" in html
    assert "Preparation required" in html


def test_job_filters_location_deadline_budget_and_type(client):
    client.get("/switch/1")
    html = client.get(
        "/jobs?all=1&location=nashik&deadline_to=2027-01-31"
        "&budget_min=25000&budget_max=50000&source=private"
    ).get_data(as_text=True)
    assert "Event lunch for 150 guests" in html
    assert "Daily office tiffin supply: 60 meals" not in html
    assert "Main gate grill and shutter repair" not in html


def test_show_all_jobs_clears_active_filters(client):
    client.get("/switch/1")
    html = client.get("/jobs?location=nashik").get_data(as_text=True)
    assert 'href="/jobs?all=1"' in html
    assert 'href="/jobs?all=1&amp;location=nashik"' not in html


def test_not_eligible_tender(client):
    client.get("/switch/2")  # Suresh, fabrication
    html = client.get("/jobs").get_data(as_text=True)
    assert "Not currently eligible" in html


def test_mismatched_trade_is_not_eligible(client):
    with client.application.app_context():
        suresh = db.get_entrepreneur(2)  # fabrication
        scrubs = db.get_job(2)  # tailoring
        tiffin = db.get_job(7)  # catering
        r1 = matching_agent.match(suresh, scrubs, "en")
        r2 = matching_agent.match(suresh, tiffin, "en")
        assert r1["label"] == "not_eligible"
        assert "tailoring" in r1["requirements"][0]["gap"]
        assert "fabrication" in r1["requirements"][0]["gap"]
        assert r2["label"] == "not_eligible"
        assert "catering" in r2["requirements"][0]["gap"]


@pytest.mark.parametrize(
    ("profile_trade", "expected_group"),
    [
        ("कैटरिंग", "catering"),
        ("खानपान", "catering"),
        ("स्वयंपाक", "catering"),
        ("सिलाई", "tailoring"),
        ("शिवणकाम", "tailoring"),
        ("वेल्डिंग", "fabrication"),
        ("लोखंडी काम", "fabrication"),
    ],
)
def test_trade_group_matches_hindi_and_marathi_terms(profile_trade, expected_group):
    assert trade_group(profile_trade) == expected_group


def test_hindi_profile_shows_matching_catering_jobs(client):
    with client.application.app_context():
        eid = db.execute(
            "INSERT INTO entrepreneurs(name, trade, capability, readiness, created_at) VALUES (?,?,?,?,?)",
            ("Savita", "कैटरिंग", "{}", "{}", db.now()),
        )
    with client.session_transaction() as session:
        session["entrepreneur_id"] = eid

    html = client.get("/jobs").get_data(as_text=True)
    assert "Event lunch for 150 guests" in html
    assert "Daily office tiffin supply: 60 meals" in html

    all_jobs = client.get("/jobs?all=1").get_data(as_text=True)
    assert "School uniforms: 300 sets" in all_jobs


def test_rules_labels():
    app = create_app()
    with app.app_context():
        rekha = db.get_entrepreneur(1)
        tender = [db.job_dict(r) for r in db.query("SELECT * FROM jobs WHERE source='tender' ORDER BY id")][0]
        res = matching_agent.match(rekha, tender, "en")
        assert res["label"] == "prepare"  # needs Udyam + GST, meets turnover and experience
        assert res["verifier"]["ok"]


def test_verifier_catches_invented_quote_and_wrong_label():
    job = {"source_text": "The bidder must hold GST."}
    result = {"label": "ready", "requirements": [{"id": "r1", "quote": "This sentence is not in the tender"}]}
    out = verifier.verify_match(result, job, {"label": "prepare"})
    assert not out["ok"] and out["final_label"] == "prepare"
    assert out["overridden"] is True
    assert result["requirements"][0]["quote"] == ""


def test_verifier_mock_skips_second_pass():
    job = {"source_text": "Bidders must hold GST."}
    result = {"label": "prepare", "reason": "The tender waives every deposit.",
              "requirements": [{"id": "r1", "quote": "Bidders must hold GST."}]}
    out = verifier.verify_match(result, job, {"label": "prepare"})
    assert out["ok"] and out["overridden"] is False


def test_verifier_logs_issues_and_pass2(client, monkeypatch):
    job = {"id": 8, "source_text": "The bidder must hold GST."}
    result = {"label": "ready", "requirements": [{"id": "r1", "quote": "not in tender"}]}
    with client.application.app_context():
        verifier.verify_match(result, job, {"label": "prepare"}, entrepreneur_id=2, job_id=8)
        kinds = [r["kind"] for r in db.query("SELECT kind FROM verifier_log WHERE job_id=8")]
    assert "quote" in kinds and "label" in kinds

    def fake_json(system, user, images=None, max_tokens=1800):
        return {"unsupported": [{"claim": "EMD is Rs 1", "why": "The tender does not mention this deposit"}]}

    monkeypatch.setattr(verifier.llm, "is_mock", lambda: False)
    monkeypatch.setattr(verifier.llm, "complete_json", fake_json)
    job = {"id": 3, "source_text": "Bidders must hold a valid GST registration."}
    result = {
        "label": "prepare",
        "reason": "The tender asks for a deposit of Rs 1.",
        "requirements": [{"id": "r1", "quote": "Bidders must hold a valid GST registration."}],
    }
    with client.application.app_context():
        out = verifier.verify_match(result, job, {"label": "prepare"}, entrepreneur_id=1, job_id=3)
        rows = db.query("SELECT kind, issue FROM verifier_log WHERE job_id=?", (3,))
    assert out["final_label"] == "prepare"
    assert any(i.startswith("Unsupported claim:") for i in out["issues"])
    assert any(r["kind"] == "unsupported" for r in rows)


def test_json_extract_repairs_trailing_comma():
    import llm
    assert llm.extract_json('```json\n{"a": 1,}\n```') == {"a": 1}


def test_eval_labelled_cases():
    from eval.run_eval import run
    report = run()
    assert report["n"] == 20
    assert report["label_accuracy"] == 1
    assert report["quote_accuracy"] == 1
    assert report["override_rate"] == 0
    assert report["failures"] == []


def test_document_agent_quotes_are_substrings():
    text = ("Bidders must hold a valid GST registration. The bidder's annual turnover must be at least Rs 8 lakh. "
            "The bidder must have at least 4 years of experience. Earnest money deposit of Rs 10,000 is required.")
    card = document_agent.extract_requirements(text)
    types = {r["type"] for r in card["requirements"]}
    assert {"registration", "turnover", "experience"} <= types
    assert card["money"]["emd_rs"] == 10000
    for r in card["requirements"]:
        assert r["source_quote"] in text


_INTERVIEW_ANSWERS = ["Meena Kale", "tailoring", "4 years", "3", "2 sewing machines", "boutiques, a school",
                       "50 thousand", "PAN, bank account", "none", "2 lakh", "30 thousand"]


def _answer_interview(client, answers):
    last = None
    for a in answers:
        last = client.post("/api/interview", json={"message": a})
        assert last.status_code == 200
    return last


def test_interview_creates_persona(client):
    client.get("/onboard")
    data = _answer_interview(client, _INTERVIEW_ANSWERS).get_json()
    assert data["done"] is False
    assert data["reply"].startswith("Please confirm:")
    assert "Meena Kale" in data["reply"]
    data = client.post("/api/interview", json={"message": "yes"}).get_json()
    assert data["done"] and data["profile"]["readiness"]["pan"] is True
    assert data["profile"]["readiness"]["udyam"] is False
    assert client.post("/api/interview/confirm").get_json()["ok"]
    assert "Meena Kale" in client.get("/profile").get_data(as_text=True)
    with client.session_transaction() as session:
        phone = session["user_phone"]
    with client.application.app_context():
        user = db.get_user_by_phone(phone)
        assert user["entrepreneur_id"] == session["entrepreneur_id"]


def test_interview_reprompts_for_name_instead_of_accepting_greeting(client):
    client.get("/onboard")
    response = client.post("/api/interview", json={"message": "hello"}).get_json()
    assert response["done"] is False
    assert response["retry_name"] is True
    assert "name" in response["reply"].lower()

    response = client.post("/api/interview", json={"message": "Meena Kale"}).get_json()
    assert response["done"] is False
    assert response["retry_name"] is False
    assert response["reply"] == "What work do you do? For example tailoring, catering, welding."
    with client.session_transaction() as session:
        state = session["interview"]
        assert state["answers"]["name"] == "Meena Kale"
        assert state["step"] == 1


def test_interview_recovers_existing_invalid_name_and_blocks_saving(client):
    client.get("/onboard")
    with client.application.app_context():
        original_count = db.query("SELECT COUNT(*) AS count FROM entrepreneurs", one=True)["count"]
    with client.session_transaction() as session:
        session["interview"] = {
            "step": 1,
            "answers": {"name": "hello"},
            "history": [],
            "profile": None,
            "done": False,
            "lang": "en",
            "awaiting_confirmation": False,
        }
    response = client.post("/api/interview", json={"message": "tailoring"}).get_json()
    assert response["reply"] == "I still need your name to create your profile. What is your name?"

    with client.session_transaction() as session:
        session["interview"] = {
            "step": 11,
            "answers": {"name": "hello"},
            "history": [],
            "profile": {"name": "hello"},
            "done": True,
            "lang": "en",
            "awaiting_confirmation": True,
        }
    response = client.post("/api/interview/confirm")
    assert response.status_code == 400
    assert response.get_json()["retry_name"] is True
    with client.application.app_context():
        assert db.query("SELECT COUNT(*) AS count FROM entrepreneurs", one=True)["count"] == original_count


def test_interview_readback_in_hindi_and_marathi(client):
    hindi = ["मीना काळे", "tailoring", "४", "३", "sewing machine", "शाळा",
             "१ लाख", "पैन, बैंक खाता", "नहीं", "२ लाख", "५० हजार"]
    client.get("/lang/hi")
    page = client.get("/onboard").get_data(as_text=True)
    assert "आपका नाम क्या है" in page
    data = _answer_interview(client, hindi).get_json()
    assert data["done"] is False
    assert data["reply"].startswith("कृपया जाँच करें:")
    assert "पैन" in data["reply"] and "उद्यम" not in data["reply"].split("पंजीकरण:")[1].split("।")[0]
    data = client.post("/api/interview", json={"message": "हाँ"}).get_json()
    assert data["done"] is True
    assert data["profile"]["capability"]["years_experience"] == 4
    assert data["profile"]["readiness"]["pan"] is True
    assert data["profile"]["readiness"]["bank_account"] is True
    assert data["profile"]["readiness"]["udyam"] is False
    assert data["profile"]["readiness"]["annual_turnover_lakh"] == 2
    assert data["profile"]["readiness"]["working_capital_lakh"] == 0.5
    assert data["profile"]["capability"]["largest_past_job_lakh"] == 1

    client.get("/lang/mr")
    page = client.get("/onboard").get_data(as_text=True)
    assert "तुमचे नाव काय आहे" in page
    data = _answer_interview(client, _INTERVIEW_ANSWERS).get_json()
    assert data["done"] is False and data["reply"].startswith("कृपया तपासा:")
    refused = client.post("/api/interview", json={"message": "नाही"}).get_json()
    assert refused["done"] is False and refused["reply"].startswith("कृपया तपासा:")
    confirmed = client.post("/api/interview", json={"message": "हो"}).get_json()
    assert confirmed["done"] is True
    assert confirmed["profile"]["readiness"]["pan"] is True


def test_full_golden_path(client):
    # client posts a need
    client.get("/client/switch/1")
    r = client.post("/client/post", data={"text": "We need 100 school uniform sets in Pune. Budget Rs 40,000 to Rs 60,000."},
                    follow_redirects=True)
    assert r.status_code == 200
    with client.application.app_context():
        jid = db.query("SELECT id FROM jobs ORDER BY id DESC LIMIT 1", one=True)["id"]
    # entrepreneur quotes
    client.get("/switch/1")
    assert client.get(f"/jobs/{jid}").status_code == 200
    r = client.post(f"/jobs/{jid}/quote", data={"description": "I will stitch with 6 women in 3 weeks"})
    assert r.status_code == 302
    qid = int(r.headers["Location"].rstrip("/").split("/")[-1])
    pdf = client.get(f"/quotations/{qid}/pdf")
    assert pdf.status_code == 200 and pdf.data.startswith(b"%PDF")
    # client accepts and rates
    assert client.post(f"/client/quotations/{qid}/accept").status_code == 302
    assert client.post(f"/jobs/{jid}/rate", data={"score": "5", "note": "Great stitching"}).status_code == 302
    html = client.get("/profile").get_data(as_text=True)
    assert "Verified" in html and "Great stitching" in html


def test_tender_upload_text(client):
    client.get("/switch/1")
    text = "DEMO TENDER NOTICE - Supply of 50 uniforms. Bidders must be registered on the Udyam portal."
    r = client.post("/tenders", data={"text": text}, follow_redirects=True)
    assert r.status_code == 200
    assert "Udyam" in r.get_data(as_text=True)
    with client.application.app_context():
        uploaded = db.query(
            "SELECT id, title FROM jobs WHERE source='tender' ORDER BY id DESC LIMIT 1",
            one=True,
        )
    tenders_html = client.get("/tenders").get_data(as_text=True)
    my_tenders = tenders_html.split('<section id="my-tenders"', 1)[1].split("</section>", 1)[0]
    assert uploaded["title"] in my_tenders
    assert "Submitted for interpretation" in my_tenders


def test_tender_page_separates_demo_from_profile_history(client):
    with client.application.app_context():
        eid = db.execute(
            "INSERT INTO entrepreneurs(name, trade, capability, readiness, created_at) VALUES (?,?,?,?,?)",
            ("New entrepreneur", "tailoring", "{}", "{}", db.now()),
        )
    with client.session_transaction() as session:
        session["entrepreneur_id"] = eid
    tenders_html = client.get("/tenders").get_data(as_text=True)
    my_tenders = tenders_html.split('<section id="my-tenders"', 1)[1].split("</section>", 1)[0]
    demo_tenders = tenders_html.split('<section id="demo-tenders"', 1)[1].split("</section>", 1)[0]
    assert "opened or submitted any tenders" in my_tenders
    assert "TENDER (demo): Supply of 1,200 school uniform sets" in demo_tenders

    with client.application.app_context():
        demo_id = db.query(
            "SELECT id FROM jobs WHERE title='TENDER (demo): Supply of 1,200 school uniform sets'",
            one=True,
        )["id"]
    client.get(f"/jobs/{demo_id}")
    after_demo_open = client.get("/tenders").get_data(as_text=True)
    my_tenders = after_demo_open.split('<section id="my-tenders"', 1)[1].split("</section>", 1)[0]
    assert "opened or submitted any tenders" in my_tenders

    with client.application.app_context():
        opened_id = db.execute(
            "INSERT INTO jobs(client_id, source, title, card, source_text, status, created_at) "
            "VALUES (?,?,?,?,?,?,?)",
            (
                4,
                "tender",
                "Tender opened by Savita",
                '{"title":"Tender opened by Savita","work_type":"other","requirements":[],"money":{}}',
                "Example tender text",
                "open",
                db.now(),
            ),
        )
    client.get(f"/jobs/{opened_id}")
    after_opening = client.get("/tenders").get_data(as_text=True)
    my_tenders = after_opening.split('<section id="my-tenders"', 1)[1].split("</section>", 1)[0]
    assert "Tender opened by Savita" in my_tenders
    assert "Opened by you" in my_tenders
