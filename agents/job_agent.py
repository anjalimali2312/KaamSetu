"""Job agent: turns a client's free-text need into a structured job card.

Card schema (also used by seed.json):
{
  "title": str, "work_type": "tailoring|fabrication|catering|other", "quantity": str,
  "location": str, "deadline": str, "budget_rs": [low, high] | null,
  "requirements": [ {id, type, name?, threshold?, text, severity, source_quote} ],
  "money": {"emd_rs": int, "emd_exempt_if_udyam": bool, "payment_days": int}
}
Requirement types: registration (name: udyam|gst|pan|fssai|bank_account), certificate (name), turnover (threshold in lakh),
experience (threshold in years), past_work_value (threshold in lakh), other.
severity: "fixable" (can be obtained, so label becomes Preparation required) or "blocking" (cannot fix quickly).
"""
import re

import llm
from agents.common import lang_name, stabilise_job_card, trade_group

SYSTEM = """You are the Job agent of KaamSetu. A client (school, housing society, shop, office) describes work they need.
Turn it into a job card. Do not invent facts: use null or "" when not stated. If the client says a GST invoice, FSSAI
registration, certificate or minimum experience is needed, add it to requirements.
Registrations and certificates are severity "fixable". Experience, turnover and past work value are "blocking".
source_quote stays "" for a client's own message.
Write title and requirement text in {language}.
Return one JSON object with this shape:
{"title": "short title", "work_type": "tailoring", "quantity": "", "location": "", "deadline": "",
 "budget_rs": [40000, 60000],
 "requirements": [{"id": "r1", "type": "registration", "name": "gst", "threshold": null,
                   "text": "GST invoice required", "severity": "fixable", "source_quote": ""}],
 "money": {"emd_rs": 0, "emd_exempt_if_udyam": false, "payment_days": 30},
 "clarifying_questions": ["Where is the work?"]}
work_type is one of tailoring, fabrication, catering, other.
budget_rs is a pair of rupee amounts, or null when no budget was stated."""


def make_job_card(text: str, lang: str = "en") -> dict:
    if llm.is_mock():
        return make_basic_job_card(text, lang)
    card = llm.complete_json(SYSTEM.replace("{language}", lang_name(lang)), text, timeout=30)
    return stabilise_job_card(card)


def make_basic_job_card(text: str, lang: str = "en") -> dict:
    return stabilise_job_card(_mock_card(text))


def _mock_card(text: str) -> dict:
    t = text.strip()
    qty = re.search(r"(\d[\d,]*)\s*(sets?|pieces?|people|guests|meters?|metres?|m|windows?|meals?|gates?)", t, re.I)
    money = re.findall(r"(?:rs\.?|₹)\s*([\d,]+)", t, re.I)
    amounts = sorted(int(m.replace(",", "")) for m in money) if money else []
    reqs = []
    for rid, (kw, name, label) in enumerate(
        [("gst", "gst", "GST invoice required"), ("fssai", "fssai", "FSSAI registration required")], start=1
    ):
        if kw in t.lower():
            reqs.append({"id": f"r{rid}", "type": "registration", "name": name, "text": label,
                         "severity": "fixable", "source_quote": ""})
    years = re.search(r"(\d+)\s*\+?\s*years?", t, re.I)
    if years:
        reqs.append({"id": f"r{len(reqs) + 1}", "type": "experience", "threshold": int(years.group(1)),
                     "text": f"At least {years.group(1)} years of experience", "severity": "blocking",
                     "source_quote": ""})
    first_sentence = re.split(r"[.\n]", t)[0][:80] or "New job"
    return {
        "title": first_sentence,
        "work_type": trade_group(t),
        "quantity": f"{qty.group(1)} {qty.group(2)}" if qty else "",
        "location": "",
        "deadline": "",
        "budget_rs": [amounts[0], amounts[-1]] if amounts else None,
        "requirements": reqs,
        "money": {"emd_rs": 0, "emd_exempt_if_udyam": False, "payment_days": 30},
        "clarifying_questions": ["Where is the work?", "By what date do you need it?"],
    }
