"""Tests for phone + OTP login, role selection, session protection, and demo switcher."""
import os
import tempfile

import pytest

_tmp = tempfile.mkdtemp()
os.environ.setdefault("DB_PATH", os.path.join(_tmp, "auth_init.db"))
os.environ.setdefault("UPLOAD_DIR", os.path.join(_tmp, "uploads_init"))
os.environ["LLM_PROVIDER"] = "mock"

import config  # noqa: E402
import db  # noqa: E402
from app import create_app  # noqa: E402


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "auth.db"))
    monkeypatch.setattr(config, "UPLOAD_DIR", str(tmp_path / "uploads"))
    monkeypatch.setattr(config, "LLM_PROVIDER", "mock")
    monkeypatch.setattr(config, "OTP_MODE", "demo")
    app = create_app()
    app.config["TESTING"] = True
    with app.test_client() as c:
        yield c


def test_unauthenticated_redirects_to_login(client):
    # Public routes still work without login
    for path in ["/", "/health", "/lang/mr", "/lang/en"]:
        r = client.get(path)
        assert r.status_code in (200, 302)
        if r.status_code == 302:
            assert "/login" not in r.headers.get("Location", "")

    # Protected routes redirect to /login
    for path in [
        "/profile",
        "/jobs/1/quote",
        "/quotations/1",
        "/quotations/1/edit",
        "/quotations/1/pdf",
        "/client/post",
        "/client/posts",
        "/jobs/1/rate",
    ]:
        r = client.get(path)
        assert r.status_code == 302, path
        assert "/login" in r.headers["Location"], (path, r.headers["Location"])

    # Profile creation requires a verified phone account, including direct API calls.
    onboard = client.get("/onboard")
    assert onboard.status_code == 302 and "/login" in onboard.headers["Location"]
    for path, data in [
        ("/api/interview", {"message": "My name is Savita"}),
        ("/api/interview/confirm", {}),
    ]:
        response = client.post(path, json=data)
        assert response.status_code == 401
        assert response.get_json()["login_url"] == "/login"

    # Demo personas stay usable, but cannot create new profiles.
    client.get("/switch/1")
    assert client.get("/profile").status_code == 200
    assert client.get("/onboard").status_code == 302
    assert client.post("/api/interview", json={"message": "Savita"}).status_code == 401


def test_invalid_phone_rejected(client):
    for bad in ["5123456789", "98765", "abcdefghij", "98765432101"]:
        r = client.post("/login", data={"phone": bad})
        assert r.status_code == 400
        assert "10-digit" in r.get_data(as_text=True)


def test_login_success_new_worker_and_existing(client):
    page = client.get("/login").get_data(as_text=True)
    assert 'class="auth-overlay"' in page
    assert 'class="home-icon-link" href="/" aria-label="Home"' in page
    assert page.count('name="phone"') == 1
    assert 'type="tel"' in page
    assert 'autocomplete="tel"' in page

    r = client.post("/login", data={"phone": "9876543210"}, follow_redirects=True)
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    assert "Demo OTP" in html
    assert "123456" in html
    assert "How will you use KaamSetu?" in html

    # First login as worker redirects to /onboard
    v = client.post("/login/verify", data={"otp": "123456", "role": "entrepreneur"})
    assert v.status_code == 302
    assert v.headers["Location"].endswith("/onboard")
    assert client.get("/onboard").status_code == 200
    assert client.post("/api/interview", json={"message": "My name is Savita"}).status_code == 200

    with client.application.app_context():
        user = db.get_user_by_phone("9876543210")
        assert user is not None and user["role"] == "entrepreneur"

    # Header shows phone + Logout
    home = client.get("/")
    assert home.status_code == 302
    assert home.headers["Location"].endswith("/onboard")

    # Logout clears session
    out = client.get("/logout", follow_redirects=True)
    assert out.status_code == 200
    assert "Login" in out.get_data(as_text=True)
    assert client.get("/").status_code == 200
    assert "/login" in client.get("/profile").headers["Location"]

    # Returning login works without asking for role again
    client.post("/login", data={"phone": "9876543210"})
    v2 = client.post("/login/verify", data={"otp": "123456"})
    assert v2.status_code == 302
    assert v2.headers["Location"].endswith("/onboard")


