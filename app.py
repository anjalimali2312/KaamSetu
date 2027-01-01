"""KaamSetu Flask app. Run:  python app.py   (or: flask --app app run --debug)

Route map (see WORKFLOW.md for the full flow):
  /                       landing
  /login, /login/verify   phone + OTP login (demo OTP 123456) -> /logout
  /onboard                voice/chat interview  -> POST /api/interview, POST /api/interview/confirm
  /profile                capability + readiness + portfolio (+ photo evidence upload)
  /profile/edit           update readiness (e.g. Udyam / GST) and re-run matching
  /jobs, /jobs/<id>       job board with labels, job detail with reasons + ReadyPath plan
  /jobs/<id>/quote        quotation draft -> /quotations/<id> (+ /edit, /send, /pdf)
  /jobs/<id>/messages     client & entrepreneur chat (+ POST /api/translate)
  /tenders                paste/upload/select a tender -> Document agent
  /api/speech             audio -> text via Sarvam or Bhashini
  /api/tts                text -> audio via Sarvam or Bhashini (fallback after browser speechSynthesis)
  /client/post, /client/posts   client side: post a need, view quotations, accept, complete, rate
"""
import hashlib
import io
import json
import os
import uuid
from datetime import date
from functools import wraps
from urllib.parse import urlparse

from flask import (Flask, abort, flash, jsonify, redirect, render_template, request, send_file,
                   send_from_directory, session, url_for)
from werkzeug.utils import secure_filename

import config
import db
import i18n
import llm
from agents import (advisor_agent, document_agent, interviewer, job_agent, matching_agent,
                    quote_interviewer, writer_agent)
from agents.common import to_lakh
from services import auth as auth_service
from services import pdf as pdf_service
from services import speech as speech_service
from services import text_extract

ALLOWED_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".heic"}


def _parse_job_filters(args):
    filters = {
        "location": (args.get("location") or "").strip(),
        "deadline_from": (args.get("deadline_from") or "").strip(),
        "deadline_to": (args.get("deadline_to") or "").strip(),
        "budget_min": (args.get("budget_min") or "").strip(),
        "budget_max": (args.get("budget_max") or "").strip(),
        "source": (args.get("source") or "").strip(),
        "status": (args.get("status") or "").strip(),
    }
    parsed = {"deadline_from": None, "deadline_to": None, "budget_min": None, "budget_max": None}
    invalid = False

    for key in ("deadline_from", "deadline_to"):
        if filters[key]:
            try:
                parsed[key] = date.fromisoformat(filters[key]).isoformat()
            except ValueError:
                invalid = True

    for key in ("budget_min", "budget_max"):
        if filters[key]:
            try:
                parsed[key] = int(filters[key])
                if parsed[key] < 0:
                    parsed[key] = None
                    invalid = True
            except ValueError:
                invalid = True

    if filters["source"] not in ("private", "tender"):
        filters["source"] = ""
    if filters["status"] not in ("ready", "prepare", "not_eligible", "applied"):
        filters["status"] = ""

    return filters, parsed, any(filters.values()), invalid


def _matches_job_filters(job, match, applied, filters, parsed):
    card = job.get("card") or {}
    if filters["location"] and filters["location"].casefold() not in str(card.get("location") or "").casefold():
        return False
    if filters["source"] and job.get("source") != filters["source"]:
        return False

    deadline = str(card.get("deadline") or "")
    if parsed["deadline_from"] or parsed["deadline_to"]:
        if not deadline:
            return False
        if parsed["deadline_from"] and deadline < parsed["deadline_from"]:
            return False
        if parsed["deadline_to"] and deadline > parsed["deadline_to"]:
            return False

    budget = card.get("budget_rs")
    budget_low = budget_high = None
    if isinstance(budget, (list, tuple)) and len(budget) >= 2:
        try:
            budget_low, budget_high = float(budget[0]), float(budget[1])
        except (TypeError, ValueError):
            pass
    if parsed["budget_min"] is not None and (budget_high is None or budget_high < parsed["budget_min"]):
        return False
    if parsed["budget_max"] is not None and (budget_low is None or budget_low > parsed["budget_max"]):
        return False

    status = filters["status"]
    if status == "applied":
        return applied
    if status and (applied or match["label"] != status):
        return False
    return True


def _is_demo_tender(job):
    return bool((job.get("card") or {}).get("is_demo"))


