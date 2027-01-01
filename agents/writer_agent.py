"""Writer agent (ApplyAssist): drafts the English quotation and introduction message.

Input  : entrepreneur profile, job card and the entrepreneur's spoken/typed description of how she will do the job
Output : {"intro_message", "items": [{description, qty, unit, unit_price, amount}], "total", "advance_pct",
          "payment_terms", "validity_days", "coach_note"}
The quotation is always written in English (for the client). `coach_note` is written in the user's language and
explains the price in simple words.

Extras:
  translate_message() - translates chat messages between client and entrepreneur.
  portfolio_story()   - turns a completed job, rating, client note, and photo info into a portfolio paragraph.
"""
import json
import re

import llm
from agents.common import lang_name

SYSTEM = """You are the Writer agent (ApplyAssist) of KaamSetu. Write a professional English quotation for a small
business owner in India. Use the job card and her description. Use realistic, fair prices inside or near the client's
budget; never invent registrations or certificates she does not have. Ask for a material advance (typically 30-50%).
coach_note: explain the price and advance in {language}, 2-3 very simple sentences.
Money fields are numbers in rupees, not strings.
Return one JSON object with this shape:
{"intro_message": "Dear Sir/Madam, ...",
 "items": [{"description": "Labour", "qty": 1, "unit": "lot", "unit_price": 10000, "amount": 10000}],
 "total": 10000, "advance_pct": 40, "payment_terms": "40% advance; balance on completion.",
 "validity_days": 15, "coach_note": "short note"}"""


def draft_quotation(entrepreneur: dict, job: dict, description: str, lang: str = "en",
                    structured_answers: dict = None) -> dict:
    card = job["card"]
    if llm.is_mock():
        return _mock_quote(entrepreneur, card, description, structured_answers=structured_answers)
    payload = {
        "entrepreneur": {
            "name": entrepreneur["name"],
            "capability": entrepreneur["capability"],
            "readiness": entrepreneur["readiness"],
        },
        "job": card,
        "her_description": description,
    }
    if structured_answers:
        payload["confirmed_answers"] = structured_answers
    user = json.dumps(payload, ensure_ascii=False)
    q = llm.complete_json(SYSTEM.replace("{language}", lang_name(lang)), user)
    return _clean_quote(q)


def _num(value, default=0.0) -> float:
    try:
        return float(str(value).replace(",", ""))
    except (TypeError, ValueError):
        return float(default)


def _clean_quote(q: dict) -> dict:
    """Coerce a model quotation so the PDF formatter always receives numbers."""
    if not isinstance(q, dict):
        q = {}
    items = []
    for it in q.get("items") or []:
        if not isinstance(it, dict):
            continue
        qty = _num(it.get("qty"), 1) or 1
        price = _num(it.get("unit_price"), 0)
        amount = _num(it.get("amount"), qty * price)
        items.append({
            "description": str(it.get("description") or ""),
            "qty": qty, "unit": str(it.get("unit") or "lot"),
            "unit_price": price, "amount": amount,
        })
    total = _num(q.get("total"), sum(i["amount"] for i in items))
    return {
        "intro_message": str(q.get("intro_message") or ""),
        "items": items,
        "total": total,
        "advance_pct": _num(q.get("advance_pct"), 40),
        "payment_terms": str(q.get("payment_terms") or ""),
        "validity_days": int(_num(q.get("validity_days"), 15)),
        "coach_note": str(q.get("coach_note") or ""),
    }


def _mock_quote(e, card, description, structured_answers: dict = None):
    ans = structured_answers or {}
    low, high = (card.get("budget_rs") or [20000, 30000])
    total = round((low + high) / 2 / 100) * 100
    if ans.get("price"):
        nums = re.findall(r"\d+(?:\.\d+)?", str(ans["price"]).replace(",", ""))
        if nums:
            parsed = int(round(float(nums[0])))
            if parsed > 0:
                total = parsed
    scope = ans.get("scope") or card.get("title", "job")
    materials_txt = ans.get("materials") or f"Materials for: {scope}"
    workers_txt = ans.get("workers") or str(e["capability"].get("team_size", 0))
    days_txt = ans.get("days") or ""
    warranty_txt = ans.get("warranty") or ""
    start_txt = ans.get("start_date") or ""
    m = re.search(r"\d[\d,]*", card.get("quantity", "") or "")
    qty = int(m.group().replace(",", "")) if m else 1
    material = round(total * 0.5 / 100) * 100
    labour = total - material
    labour_desc = f"Labour and finishing ({qty} units)" if qty > 1 else "Labour and finishing"
    if days_txt:
        labour_desc += f" — {days_txt}"
    items = [
        {"description": materials_txt, "qty": 1, "unit": "lot",
         "unit_price": material, "amount": material},
        {"description": labour_desc,
         "qty": 1, "unit": "lot", "unit_price": labour, "amount": labour},
    ]
    terms = "40% advance for materials; balance on completion."
    if warranty_txt and warranty_txt.lower() not in ("no warranty", "none", "not specified"):
        terms += f" Warranty: {warranty_txt}."
    if start_txt and start_txt.lower() != "not specified":
        terms += f" Start: {start_txt}."
    return {
        "intro_message": (f"Dear Sir/Madam, I am {e['name']}, running a {e['trade']} unit with "
                          f"{workers_txt} workers and {e['capability'].get('years_experience', 0):g} "
                          f"years of experience. Please find my quotation for '{scope}'."),
        "items": items, "total": total, "advance_pct": 40,
        "payment_terms": terms,
        "validity_days": 15,
        "coach_note": f"Total Rs {total:,}. Half is material cost; take 40% in advance so you are not paying for materials yourself.",
        "_description_used": description,
    }