def test_login_success_new_client_redirects_to_post(client):
    client.post("/login", data={"phone": "9123456789"})
    v = client.post("/login/verify", data={"otp": "123456", "role": "client"})
    assert v.status_code == 302
    assert v.headers["Location"].endswith("/client/post")

    # Protected client pages now accessible
    assert client.get("/client/post").status_code == 200
    assert client.get("/client/posts").status_code == 200
    assert client.get("/").headers["Location"].endswith("/client/posts")

    with client.application.app_context():
        user = db.get_user_by_phone("9123456789")
        assert user is not None and user["role"] == "client" and user["client_id"] is not None


def test_wrong_otp_and_rate_limit(client):
    client.post("/login", data={"phone": "9988776655"})
    for i in range(4):
        r = client.post("/login/verify", data={"otp": "000000", "role": "entrepreneur"})
        assert r.status_code == 400
        assert "Incorrect OTP" in r.get_data(as_text=True)
    # 5th wrong attempt locks the session
    r5 = client.post("/login/verify", data={"otp": "000000", "role": "entrepreneur"})
    assert r5.status_code == 429
    assert "Too many wrong OTP attempts" in r5.get_data(as_text=True)
    # Even the right OTP is blocked after 5 attempts
    r6 = client.post("/login/verify", data={"otp": "123456", "role": "entrepreneur"})
    assert r6.status_code == 429


def test_demo_switcher_works_without_login_and_sets_session(client):
    r = client.get("/switch/1", headers={"Referer": "http://localhost/"})
    assert r.status_code == 302
    assert r.headers["Location"].endswith("/jobs")
    with client.session_transaction() as sess:
        assert sess["user_id"] is not None
        assert sess["user_role"] == "entrepreneur"
        assert sess["entrepreneur_id"] == 1
        assert sess["user_phone"]

    # Protected route works immediately
    assert client.get("/profile").status_code == 200
    assert client.get("/").headers["Location"].endswith("/jobs")

    r2 = client.get("/client/switch/1", headers={"Referer": "http://localhost/"})
    assert r2.status_code == 302
    assert r2.headers["Location"].endswith("/client/posts")
    with client.session_transaction() as sess:
        assert sess["user_id"] is not None
        assert sess["user_role"] == "client"
        assert sess["client_id"] == 1
    assert client.get("/client/posts").status_code == 200


def test_role_based_nav_and_client_profile(client):
    # Client sees My posts, Post a need, My profile (/client/profile) — not Jobs/Tenders tabs
    client.get("/client/switch/1", headers={"Referer": "http://localhost/"})
    posts_html = client.get("/client/posts").get_data(as_text=True)
    nav_start = posts_html.find('<nav class="top-nav"')
    nav_html = posts_html[nav_start:posts_html.find("</nav>", nav_start)]
    assert "/client/profile" in nav_html
    assert "/client/post" in nav_html
    assert 'href="/jobs"' not in nav_html
    assert 'href="/tenders"' not in nav_html

    # Client profile edit persists
    cp = client.post(
        "/client/profile",
        data={"name": "Bright Future School", "type": "school", "location": "Nagpur"},
        follow_redirects=True,
    )
    assert cp.status_code == 200
    assert "Bright Future School" in cp.get_data(as_text=True)
    assert "Nagpur" in cp.get_data(as_text=True)

    # Worker sees Jobs, Tenders, My profile (/profile) — not My posts
    client.get("/switch/1", headers={"Referer": "http://localhost/"})
    jobs_html = client.get("/jobs").get_data(as_text=True)
    w_start = jobs_html.find('<nav class="top-nav"')
    w_nav = jobs_html[w_start:jobs_html.find("</nav>", w_start)]
    assert 'href="/jobs"' in w_nav
    assert 'href="/tenders"' in w_nav
    assert 'href="/profile"' in w_nav
    assert 'href="/client/posts"' not in w_nav