def create_app():
    app = Flask(__name__)
    app.config["SECRET_KEY"] = config.SECRET_KEY
    app.config["MAX_CONTENT_LENGTH"] = 10 * 1024 * 1024
    os.makedirs(config.UPLOAD_DIR, exist_ok=True)
    db.init_app(app)

    # ------------------------------------------------------------ helpers
    def lang():
        return session.get("lang", "en")

    def current_entrepreneur():
        eid = session.get("entrepreneur_id")
        return db.get_entrepreneur(eid) if eid else None

    def current_client_id():
        return session.get("client_id", 1)

    def _is_safe_next(target: str) -> bool:
        return bool(target) and target.startswith("/") and not target.startswith("//")

    def _set_user_session(user: dict):
        session.pop("pending_phone", None)
        session.pop("otp_attempts", None)
        session.pop("otp_verified_phone", None)
        session.pop("login_next", None)
        session["user_id"] = user["id"]
        session["user_phone"] = user["phone"]
        session["user_role"] = user["role"]
        session["is_demo"] = False
        if user.get("entrepreneur_id"):
            session["entrepreneur_id"] = user["entrepreneur_id"]
        if user.get("client_id"):
            session["client_id"] = user["client_id"]

    def _set_demo_session(role: str, label: str, entrepreneur_id=None, client_id=None, uid=None):
        session["user_id"] = uid
        session["user_phone"] = label
        session["user_role"] = role
        session["is_demo"] = True
        if entrepreneur_id is not None:
            session["entrepreneur_id"] = entrepreneur_id
        if client_id is not None:
            session["client_id"] = client_id

    def is_logged_in() -> bool:
        return session.get("user_id") is not None

    def login_required(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if not is_logged_in():
                next_url = request.full_path.rstrip("?") if request.method == "GET" else ""
                if _is_safe_next(next_url):
                    return redirect(url_for("login", next=next_url))
                return redirect(url_for("login"))
            return view(*args, **kwargs)
        return wrapped

    def phone_account_required(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if isinstance(session.get("user_id"), int):
                return view(*args, **kwargs)
            if request.path.startswith("/api/"):
                return jsonify(
                    error=i18n.t("phone_account_required", lang()),
                    login_url=url_for("login"),
                ), 401
            next_url = request.full_path.rstrip("?")
            return redirect(url_for("login", next=next_url if _is_safe_next(next_url) else ""))
        return wrapped

    def require_entrepreneur():
        e = current_entrepreneur()
        if not e:
            flash("Pick a demo persona or complete the interview first.")
            return None
        return e

    def get_match(e, job):
        key = hashlib.md5(json.dumps([e.get("trade", ""), e["capability"], e["readiness"], lang(), "v3"], sort_keys=True).encode()).hexdigest()
        row = db.query("SELECT result, profile_hash FROM matches WHERE job_id=? AND entrepreneur_id=?",
                       (job["id"], e["id"]), one=True)
        if row and row["profile_hash"] == key:
            return json.loads(row["result"])
        result = matching_agent.match(e, job, lang())
        db.execute("INSERT OR REPLACE INTO matches(job_id, entrepreneur_id, profile_hash, result) VALUES (?,?,?,?)",
                   (job["id"], e["id"], key, json.dumps(result)))
        return result

    def record_tender_activity(entrepreneur_id, job_id, interpreted=False):
        timestamp = db.now()
        row = db.query(
            "SELECT first_opened_at FROM tender_activity WHERE entrepreneur_id=? AND job_id=?",
            (entrepreneur_id, job_id),
            one=True,
        )
        if row:
            db.execute(
                "UPDATE tender_activity SET last_opened_at=?, "
                "interpreted_at=COALESCE(?, interpreted_at) WHERE entrepreneur_id=? AND job_id=?",
                (timestamp, timestamp if interpreted else None, entrepreneur_id, job_id),
            )
        else:
            db.execute(
                "INSERT INTO tender_activity(entrepreneur_id, job_id, first_opened_at, last_opened_at, interpreted_at) "
                "VALUES (?,?,?,?,?)",
                (entrepreneur_id, job_id, timestamp, timestamp, timestamp if interpreted else None),
            )

    @app.context_processor
    def inject():
        l = lang()
        return {
            "t": lambda k: i18n.t(k, l), "lang": l, "languages": config.LANGUAGES,
            "speech_lang": config.SPEECH_LANG.get(l, "en-IN"),
            "server_speech": bool(speech_service.available_provider()),
            "speech_provider": speech_service.available_provider(),
            "llm_mode": config.LLM_PROVIDER,
            "is_logged_in": is_logged_in(),
            "user_phone": session.get("user_phone", ""),
            "user_role": session.get("user_role", ""),
            "is_demo_user": bool(session.get("is_demo")),
            "current_entrepreneur": current_entrepreneur(),
            "all_entrepreneurs": db.query("SELECT id, name, trade FROM entrepreneurs"),
            "all_clients": db.query("SELECT id, name FROM clients WHERE type != 'government'"),
            "current_client_id": current_client_id(),
        }

    # ------------------------------------------------------------ basic pages
    @app.route("/")
    def index():
        if is_logged_in():
            if session.get("user_role") == "client":
                return redirect(url_for("client_posts"))
            return redirect(url_for("jobs" if current_entrepreneur() else "onboard"))
        return render_template("index.html")

    @app.route("/lang/<code>")
    def set_lang(code):
        if code in config.LANGUAGES:
            session["lang"] = code
        return redirect(request.referrer or url_for("index"))

    def _switch_redirect(default_endpoint: str):
        ref = request.referrer or ""
        path = urlparse(ref).path if ref else ""
        if not ref or path in ("", "/", "/login", "/login/verify"):
            return redirect(url_for(default_endpoint))
        return redirect(ref)

    @app.route("/switch/<int:eid>")
    def switch_persona(eid):
        ent = db.get_entrepreneur(eid)
        if ent:
            _set_demo_session(
                role="entrepreneur",
                label=ent["phone"] or ent["name"],
                entrepreneur_id=eid,
                uid=f"demo-entrepreneur-{eid}",
            )
        return _switch_redirect("jobs")

    @app.route("/client/switch/<int:cid>")
    def switch_client(cid):
        cli = db.query("SELECT id, name FROM clients WHERE id=?", (cid,), one=True)
        label = cli["name"] if cli else f"Client #{cid}"
        _set_demo_session(
            role="client",
            label=label,
            client_id=cid,
            uid=f"demo-client-{cid}",
        )
        return _switch_redirect("client_posts")

    @app.route("/health")
    def health():
        return jsonify(ok=True, llm=config.LLM_PROVIDER)

    # ------------------------------------------------------------ phone + OTP login
    @app.route("/login", methods=["GET", "POST"])
    def login():
        next_arg = request.args.get("next") or request.form.get("next") or ""
        if _is_safe_next(next_arg):
            session["login_next"] = next_arg
        if request.method == "POST":
            phone = auth_service.normalise_phone(request.form.get("phone", ""))
            if not auth_service.is_valid_phone(phone):
                return render_template("login.html", phone=phone, error=i18n.t("invalid_phone", lang())), 400
            auth_service.send_otp(phone)
            session["pending_phone"] = phone
            session["otp_attempts"] = 0
            session.pop("otp_verified_phone", None)
            return redirect(url_for("login_verify"))
        return render_template("login.html", phone=session.get("pending_phone", ""), error="")

    @app.route("/login/verify", methods=["GET", "POST"])
    def login_verify():
        verified_phone = session.get("otp_verified_phone")
        phone = verified_phone or session.get("pending_phone")
        if not phone:
            return redirect(url_for("login"))

        existing_user = db.get_user_by_phone(phone)
        is_new = existing_user is None
        attempts = int(session.get("otp_attempts", 0))
        demo_otp = auth_service.demo_otp_hint()

        def _render(error="", status=200, need_role=False):
            remaining = max(0, auth_service.MAX_OTP_ATTEMPTS - int(session.get("otp_attempts", 0)))
            return (
                render_template(
                    "login_verify.html",
                    phone=phone,
                    is_new=is_new,
                    need_role=need_role,
                    demo_otp=demo_otp,
                    remaining=remaining,
                    locked=int(session.get("otp_attempts", 0)) >= auth_service.MAX_OTP_ATTEMPTS,
                    error=error,
                ),
                status,
            )

        if request.method == "GET":
            return _render(need_role=bool(verified_phone and is_new))

        # POST: verify OTP (unless OTP already verified and user is only selecting role)
        if not verified_phone:
            if attempts >= auth_service.MAX_OTP_ATTEMPTS:
                return _render(error=i18n.t("otp_locked", lang()), status=429)
            submitted_otp = (request.form.get("otp") or "").strip()
            if not auth_service.verify_otp(phone, submitted_otp):
                attempts += 1
                session["otp_attempts"] = attempts
                if attempts >= auth_service.MAX_OTP_ATTEMPTS:
                    return _render(error=i18n.t("otp_locked", lang()), status=429)
                return _render(error=i18n.t("wrong_otp", lang()), status=400)
            session["otp_verified_phone"] = phone

        # Existing user -> log in immediately
        if existing_user:
            next_url = session.get("login_next", "")
            _set_user_session(existing_user)
            if _is_safe_next(next_url):
                return redirect(next_url)
            if existing_user["role"] == "client":
                return redirect(url_for("client_posts"))
            if existing_user.get("entrepreneur_id"):
                return redirect(url_for("jobs"))
            return redirect(url_for("onboard"))

        # First login -> require role ('entrepreneur' or 'client')
        role = (request.form.get("role") or "").strip().lower()
        if role not in ("entrepreneur", "client"):
            return _render(error=i18n.t("choose_role_error", lang()), status=400, need_role=True)

        client_id = None
        if role == "client":
            client_id = db.execute(
                "INSERT INTO clients(name, type, location) VALUES (?,?,?)",
                (f"Client {phone[-4:]}", "client", ""),
            )
        uid = db.execute(
            "INSERT INTO users(phone, role, entrepreneur_id, client_id, created_at) VALUES (?,?,?,?,?)",
            (phone, role, None, client_id, db.now()),
        )
        user = db.get_user(uid)
        _set_user_session(user)
        if role == "client":
            return redirect(url_for("client_post"))
        return redirect(url_for("onboard"))

    @app.route("/logout")
    def logout():
        keep_lang = session.get("lang", "en")
        session.clear()
        session["lang"] = keep_lang
        flash(i18n.t("logged_out", keep_lang))
        return redirect(url_for("index"))

    # ------------------------------------------------------------ onboarding (Interviewer agent)
    @app.route("/onboard")
    @phone_account_required
    def onboard():
        session["interview"] = interviewer.new_state(lang())
        return render_template("onboard.html", history=session["interview"]["history"])

    @app.route("/api/interview", methods=["POST"])
    @phone_account_required
    def api_interview():
        text = (request.get_json(silent=True) or {}).get("message", "").strip()
        state = session.get("interview") or interviewer.new_state(lang())
        if not text:
            return jsonify(error="Empty message"), 400
        if state.get("done"):
            return jsonify(reply=state["history"][-1]["text"], done=True, profile=state["profile"])
        try:
            state = interviewer.turn(state, text, lang())
        except Exception as exc:  # LLM/network error: keep the state, tell the UI
            return jsonify(error=f"Interviewer failed: {exc}"), 502
        session["interview"] = state
        answers = state.get("answers") or {}
        profile = state.get("profile") or {}
        retry_name = not interviewer.valid_name(answers.get("name") or profile.get("name"))
        return jsonify(
            reply=state["history"][-1]["text"],
            done=state["done"],
            profile=state["profile"],
            retry_name=retry_name,
        )

    @app.route("/api/interview/confirm", methods=["POST"])
    @phone_account_required
    def api_interview_confirm():
        state = session.get("interview")
        if not state or not state.get("done") or not state.get("profile"):
            return jsonify(error="Interview not finished"), 400
        p = state["profile"]
        if not interviewer.valid_name(p.get("name")):
            state = interviewer.restart_for_name(state, lang())
            session["interview"] = state
            return jsonify(
                error=state["history"][-1]["text"],
                reply=state["history"][-1]["text"],
                retry_name=True,
            ), 400
        uid = session.get("user_id")
        phone = session.get("user_phone", "") if isinstance(uid, int) else ""
        eid = db.execute(
            "INSERT INTO entrepreneurs(name, phone, language, district, trade, capability, readiness, created_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (p["name"], phone, lang(), "", p["trade"], json.dumps(p["capability"]), json.dumps(p["readiness"]), db.now()))
        session["entrepreneur_id"] = eid
        if isinstance(uid, int):
            db.execute("UPDATE users SET entrepreneur_id=? WHERE id=?", (eid, uid))
        elif not is_logged_in():
            _set_demo_session(role="entrepreneur", label=p["name"], entrepreneur_id=eid, uid=f"demo-entrepreneur-{eid}")
        session.pop("interview", None)
        return jsonify(ok=True, redirect=url_for("profile"))

    # ------------------------------------------------------------ speech (STT / TTS)
    @app.route("/api/speech", methods=["POST"])
    def api_speech():
        audio_file = request.files.get("audio") or request.files.get("file")
        if not audio_file or not audio_file.filename:
            return jsonify(error="No audio file uploaded."), 400
        req_lang = (request.form.get("lang") or lang()).strip().lower()
        if req_lang not in config.LANGUAGES:
            req_lang = lang()
        raw = audio_file.read()
        if not raw:
            return jsonify(error="Audio clip is empty."), 400
        try:
            result = speech_service.transcribe(
                raw,
                filename=audio_file.filename,
                mime_type=audio_file.mimetype or "audio/webm",
                lang=req_lang,
            )
        except speech_service.SpeechNotConfiguredError as exc:
            return jsonify(error=str(exc), code="not_configured"), 501
        except speech_service.SpeechError as exc:
            return jsonify(error=str(exc)), 502
        return jsonify(result)

    @app.route("/api/tts", methods=["POST"])
    def api_tts():
        payload = request.get_json(silent=True) or {}
        text = (payload.get("text") or "").strip()
        req_lang = (payload.get("lang") or lang()).strip().lower()
        if req_lang not in config.LANGUAGES:
            req_lang = lang()
        if not text:
            return jsonify(error="Text is required."), 400
        try:
            result = speech_service.synthesize(text, lang=req_lang)
        except speech_service.SpeechNotConfiguredError as exc:
            return jsonify(error=str(exc), code="not_configured"), 501
        except speech_service.SpeechError as exc:
            return jsonify(error=str(exc)), 502
        return send_file(io.BytesIO(result["audio"]), mimetype=result["mime_type"],
                         download_name="reply.wav")

    # ------------------------------------------------------------ profile + portfolio
    @app.route("/uploads/<path:filename>")
    def uploaded_file(filename):
        safe = secure_filename(filename)
        if not safe or safe != filename:
            abort(404)
        return send_from_directory(config.UPLOAD_DIR, safe)

    @app.route("/profile")
    @login_required
    def profile():
        e = require_entrepreneur()
        if not e:
            return redirect(url_for("index"))
        items = db.query("SELECT * FROM portfolio WHERE entrepreneur_id=? ORDER BY id DESC", (e["id"],))
        port = [{**dict(i), "details": json.loads(i["details"] or "{}")} for i in items]
        return render_template("profile.html", e=e, portfolio=port)

    @app.route("/profile/evidence", methods=["POST"])
    @login_required
    def upload_evidence():
        e = require_entrepreneur()
        if not e:
            return redirect(url_for("index"))
        photo = request.files.get("photo") or request.files.get("file")
        note = request.form.get("note", "").strip()
        if not photo or not photo.filename:
            flash("Please choose a photo of past work, a bill, or a work order.")
            return redirect(url_for("profile"))
        orig = secure_filename(photo.filename)
        ext = os.path.splitext(orig)[1].lower()
        mime = (photo.mimetype or "").lower()
        if ext not in ALLOWED_IMAGE_EXTS and not mime.startswith("image/"):
            flash("Please upload an image file (JPG, PNG, or WebP).")
            return redirect(url_for("profile"))
        if ext not in ALLOWED_IMAGE_EXTS:
            ext = ".jpg"
        raw = photo.read()
        if not raw:
            flash("Uploaded image is empty.")
            return redirect(url_for("profile"))
        saved_name = f"evidence_{e['id']}_{uuid.uuid4().hex}{ext}"
        with open(os.path.join(config.UPLOAD_DIR, saved_name), "wb") as f:
            f.write(raw)
        img_mime = text_extract.guess_image_mime(saved_name, mime or "image/jpeg")
        try:
            extracted = document_agent.extract_from_image(raw, mime_type=img_mime, lang=lang(), note=note)
        except Exception as exc:
            flash(f"Could not read the photo automatically: {exc}")
            extracted = {
                "title": note[:80] if note else "Uploaded photo evidence",
                "kind": "work_photo",
                "work_type": "other",
                "quantity": "",
                "amount_rs": None,
                "date": "",
                "issuer": "",
                "summary": "",
                "client_note": note,
            }
        details = {**extracted, "image_file": saved_name}
        db.execute(
            "INSERT INTO portfolio(entrepreneur_id, title, details, verified, created_at) VALUES (?,?,?,?,?)",
            (e["id"], details["title"], json.dumps(details), 0, db.now()),
        )
        flash("Photo evidence saved as self-reported in your portfolio.")
        return redirect(url_for("profile"))

    @app.route("/profile/edit", methods=["GET", "POST"])
    @login_required
    def profile_edit():
        e = require_entrepreneur()
        if not e:
            return redirect(url_for("index"))
        if request.method == "POST":
            rd = dict(e["readiness"])
            for k in ("udyam", "gst", "pan", "bank_account", "fssai"):
                rd[k] = bool(request.form.get(k))
            certs_raw = request.form.get("certificates", "")
            rd["certificates"] = [c.strip() for c in certs_raw.split(",") if c.strip()]
            turnover_raw = request.form.get("annual_turnover_lakh", "").strip()
            if turnover_raw != "":
                rd["annual_turnover_lakh"] = round(to_lakh(turnover_raw, rd.get("annual_turnover_lakh", 0)), 2)
            capital_raw = request.form.get("working_capital_lakh", "").strip()
            if capital_raw != "":
                rd["working_capital_lakh"] = round(to_lakh(capital_raw, rd.get("working_capital_lakh", 0)), 2)

            cap = dict(e["capability"])
            years_raw = request.form.get("years_experience", "").strip()
            if years_raw != "":
                try:
                    cap["years_experience"] = max(0, float(years_raw))
                    if cap["years_experience"].is_integer():
                        cap["years_experience"] = int(cap["years_experience"])
                except ValueError:
                    pass
            team_raw = request.form.get("team_size", "").strip()
            if team_raw != "":
                try:
                    cap["team_size"] = max(1, int(float(team_raw)))
                except ValueError:
                    pass
            largest_raw = request.form.get("largest_past_job_lakh", "").strip()
            if largest_raw != "":
                cap["largest_past_job_lakh"] = round(to_lakh(largest_raw, cap.get("largest_past_job_lakh", 0)), 2)

            district = request.form.get("district", e.get("district") or "").strip()
            db.execute(
                "UPDATE entrepreneurs SET district=?, capability=?, readiness=? WHERE id=?",
                (district, json.dumps(cap), json.dumps(rd), e["id"]),
            )
            flash("Profile updated. Jobs are re-checked with your new readiness.")
            if request.form.get("next") == "profile":
                return redirect(url_for("profile"))
            return redirect(url_for("jobs"))
        return render_template("profile_edit.html", e=e)

    def _job_detail_context(e, job):
        match = get_match(e, job)
        plan = advisor_agent.plan(e, match, lang()) if match["label"] != "ready" or match["money"].get("note") else None
        client = db.query("SELECT * FROM clients WHERE id=?", (job["client_id"],), one=True)
        quotes = [db.quotation_dict(q) for q in
                  db.query("SELECT * FROM quotations WHERE job_id=? AND entrepreneur_id=?", (job["id"], e["id"]))]
        applied = any(q["status"] in ("sent", "accepted") for q in quotes)
        msgs = [dict(m) for m in db.query("SELECT * FROM messages WHERE job_id=? ORDER BY id ASC", (job["id"],))]
        return {
            "job": job, "match": match, "plan": plan, "client": client,
            "quotes": quotes, "applied": applied, "messages": msgs,
        }

    # ------------------------------------------------------------ job board
    @app.route("/jobs")
    def jobs():
        e = require_entrepreneur()
        if not e:
            return redirect(url_for("index"))
        show_all = request.args.get("all") == "1"
        filters, parsed_filters, filters_active, filter_error = _parse_job_filters(request.args)
        rows = [db.job_dict(r) for r in db.query("SELECT * FROM jobs WHERE status='open' ORDER BY id")]
        applied_job_ids = {
            row["job_id"] for row in db.query(
                "SELECT DISTINCT job_id FROM quotations WHERE entrepreneur_id=? AND status IN ('sent', 'accepted')",
                (e["id"],),
            )
        }
        entries = []
        for job in rows:
            if not show_all and not matching_agent.is_relevant(e, job["card"]):
                continue
            match = get_match(e, job)
            applied = job["id"] in applied_job_ids
            if not _matches_job_filters(job, match, applied, filters, parsed_filters):
                continue
            entries.append({
                "job": job,
                "match": match,
                "applied": applied,
            })
        order = {"ready": 0, "prepare": 1, "not_eligible": 2}
        entries.sort(key=lambda x: order.get(x["match"]["label"], 3))
        selected_id = request.args.get("selected", type=int)
        selected_job = None
        if selected_id:
            selected_job = next((x["job"] for x in entries if x["job"]["id"] == selected_id), None)
        selected_ctx = _job_detail_context(e, selected_job) if selected_job else None
        return render_template(
            "jobs.html", entries=entries, show_all=show_all, selected_ctx=selected_ctx,
            filters=filters, filters_active=filters_active, filter_error=filter_error,
        )

    @app.route("/jobs/<int:jid>")
    def job_detail(jid):
        e = require_entrepreneur()
        job = db.get_job(jid)
        if not e or not job:
            abort(404)
        if job["source"] == "tender" and not _is_demo_tender(job):
            record_tender_activity(e["id"], jid)
        ctx = _job_detail_context(e, job)
        if request.args.get("partial") == "1":
            return render_template("_job_detail_content.html", **ctx)
        return render_template("job_detail.html", **ctx)

    # ------------------------------------------------------------ chat + translation (Writer agent)
    @app.route("/jobs/<int:jid>/messages", methods=["POST"])
    def post_message(jid):
        job = db.get_job(jid)
        if not job:
            abort(404)
        text = (request.form.get("text") or "").strip()
        role = (request.form.get("sender_role") or "entrepreneur").strip().lower()
        if role not in ("entrepreneur", "client"):
            role = "entrepreneur"
        if not text:
            flash(i18n.t("empty_message", lang()))
            return redirect(request.referrer or url_for("job_detail", jid=jid))
        if role == "client":
            c = db.query("SELECT name FROM clients WHERE id=?", (current_client_id(),), one=True)
            sender_name = c["name"] if c else "Client"
        else:
            e = current_entrepreneur()
            sender_name = e["name"] if e else "Entrepreneur"
        db.execute(
            "INSERT INTO messages(job_id, sender_role, sender_name, original_text, original_lang, created_at)"
            " VALUES (?,?,?,?,?,?)",
            (jid, role, sender_name, text, lang(), db.now()),
        )
        return redirect(request.referrer or url_for("job_detail", jid=jid))

    @app.route("/api/translate", methods=["POST"])
    def api_translate():
        payload = request.get_json(silent=True) or {}
        text = (payload.get("text") or "").strip()
        target = (payload.get("target_lang") or lang()).strip().lower()
        source = (payload.get("source_lang") or "auto").strip().lower()
        if target not in config.LANGUAGES:
            target = lang()
        if not text:
            return jsonify(error="Text is required."), 400
        try:
            out = writer_agent.translate_message(text, target_lang=target, source_lang=source)
        except Exception as exc:
            return jsonify(error=f"Translation failed: {exc}"), 502
        return jsonify(out)

    # ------------------------------------------------------------ quotation (Writer agent)
    @app.route("/jobs/<int:jid>/quote", methods=["GET", "POST"])
    @login_required
    def quote_form(jid):
        e = require_entrepreneur()
        job = db.get_job(jid)
        if not e or not job:
            abort(404)
        if request.method == "POST":
            description = request.form.get("description", "").strip()
            try:
                body = writer_agent.draft_quotation(e, job, description, lang())
            except Exception as exc:
                flash(f"Could not draft the quotation: {exc}")
                return redirect(url_for("quote_form", jid=jid, manual=1))
            qid = db.execute("INSERT INTO quotations(job_id, entrepreneur_id, body, status, created_at) VALUES (?,?,?,?,?)",
                             (jid, e["id"], json.dumps(body), "draft", db.now()))
            return redirect(url_for("quotation_view", qid=qid))
        manual = request.args.get("manual") == "1"
        return render_template("quote_form.html", job=job, manual=manual)

    @app.route("/api/quote-interview/next", methods=["POST"])
    @login_required
    def api_quote_interview_next():
        e = current_entrepreneur()
        payload = request.get_json(silent=True) or {}
        job_id = payload.get("job_id")
        job = db.get_job(int(job_id)) if job_id else None
        if not e or not job:
            return jsonify(error="Job or entrepreneur profile not found."), 404

        sess_key = f"qi_fields_{job['id']}_{e['id']}_{lang()}"
        fields = session.get(sess_key)
        if not fields:
            try:
                fields = quote_interviewer.build_fields(e, job, lang())
            except Exception as exc:
                return jsonify(error=f"Could not prepare questions: {exc}"), 502
            session[sess_key] = fields

        answers = dict(payload.get("answers") or {})
        field_key = (payload.get("field_key") or "").strip()
        if field_key:
            target = next((f for f in fields if f["key"] == field_key), None)
            if target is not None:
                resolved = quote_interviewer.resolve_answer(
                    target,
                    raw_answer=str(payload.get("answer") or ""),
                    skip=bool(payload.get("skip")),
                )
                answers[field_key] = resolved

        edit_key = (payload.get("edit_key") or "").strip()
        step = quote_interviewer.next_step(e, job, answers, lang(), fields=fields, edit_key=edit_key)
        return jsonify(step)

    @app.route("/api/quote-interview/confirm", methods=["POST"])
    @login_required
    def api_quote_interview_confirm():
        e = current_entrepreneur()
        payload = request.get_json(silent=True) or {}
        job_id = payload.get("job_id")
        job = db.get_job(int(job_id)) if job_id else None
        if not e or not job:
            return jsonify(error="Job or entrepreneur profile not found."), 404

        sess_key = f"qi_fields_{job['id']}_{e['id']}_{lang()}"
        fields = session.get(sess_key)
        if not fields:
            try:
                fields = quote_interviewer.build_fields(e, job, lang())
            except Exception as exc:
                return jsonify(error=f"Could not prepare summary: {exc}"), 502
            session[sess_key] = fields

        answers = dict(payload.get("answers") or {})
        summary = quote_interviewer.format_summary(e, job, fields, answers, lang())
        if not summary["ok"]:
            missing_names = ", ".join(m["label"] for m in summary["missing"])
            return jsonify(
                ok=False,
                missing=summary["missing"],
                summary=summary["rows"],
                summary_text=summary["summary_text"],
                error=f"{i18n.t('qi_missing_required', lang())} {missing_names}",
            ), 400

        if not payload.get("generate"):
            return jsonify(
                ok=True,
                summary=summary["rows"],
                summary_text=summary["summary_text"],
                missing=[],
            )

        desc = quote_interviewer.answers_to_description(fields, answers)
        try:
            body = writer_agent.draft_quotation(e, job, desc, lang(), structured_answers=answers)
        except Exception as exc:
            return jsonify(ok=False, error=f"Could not draft the quotation: {exc}"), 502
        qid = db.execute(
            "INSERT INTO quotations(job_id, entrepreneur_id, body, status, created_at) VALUES (?,?,?,?,?)",
            (job["id"], e["id"], json.dumps(body), "draft", db.now()),
        )
        session.pop(sess_key, None)
        return jsonify(ok=True, quotation_id=qid, redirect=url_for("quotation_view", qid=qid))

    @app.route("/quotations/<int:qid>")
    @login_required
    def quotation_view(qid):
        q = db.quotation_dict(db.query("SELECT * FROM quotations WHERE id=?", (qid,), one=True))
        if not q:
            abort(404)
        return render_template("quotation.html", q=q, job=db.get_job(q["job_id"]),
                               e=db.get_entrepreneur(q["entrepreneur_id"]))

    @app.route("/quotations/<int:qid>/edit", methods=["GET", "POST"])
    @login_required
    def quotation_edit(qid):
        q = db.quotation_dict(db.query("SELECT * FROM quotations WHERE id=?", (qid,), one=True))
        if not q:
            abort(404)
        job = db.get_job(q["job_id"])
        e = db.get_entrepreneur(q["entrepreneur_id"])
        if request.method == "POST":
            body = dict(q["body"])
            body["intro_message"] = request.form.get("intro_message", body.get("intro_message", "")).strip()
            body["payment_terms"] = request.form.get("payment_terms", body.get("payment_terms", "")).strip()
            try:
                body["advance_pct"] = max(0.0, min(100.0, float(request.form.get("advance_pct", body.get("advance_pct", 40)))))
            except ValueError:
                pass
            try:
                body["validity_days"] = max(1, int(float(request.form.get("validity_days", body.get("validity_days", 15)))))
            except ValueError:
                pass

            descs = request.form.getlist("item_description")
            qtys = request.form.getlist("item_qty")
            units = request.form.getlist("item_unit")
            prices = request.form.getlist("item_unit_price")
            items = []
            for idx, desc in enumerate(descs):
                desc = desc.strip()
                if not desc:
                    continue
                try:
                    qty = float(qtys[idx]) if idx < len(qtys) and qtys[idx].strip() else 1.0
                except ValueError:
                    qty = 1.0
                unit = (units[idx].strip() if idx < len(units) else "lot") or "lot"
                try:
                    price = float((prices[idx] if idx < len(prices) else "0").replace(",", "").strip() or 0)
                except ValueError:
                    price = 0.0
                amount = round(qty * price, 2)
                items.append({
                    "description": desc,
                    "qty": int(qty) if qty.is_integer() else qty,
                    "unit": unit,
                    "unit_price": price,
                    "amount": amount,
                })
            body["items"] = items
            body["total"] = round(sum(it["amount"] for it in items), 2)
            new_status = "sent" if request.form.get("action") == "send" else q["status"]
            db.execute("UPDATE quotations SET body=?, status=? WHERE id=?",
                       (json.dumps(body), new_status, qid))
            flash(i18n.t("quotation_sent" if new_status == "sent" and q["status"] != "sent" else "quotation_saved", lang()))
            return redirect(url_for("quotation_view", qid=qid))
        return render_template("quotation_edit.html", q=q, job=job, e=e)

    @app.route("/quotations/<int:qid>/send", methods=["POST"])
    @login_required
    def quotation_send(qid):
        q = db.query("SELECT * FROM quotations WHERE id=?", (qid,), one=True)
        if not q:
            abort(404)
        db.execute("UPDATE quotations SET status='sent' WHERE id=?", (qid,))
        flash(i18n.t("quotation_sent", lang()))
        return redirect(url_for("quotation_view", qid=qid))

    @app.route("/quotations/<int:qid>/pdf")
    @login_required
    def quotation_pdf(qid):
        q = db.quotation_dict(db.query("SELECT * FROM quotations WHERE id=?", (qid,), one=True))
        if not q:
            abort(404)
        data = pdf_service.build_quotation_pdf(q, db.get_entrepreneur(q["entrepreneur_id"]), db.get_job(q["job_id"]))
        return send_file(io.BytesIO(data), mimetype="application/pdf", download_name=f"quotation-{qid}.pdf")

    # ------------------------------------------------------------ tenders (Document agent)
    @app.route("/tenders", methods=["GET", "POST"])
    def tenders():
        e = require_entrepreneur()
        if not e:
            return redirect(url_for("index"))
        if request.method == "POST":
            text = request.form.get("text", "").strip()
            upload = request.files.get("file")
            doc = None
            if upload and upload.filename:
                doc = text_extract.extract_document(upload.filename, upload.read())
                text = doc["text"]
            if not text and not (doc and doc.get("page_images")):
                flash("Paste tender text or upload a PDF.")
                return redirect(url_for("tenders"))
            try:
                if doc and doc.get("page_images"):
                    card, text = document_agent.extract_from_pdf_images(
                        doc["page_images"], lang=lang(), existing_text=text
                    )
                else:
                    card = document_agent.extract_requirements(text, lang())
            except Exception as exc:
                flash(f"Could not read the tender: {exc}")
                return redirect(url_for("tenders"))
            jid = db.execute(
                "INSERT INTO jobs(client_id, source, title, card, source_text, status, created_at) VALUES (?,?,?,?,?,?,?)",
                (4, "tender", card.get("title", "Tender"), json.dumps(card), text, "open", db.now()))
            record_tender_activity(e["id"], jid, interpreted=True)
            return redirect(url_for("job_detail", jid=jid))
        activity_rows = [
            db.job_dict(row)
            for row in db.query(
                "SELECT j.*, a.first_opened_at, a.last_opened_at, a.interpreted_at "
                "FROM tender_activity a JOIN jobs j ON j.id=a.job_id "
                "WHERE a.entrepreneur_id=? AND j.source='tender' "
                "ORDER BY a.last_opened_at DESC, j.id DESC",
                (e["id"],),
            )
        ]
        my_tenders = [row for row in activity_rows if not _is_demo_tender(row)]
        demo_tenders = [
            db.job_dict(row)
            for row in db.query("SELECT * FROM jobs WHERE source='tender' ORDER BY id DESC")
            if _is_demo_tender(db.job_dict(row))
        ]
        return render_template(
            "tenders.html",
            my_tenders=my_tenders,
            demo_tenders=demo_tenders,
        )

    # ------------------------------------------------------------ client side (Job agent)
    @app.route("/client/profile", methods=["GET", "POST"])
    @login_required
    def client_profile():
        cid = current_client_id()
        row = db.query("SELECT * FROM clients WHERE id=?", (cid,), one=True)
        if not row:
            abort(404)
        client_obj = dict(row)
        if request.method == "POST":
            name = (request.form.get("name") or client_obj["name"] or "").strip()
            ctype = (request.form.get("type") or client_obj["type"] or "client").strip()
            location = (request.form.get("location") or "").strip()
            if not name:
                flash(i18n.t("empty_message", lang()))
                return redirect(url_for("client_profile"))
            db.execute(
                "UPDATE clients SET name=?, type=?, location=? WHERE id=?",
                (name, ctype, location, cid),
            )
            if session.get("is_demo") and session.get("user_role") == "client":
                session["user_phone"] = name
            flash(i18n.t("client_profile_saved", lang()))
            return redirect(url_for("client_profile"))
        posts_count = db.query(
            "SELECT COUNT(*) AS n FROM jobs WHERE client_id=? AND source='private'", (cid,), one=True
        )["n"]
        quotes_count = db.query(
            "SELECT COUNT(*) AS n FROM quotations q JOIN jobs j ON q.job_id=j.id"
            " WHERE j.client_id=? AND j.source='private'",
            (cid,),
            one=True,
        )["n"]
        completed_count = db.query(
            "SELECT COUNT(*) AS n FROM jobs WHERE client_id=? AND source='private' AND status='done'",
            (cid,),
            one=True,
        )["n"]
        return render_template(
            "client_profile.html",
            client_obj=client_obj,
            posts_count=posts_count,
            quotes_count=quotes_count,
            completed_count=completed_count,
        )

    @app.route("/client/post", methods=["GET", "POST"])
    @login_required
    def client_post():
        if request.method == "POST":
            text = request.form.get("text", "").strip()
            if not text:
                flash("Please describe the work you need.")
                return redirect(url_for("client_post"))
            try:
                card = job_agent.make_job_card(text, lang())
                basic_draft = False
            except llm.LLMError as exc:
                app.logger.warning("Job-card AI generation failed; posting a basic draft (%s)", type(exc).__name__)
                card = job_agent.make_basic_job_card(text, lang())
                basic_draft = True
            card["client_description"] = text
            card["basic_draft"] = basic_draft
            jid = db.execute(
                "INSERT INTO jobs(client_id, source, title, card, source_text, status, created_at) VALUES (?,?,?,?,?,?,?)",
                (current_client_id(), "private", card.get("title", "Job"), json.dumps(card), "", "open", db.now()))
            if basic_draft:
                flash(i18n.t("job_posted_basic_draft", lang()))
            else:
                flash("Job posted.")
            return redirect(url_for("client_posts", highlight=jid))
        return render_template("client_post.html")

    @app.route("/client/posts")
    @login_required
    def client_posts():
        rows = [db.job_dict(r) for r in db.query(
            "SELECT * FROM jobs WHERE client_id=? AND source='private' ORDER BY id DESC", (current_client_id(),))]
        data = []
        for job in rows:
            quotes = [db.quotation_dict(q) for q in db.query("SELECT * FROM quotations WHERE job_id=?", (job["id"],))]
            for q in quotes:
                q["entrepreneur"] = db.get_entrepreneur(q["entrepreneur_id"])
            rating = db.query("SELECT * FROM ratings WHERE job_id=?", (job["id"],), one=True)
            msgs = [dict(m) for m in db.query("SELECT * FROM messages WHERE job_id=? ORDER BY id ASC", (job["id"],))]
            data.append({"job": job, "quotes": quotes, "rating": rating, "messages": msgs})
        return render_template("client_posts.html", data=data, highlight=request.args.get("highlight", type=int))

    @app.route("/client/quotations/<int:qid>/accept", methods=["POST"])
    @login_required
    def accept_quotation(qid):
        q = db.query("SELECT * FROM quotations WHERE id=?", (qid,), one=True)
        if not q:
            abort(404)
        db.execute("UPDATE quotations SET status='accepted' WHERE id=?", (qid,))
        db.execute("UPDATE jobs SET status='accepted' WHERE id=?", (q["job_id"],))
        flash("Quotation accepted.")
        return redirect(url_for("client_posts"))

    @app.route("/jobs/<int:jid>/rate", methods=["GET", "POST"])
    @login_required
    def rate(jid):
        job = db.get_job(jid)
        q = db.query("SELECT * FROM quotations WHERE job_id=? AND status='accepted'", (jid,), one=True)
        if not job or not q:
            abort(404)
        if request.method == "POST":
            score = max(1, min(5, int(request.form.get("score", 5))))
            note = request.form.get("note", "").strip()
            saved_photos = []
            for photo in request.files.getlist("photos"):
                if not photo or not photo.filename:
                    continue
                orig = secure_filename(photo.filename)
                ext = os.path.splitext(orig)[1].lower()
                if ext not in ALLOWED_IMAGE_EXTS:
                    continue
                raw = photo.read()
                if not raw:
                    continue
                fname = f"rated_{jid}_{uuid.uuid4().hex}{ext}"
                with open(os.path.join(config.UPLOAD_DIR, fname), "wb") as f:
                    f.write(raw)
                saved_photos.append({"image_file": fname, "caption": orig})

            db.execute("INSERT INTO ratings(job_id, entrepreneur_id, score, note, created_at) VALUES (?,?,?,?,?)",
                       (jid, q["entrepreneur_id"], score, note, db.now()))
            db.execute("UPDATE jobs SET status='done' WHERE id=?", (jid,))
            try:
                story = writer_agent.portfolio_story(
                    job, score=score, note=note, photos=saved_photos, lang=lang()
                )
            except Exception:
                story = f"Completed '{job['card'].get('title', 'Job')}' with a verified rating of {score}/5."
            details = {
                "work_type": job["card"].get("work_type"),
                "quantity": job["card"].get("quantity"),
                "client_note": note,
                "score": score,
                "summary": story,
                "story": story,
                "photos": [p["image_file"] for p in saved_photos],
            }
            if saved_photos:
                details["image_file"] = saved_photos[0]["image_file"]
            db.execute("INSERT INTO portfolio(entrepreneur_id, title, details, verified, created_at) VALUES (?,?,?,?,?)",
                       (q["entrepreneur_id"], job["card"].get("title", "Job"), json.dumps(details), 1, db.now()))
            db.execute("DELETE FROM matches WHERE entrepreneur_id=?", (q["entrepreneur_id"],))
            flash(i18n.t("rated_saved", lang()))
            return redirect(url_for("client_posts"))
        return render_template("rate.html", job=job)

    return app


app = create_app()

if __name__ == "__main__":
    app.run(debug=True, port=int(os.getenv("PORT", 5000)))
