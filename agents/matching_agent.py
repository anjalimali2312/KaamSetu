"""Matching agent: decides Ready / Preparation required / Not eligible for one entrepreneur and one job.

Two parts:
  rules_check()  - deterministic checker. It is the safety net used by the verifier and the offline demo mode.
  match()        - in real mode the LLM judges the match and explains it in the user's language;
                   the verifier then cross-checks the LLM's answer against rules_check().

Labels:  "ready"        every requirement met
         "prepare"      only fixable requirements are missing (registration, certificate)
         "not_eligible" at least one blocking requirement is missing (turnover, years, past work value)
"""
import json

import llm
from agents import verifier
from agents.common import lang_name, trade_group

LABELS = ("ready", "prepare", "not_eligible")


def is_relevant(entrepreneur: dict, card: dict) -> bool:
    """Only show jobs in the entrepreneur's trade (work_type 'other' is always shown)."""
    work = card.get("work_type", "other")
    return work == "other" or work == trade_group(entrepreneur.get("trade", ""))


# ------------------------------------------------------------------ rules
def _check_requirement(req, cap, rd):
    t = req.get("type")
    name = (req.get("name") or "").lower()
    th = req.get("threshold")
    if t == "registration":
        met = bool(rd.get(name))
        return met, "" if met else f"You do not have {name.upper().replace('_', ' ')} yet."
    if t == "certificate":
        met = any(name in c.lower() for c in rd.get("certificates", []))
        return met, "" if met else f"You do not have a {name} certificate yet."
    if t == "turnover":
        have = rd.get("annual_turnover_lakh", 0)
        met = have >= (th or 0)
        return met, "" if met else f"Your yearly work is about Rs {have:g} lakh; needed Rs {th:g} lakh."
    if t == "experience":
        have = cap.get("years_experience", 0)
        met = have >= (th or 0)
        return met, "" if met else f"You have {have:g} years; needed {th:g} years."
    if t == "past_work_value":
        have = cap.get("largest_past_job_lakh", 0)
        met = have >= (th or 0)
        return met, "" if met else f"Your largest job was about Rs {have:g} lakh; needed Rs {th:g} lakh."
    return None, "Needs manual check."  # unknown type -> undecided


def rules_check(entrepreneur: dict, card: dict) -> dict:
    cap, rd = entrepreneur["capability"], entrepreneur["readiness"]
    results, missing_fixable, missing_blocking = [], [], []
    if not is_relevant(entrepreneur, card):
        job_work = (card.get("work_type") or "other").strip()
        user_trade = (entrepreneur.get("trade") or "other").strip()
        trade_req = {
            "id": "trade",
            "type": "trade",
            "name": job_work,
            "text": f"Trade: {job_work}",
            "met": False,
            "gap": f"This job is for {job_work}; your trade is {user_trade}.",
            "severity": "blocking",
            "quote": "",
        }
        results.append(trade_req)
        missing_blocking.append(trade_req)
    for req in card.get("requirements", []):
        met, gap = _check_requirement(req, cap, rd)
        results.append({"id": req.get("id"), "type": req.get("type"), "name": req.get("name", ""),
                        "text": req.get("text", ""), "met": met, "gap": gap,
                        "severity": req.get("severity", "fixable"), "quote": req.get("source_quote", "")})
        if met is False:
            (missing_blocking if req.get("severity") == "blocking" else missing_fixable).append(req)
    label = "not_eligible" if missing_blocking else "prepare" if missing_fixable else "ready"
    return {"label": label, "requirements": results, "money": money_check(entrepreneur, card)}


