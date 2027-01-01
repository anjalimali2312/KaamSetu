"""SQLite helpers. JSON-heavy fields are stored as TEXT and decoded by the *_dict helpers."""
import json
import os
import sqlite3
from datetime import datetime, timezone

from flask import g

import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS entrepreneurs(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT, phone TEXT, language TEXT DEFAULT 'en', district TEXT, trade TEXT,
  capability TEXT, readiness TEXT, created_at TEXT
);
CREATE TABLE IF NOT EXISTS clients(
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, type TEXT, location TEXT
);
CREATE TABLE IF NOT EXISTS jobs(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  client_id INTEGER, source TEXT, title TEXT, card TEXT, source_text TEXT,
  status TEXT DEFAULT 'open', created_at TEXT
);
CREATE TABLE IF NOT EXISTS tender_activity(
  entrepreneur_id INTEGER NOT NULL,
  job_id INTEGER NOT NULL,
  first_opened_at TEXT,
  last_opened_at TEXT,
  interpreted_at TEXT,
  PRIMARY KEY(entrepreneur_id, job_id)
);
CREATE TABLE IF NOT EXISTS quotations(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id INTEGER, entrepreneur_id INTEGER, body TEXT, status TEXT DEFAULT 'sent', created_at TEXT
);
CREATE TABLE IF NOT EXISTS ratings(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id INTEGER, entrepreneur_id INTEGER, score INTEGER, note TEXT, created_at TEXT
);
CREATE TABLE IF NOT EXISTS portfolio(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  entrepreneur_id INTEGER, title TEXT, details TEXT, verified INTEGER DEFAULT 0, created_at TEXT
);
CREATE TABLE IF NOT EXISTS matches(
  job_id INTEGER, entrepreneur_id INTEGER, profile_hash TEXT, result TEXT,
  PRIMARY KEY(job_id, entrepreneur_id)
);
CREATE TABLE IF NOT EXISTS verifier_log(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id INTEGER, entrepreneur_id INTEGER, kind TEXT, issue TEXT, created_at TEXT
);
CREATE TABLE IF NOT EXISTS messages(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id INTEGER, sender_role TEXT, sender_name TEXT,
  original_text TEXT, original_lang TEXT DEFAULT 'en', created_at TEXT
);
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  phone TEXT UNIQUE,
  role TEXT NOT NULL CHECK(role IN ('entrepreneur','client')) DEFAULT 'entrepreneur',
  entrepreneur_id INTEGER NULL,
  client_id INTEGER NULL,
  created_at TEXT
);
"""

SEED_PATH = os.path.join(config.BASE_DIR, "data", "seed.json")


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _connect():
    conn = sqlite3.connect(config.DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def get_db():
    if "db" not in g:
        g.db = _connect()
    return g.db


def close_db(_exc=None):
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


def init_app(app):
    app.teardown_appcontext(close_db)
    conn = _connect()
    conn.executescript(SCHEMA)
    conn.commit()
    _seed_if_empty(conn)
    _mark_seed_demo_tenders(conn)
    conn.close()


def _seed_if_empty(conn):
    if conn.execute("SELECT COUNT(*) FROM entrepreneurs").fetchone()[0] > 0:
        return
    with open(SEED_PATH, encoding="utf-8") as f:
        seed = json.load(f)
    for e in seed["entrepreneurs"]:
        conn.execute(
            "INSERT INTO entrepreneurs(name, phone, language, district, trade, capability, readiness, created_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (e["name"], e.get("phone", ""), e.get("language", "en"), e.get("district", ""),
             e["trade"], json.dumps(e["capability"]), json.dumps(e["readiness"]), now()),
        )
    for c in seed["clients"]:
        conn.execute("INSERT INTO clients(name, type, location) VALUES (?,?,?)",
                     (c["name"], c["type"], c["location"]))
    for j in seed["jobs"]:
        card = dict(j["card"])
        if j.get("is_demo"):
            card["is_demo"] = True
        conn.execute(
            "INSERT INTO jobs(client_id, source, title, card, source_text, status, created_at) VALUES (?,?,?,?,?,?,?)",
            (j.get("client_id"), j["source"], card["title"], json.dumps(card),
             j.get("source_text", ""), "open", now()),
        )
    conn.commit()


def _mark_seed_demo_tenders(conn):
    with open(SEED_PATH, encoding="utf-8") as f:
        seed = json.load(f)
    for item in seed["jobs"]:
        if not item.get("is_demo") or item["source"] != "tender":
            continue
        title = item["card"]["title"]
        row = conn.execute(
            "SELECT id, card FROM jobs WHERE source='tender' AND title=?",
            (title,),
        ).fetchone()
        if not row:
            continue
        card = json.loads(row["card"] or "{}")
        if not card.get("is_demo"):
            card["is_demo"] = True
            conn.execute("UPDATE jobs SET card=? WHERE id=?", (json.dumps(card), row["id"]))
    conn.commit()


# ---- query helpers ------------------------------------------------------
def query(sql, args=(), one=False):
    cur = get_db().execute(sql, args)
    rows = cur.fetchall()
    cur.close()
    return (rows[0] if rows else None) if one else rows


def execute(sql, args=()):
    db = get_db()
    cur = db.execute(sql, args)
    db.commit()
    return cur.lastrowid


def log_verifier_issues(issues, job_id=None, entrepreneur_id=None):
    """Persist verifier findings. No-op outside a request or app context (unit checks, eval)."""
    if not issues:
        return 0
    from flask import has_app_context
    if not has_app_context():
        return 0
    for issue in issues:
        kind = issue.get("kind") if isinstance(issue, dict) else "other"
        text = issue.get("issue") if isinstance(issue, dict) else str(issue)
        if isinstance(issue, str):
            low = issue.lower()
            if "unsupported" in low:
                kind = "unsupported"
            elif low.startswith("label"):
                kind = "label"
            elif "quoted" in low or "clause" in low:
                kind = "quote"
        execute(
            "INSERT INTO verifier_log(job_id, entrepreneur_id, kind, issue, created_at) VALUES (?,?,?,?,?)",
            (job_id, entrepreneur_id, kind, text, now()),
        )
    return len(issues)


# ---- row -> dict helpers --------------------------------------------------
def entrepreneur_dict(row):
    if row is None:
        return None
    d = dict(row)
    d["capability"] = json.loads(d["capability"] or "{}")
    d["readiness"] = json.loads(d["readiness"] or "{}")
    return d


def job_dict(row):
    if row is None:
        return None
    d = dict(row)
    d["card"] = json.loads(d["card"] or "{}")
    return d


def get_entrepreneur(eid):
    return entrepreneur_dict(query("SELECT * FROM entrepreneurs WHERE id=?", (eid,), one=True))


def get_job(jid):
    return job_dict(query("SELECT * FROM jobs WHERE id=?", (jid,), one=True))


def get_user(uid):
    row = query("SELECT * FROM users WHERE id=?", (uid,), one=True)
    return dict(row) if row else None


def get_user_by_phone(phone):
    row = query("SELECT * FROM users WHERE phone=?", (phone,), one=True)
    return dict(row) if row else None


def quotation_dict(row):
    if row is None:
        return None
    d = dict(row)
    d["body"] = json.loads(d["body"] or "{}")
    return d