TRANSLATE_SYSTEM = """You are the translation helper of KaamSetu. Translate the message into {target_language}
using simple, polite, everyday words suitable for a client and a small business owner in India.
Keep numbers, rupee amounts, dates, and names accurate. Do not add new information.
Return one JSON object: {"text": "translated message", "source_lang": "detected iso code like en/hi/mr"}."""

STORY_SYSTEM = """You are the Writer agent of KaamSetu. Turn a completed job rating, client note, and any attached
photo descriptions into one short, trustworthy portfolio paragraph (2-3 sentences) in {language}.
Use ONLY the facts provided. Never invent measurements, certifications, awards, or client names.
Return one JSON object: {"story": "short portfolio paragraph"}."""


def translate_message(text: str, target_lang: str = "en", source_lang: str = "auto") -> dict:
    """Translate a chat message between client and entrepreneur into `target_lang`."""
    clean = (text or "").strip()
    if not clean:
        return {"text": "", "source_lang": source_lang, "target_lang": target_lang, "mode": "empty"}
    if llm.is_mock():
        if source_lang == target_lang:
            return {"text": clean, "source_lang": source_lang, "target_lang": target_lang, "mode": "mock"}
        label = lang_name(target_lang)
        return {
            "text": f"[{label}] {clean}",
            "source_lang": source_lang,
            "target_lang": target_lang,
            "mode": "mock",
        }
    user = json.dumps(
        {"text": clean, "source_lang": source_lang, "target_lang": target_lang},
        ensure_ascii=False,
    )
    out = llm.complete_json(
        TRANSLATE_SYSTEM.replace("{target_language}", lang_name(target_lang)),
        user,
        max_tokens=500,
    )
    if not isinstance(out, dict):
        out = {}
    return {
        "text": str(out.get("text") or clean).strip(),
        "source_lang": str(out.get("source_lang") or source_lang),
        "target_lang": target_lang,
        "mode": "llm",
    }


def portfolio_story(job: dict, score: int, note: str = "", photos: list = None, lang: str = "en") -> str:
    """Turn a completed job rating, note, and optional photos into a portfolio paragraph."""
    card = (job or {}).get("card") or {}
    title = str(card.get("title") or "Job").strip()
    qty = str(card.get("quantity") or "").strip()
    clean_note = (note or "").strip()
    photo_list = [p for p in (photos or []) if p]

    if llm.is_mock():
        parts = [f"Completed '{title}'"]
        if qty:
            parts[0] += f" ({qty})"
        parts[0] += f" with a verified client rating of {int(score)}/5."
        if clean_note:
            parts.append(f'Client feedback: "{clean_note}".')
        if photo_list:
            count = len(photo_list)
            parts.append(f"Supported by {count} work photo{'s' if count != 1 else ''}.")
        return " ".join(parts)

    user = json.dumps(
        {
            "job": {"title": title, "work_type": card.get("work_type"), "quantity": qty,
                    "location": card.get("location")},
            "rating_score": int(score),
            "client_note": clean_note,
            "photo_count": len(photo_list),
            "photo_captions": [
                p.get("caption") or p.get("title") or "" if isinstance(p, dict) else str(p)
                for p in photo_list
            ],
        },
        ensure_ascii=False,
    )
    out = llm.complete_json(STORY_SYSTEM.replace("{language}", lang_name(lang)), user, max_tokens=400)
    if isinstance(out, dict) and str(out.get("story") or "").strip():
        return str(out["story"]).strip()
    return f"Completed '{title}' with a verified client rating of {int(score)}/5."