def money_check(entrepreneur, card):
    m = card.get("money") or {}
    emd = m.get("emd_rs", 0) or 0
    exempt = bool(m.get("emd_exempt_if_udyam")) and bool(entrepreneur["readiness"].get("udyam"))
    needed = 0 if exempt else emd
    capital = entrepreneur["readiness"].get("working_capital_lakh", 0) * 100000
    note = ""
    if emd and m.get("emd_exempt_if_udyam") and not exempt:
        note = f"Deposit Rs {emd:,} is needed. With Udyam registration it may be exempt - check the tender."
    elif needed and capital < needed:
        note = f"Deposit Rs {needed:,} is more than the Rs {capital:,.0f} you can keep ready."
    return {"deposit_rs_needed": needed, "can_afford": capital >= needed, "payment_days": m.get("payment_days"),
            "note": note}


# ------------------------------------------------------------------ match
SYSTEM = """You are the Matching agent of KaamSetu. Decide if the entrepreneur can apply for the job.
Never promise an opportunity the person is not eligible for. Use ONLY the profile and requirements given.
Labels: ready (all requirements met), prepare (only registrations or certificates missing), not_eligible (a blocking
requirement such as turnover, years of experience or past work value is not met).
Write reason and each gap in {language}, in very simple words (2-3 short sentences).
Copy each source_quote into quote unchanged. If a requirement has no source_quote, use "".
Return one JSON object with this shape, using real values:
{"label": "prepare", "reason": "short explanation",
 "requirements": [{"id": "r1", "met": false, "gap": "short gap", "quote": "exact source sentence"}]}
label must be ready, prepare, or not_eligible. met must be true, false, or null."""


def match(entrepreneur: dict, job: dict, lang: str = "en") -> dict:
    card = job["card"]
    rules = rules_check(entrepreneur, card)

    if llm.is_mock():
        result = {"label": rules["label"], "reason": _template_reason(rules), "requirements": rules["requirements"],
                  "money": rules["money"], "mode": "rules"}
    else:
        user = json.dumps({"profile": {"capability": entrepreneur["capability"], "readiness": entrepreneur["readiness"]},
                           "job": card}, ensure_ascii=False)
        out = llm.complete_json(SYSTEM.replace("{language}", lang_name(lang)), user)
        if not isinstance(out, dict):
            out = {}
        by_id = {r.get("id"): r for r in out.get("requirements") or [] if isinstance(r, dict)}
        merged = []
        for r in rules["requirements"]:
            llm_r = by_id.get(r["id"], {})
            merged.append({**r, "met": _clean_met(llm_r.get("met"), r["met"]),
                           "gap": llm_r.get("gap") or r["gap"],
                           "quote": llm_r.get("quote") or r["quote"]})
        result = {"label": _clean_label(out.get("label")), "reason": str(out.get("reason") or ""),
                  "requirements": merged, "money": rules["money"], "mode": "llm"}

    check = verifier.verify_match(
        result, job, rules, entrepreneur_id=entrepreneur.get("id"), job_id=job.get("id"))
    result["label"] = check["final_label"]
    result["verifier"] = check
    return result


def _clean_label(value) -> str:
    lab = str(value or "").strip().lower().replace("-", " ").replace("_", " ")
    lab = " ".join(lab.split())
    if lab in ("ready", "prepare") or lab.startswith("ready"):
        return lab if lab in ("ready", "prepare") else "ready"
    if "not" in lab and "eligib" in lab:
        return "not_eligible"
    if "prep" in lab:
        return "prepare"
    return "prepare"


def _clean_met(value, default):
    if isinstance(value, bool) or value is None:
        return value if value is not None else default
    if isinstance(value, str):
        low = value.strip().lower()
        if low in ("true", "yes"):
            return True
        if low in ("false", "no"):
            return False
        if low in ("null", "none", ""):
            return default
    return default


def _template_reason(rules):
    label = rules["label"]
    gaps = [r["gap"] for r in rules["requirements"] if r["met"] is False]
    if label == "ready":
        return "You meet every requirement listed for this job."
    if label == "prepare":
        return "You can qualify after a few steps. " + " ".join(gaps)
    return "A requirement that cannot be fixed quickly is not met. " + " ".join(gaps)
