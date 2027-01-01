"""Guided Quotation Interviewer agent.

Turns a job (or tender) + entrepreneur profile into at most 8 short questions,
pre-filling anything already known from the profile (asking only to confirm) and
labelling any suggested price as "Suggested, please check".

Mock mode -> scripted per-trade checklist (tailoring, fabrication, catering, other).
LLM mode  -> calls llm.complete_json() with the job text and profile.
"""
import json
import re

import i18n
import llm
from agents.common import ascii_digits, lang_name, trade_group

MAX_QUESTIONS = 8

_SKIP_PHRASES = {
    "skip", "i don't know", "i dont know", "idk", "dont know", "don't know",
    "pass", "not sure", "no idea", "na", "n/a",
    "पता नहीं", "नहीं पता", "छोड़ें", "छोड़ दें", "स्किप",
    "माहित नाही", "माहीत नाही", "वगळा", "स्किप", "सांगता येत नाही",
}

_TRADE_MATERIALS = {
    "tailoring": {
        "en": ["Cotton fabric & thread", "Client supplies cloth", "Fabric, buttons & zips"],
        "hi": ["सूती कपड़ा और धागा", "कपड़ा ग्राहक देगा", "कपड़ा, बटन और ज़िप"],
        "mr": ["सुती कापड व दोरा", "कापड ग्राहक देईल", "कापड, बटण व झिप"],
    },
    "fabrication": {
        "en": ["MS steel & primer", "Steel, welding rods & paint", "Client supplies steel"],
        "hi": ["MS स्टील और प्राइमर", "स्टील, वेल्डिंग रॉड और पेंट", "स्टील ग्राहक देगा"],
        "mr": ["MS स्टील व प्रायमर", "स्टील, वेल्डिंग रॉड व पेंट", "स्टील ग्राहक देईल"],
    },
    "catering": {
        "en": ["Fresh ingredients & gas", "Full meal + plates", "Food only (no serving)"],
        "hi": ["ताज़ा सामग्री और गैस", "पूरा भोजन + प्लेट", "सिर्फ खाना"],
        "mr": ["ताजे साहित्य व गॅस", "पूर्ण जेवण + ताट", "फक्त जेवण"],
    },
    "other": {
        "en": ["Standard materials included", "Labour only", "Materials + transport"],
        "hi": ["सामान्य सामग्री शामिल", "सिर्फ मज़दूरी", "सामग्री + परिवहन"],
        "mr": ["सामान्य साहित्य समाविष्ट", "फक्त मजुरी", "साहित्य + वाहतूक"],
    },
}

_FIELD_QUESTIONS = {
    "scope": {
        "en": "Confirm the work you will deliver ({hint}):",
        "hi": "पक्का करें कि आप क्या काम देंगे ({hint}):",
        "mr": "तुम्ही कोणते काम द्याल ते निश्चित करा ({hint}):",
    },
    "materials": {
        "en": "Which materials are included in your quote?",
        "hi": "आपके कोटेशन में कौन सी सामग्री शामिल है?",
        "mr": "तुमच्या कोटेशनमध्ये कोणते साहित्य समाविष्ट आहे?",
    },
    "workers": {
        "en": "How many workers will do this job?",
        "hi": "यह काम कितने लोग करेंगे?",
        "mr": "हे काम किती लोक करतील?",
    },
    "days": {
        "en": "In how many days can you finish and deliver?",
        "hi": "आप कितने दिनों में काम पूरा करेंगे?",
        "mr": "तुम्ही किती दिवसांत काम पूर्ण कराल?",
    },
    "price": {
        "en": "What total price (in Rs) do you want to quote?",
        "hi": "आप कुल कितने रुपये का कोटेशन देना चाहते हैं?",
        "mr": "तुम्ही एकूण किती रुपयांचे कोटेशन देऊ इच्छिता?",
    },
    "warranty": {
        "en": "Will you offer any warranty or free repair period?",
        "hi": "क्या आप कोई गारंटी या मुफ़्त सुधार अवधि देंगे?",
        "mr": "तुम्ही कोणती वॉरंटी किंवा मोफत दुरुस्ती कालावधी द्याल का?",
    },
    "start_date": {
        "en": "When can you start this work?",
        "hi": "आप यह काम कब शुरू कर सकते हैं?",
        "mr": "तुम्ही हे काम कधी सुरू करू शकता?",
    },
    "tender_note": {
        "en": "Tender check: confirm you can meet deposit/document terms ({hint}):",
        "hi": "टेंडर जाँच: पक्का करें कि आप जमा/दस्तावेज़ शर्तें पूरी करेंगे ({hint}):",
        "mr": "निविदा तपासणी: अनामत/कागदपत्र अटी पूर्ण करू शकता का ({hint}):",
    },
}

_FIELD_LABELS = {
    "scope": "qi_field_scope",
    "materials": "qi_field_materials",
    "workers": "qi_field_workers",
    "days": "qi_field_days",
    "price": "qi_field_price",
    "warranty": "qi_field_warranty",
    "start_date": "qi_field_start",
    "tender_note": "qi_field_tender",
}

_COMMON_CHOICES = {
    "days": {
        "en": ["7 days", "15 days", "21 days", "30 days"],
        "hi": ["7 दिन", "15 दिन", "21 दिन", "30 दिन"],
        "mr": ["7 दिवस", "15 दिवस", "21 दिवस", "30 दिवस"],
    },
    "warranty": {
        "en": ["No warranty", "15 days rework", "30 days rework", "6 months"],
        "hi": ["कोई नहीं", "15 दिन सुधार", "30 दिन सुधार", "6 महीने"],
        "mr": ["काही नाही", "15 दिवस दुरुस्ती", "30 दिवस दुरुस्ती", "6 महिने"],
    },
    "start_date": {
        "en": ["Tomorrow", "In 3 days", "Next week"],
        "hi": ["कल से", "3 दिन बाद", "अगले सप्ताह"],
        "mr": ["उद्यापासून", "3 दिवसांनी", "पुढील आठवड्यात"],
    },
    "tender_note": {
        "en": ["Yes, will submit", "Will apply with Udyam exemption", "Need to check"],
        "hi": ["हाँ, जमा करेंगे", "उद्यम छूट से आवेदन", "जाँचना होगा"],
        "mr": ["हो, सादर करू", "उद्योग सवलतीने अर्ज", "तपासावे लागेल"],
    },
}


def is_skip_text(text: str) -> bool:
    t = (text or "").strip().lower().strip("।.!,? ")
    return t in _SKIP_PHRASES


def _suggested_price(card: dict):
    budget = card.get("budget_rs")
    if isinstance(budget, (list, tuple)) and len(budget) >= 1:
        try:
            low = float(budget[0])
            high = float(budget[1]) if len(budget) > 1 else low
            return int(round((low + high) / 2 / 100) * 100)
        except (TypeError, ValueError):
            return None
    return None


def _mock_fields(entrepreneur: dict, job: dict, lang: str = "en") -> list:
    lang = lang if lang in ("en", "hi", "mr") else "en"
    card = (job or {}).get("card") or {}
    cap = (entrepreneur or {}).get("capability") or {}
    trade = trade_group(card.get("work_type") or entrepreneur.get("trade") or "")
    scope_hint = card.get("quantity") or card.get("title") or "Job"
    team_size = cap.get("team_size")
    team_str = str(team_size) if team_size else ""
    sug_price = _suggested_price(card)
    price_choices = []
    suggested_note = ""
    if sug_price:
        lbl = i18n.t("qi_suggested_check", lang)
        price_choices = [f"Rs {sug_price:,}"]
        suggested_note = f"{lbl}: Rs {sug_price:,}"

    fields = [
        {
            "key": "scope",
            "label": i18n.t(_FIELD_LABELS["scope"], lang),
            "question": _FIELD_QUESTIONS["scope"][lang].format(hint=scope_hint),
            "required": True,
            "prefilled": scope_hint,
            "default": scope_hint,
            "choices": [scope_hint],
            "suggested_note": "",
        },
        {
            "key": "materials",
            "label": i18n.t(_FIELD_LABELS["materials"], lang),
            "question": _FIELD_QUESTIONS["materials"][lang],
            "required": True,
            "prefilled": "",
            "default": _TRADE_MATERIALS[trade][lang][0],
            "choices": _TRADE_MATERIALS[trade][lang],
            "suggested_note": "",
        },
        {
            "key": "workers",
            "label": i18n.t(_FIELD_LABELS["workers"], lang),
            "question": _FIELD_QUESTIONS["workers"][lang],
            "required": True,
            "prefilled": team_str,
            "default": team_str or "2",
            "choices": [team_str] if team_str else ["2", "4", "6"],
            "suggested_note": "",
        },
        {
            "key": "days",
            "label": i18n.t(_FIELD_LABELS["days"], lang),
            "question": _FIELD_QUESTIONS["days"][lang],
            "required": True,
            "prefilled": "",
            "default": _COMMON_CHOICES["days"][lang][2],
            "choices": _COMMON_CHOICES["days"][lang],
            "suggested_note": "",
        },
        {
            "key": "price",
            "label": i18n.t(_FIELD_LABELS["price"], lang),
            "question": _FIELD_QUESTIONS["price"][lang],
            "required": True,
            "prefilled": "",
            "default": str(sug_price) if sug_price else "",
            "choices": price_choices,
            "suggested_note": suggested_note,
        },
        {
            "key": "warranty",
            "label": i18n.t(_FIELD_LABELS["warranty"], lang),
            "question": _FIELD_QUESTIONS["warranty"][lang],
            "required": False,
            "prefilled": "",
            "default": _COMMON_CHOICES["warranty"][lang][0],
            "choices": _COMMON_CHOICES["warranty"][lang],
            "suggested_note": "",
        },
        {
            "key": "start_date",
            "label": i18n.t(_FIELD_LABELS["start_date"], lang),
            "question": _FIELD_QUESTIONS["start_date"][lang],
            "required": False,
            "prefilled": "",
            "default": _COMMON_CHOICES["start_date"][lang][0],
            "choices": _COMMON_CHOICES["start_date"][lang],
            "suggested_note": "",
        },
    ]

    # Tender-specific 8th question if this job is a tender or lists EMD/requirements
    money = card.get("money") or {}
    reqs = card.get("requirements") or []
    if job.get("source") == "tender" or (money.get("emd_rs") or 0) > 0:
        parts = []
        if money.get("emd_rs"):
            parts.append(f"EMD Rs {money['emd_rs']:,}")
        if reqs:
            parts.append(f"{len(reqs)} docs")
        hint = ", ".join(parts) or "tender terms"
        fields.append({
            "key": "tender_note",
            "label": i18n.t(_FIELD_LABELS["tender_note"], lang),
            "question": _FIELD_QUESTIONS["tender_note"][lang].format(hint=hint),
            "required": False,
            "prefilled": "",
            "default": _COMMON_CHOICES["tender_note"][lang][0],
            "choices": _COMMON_CHOICES["tender_note"][lang],
            "suggested_note": "",
        })
    return fields[:MAX_QUESTIONS]


SYSTEM = """You are the Quotation Interviewer agent of KaamSetu.
Given a job card (and optional tender text) plus an entrepreneur profile, build a short list of AT MOST 8
quotation questions in {language} using very simple words.
Cover: scope, materials, workers, days, price, warranty, start_date, and at most one tender-specific item if applicable.
Pre-fill any field already known from the profile (for example team_size for workers, quantity for scope).
NEVER invent a price silently: if the job card has a budget_rs, put a midpoint note in suggested_note prefixed with
"Suggested, please check" (translated simply to {language}); if there is no budget, leave default and suggested_note empty.
Return one JSON object:
{"fields": [{"key": "scope", "label": "Work scope", "question": "short question", "required": true,
             "prefilled": "", "default": "", "choices": ["option 1"], "suggested_note": ""}]}"""


def build_fields(entrepreneur: dict, job: dict, lang: str = "en") -> list:
    if llm.is_mock():
        return _mock_fields(entrepreneur, job, lang)
    user = json.dumps(
        {
            "entrepreneur": {
                "name": entrepreneur.get("name"),
                "trade": entrepreneur.get("trade"),
                "capability": entrepreneur.get("capability"),
                "readiness": entrepreneur.get("readiness"),
            },
            "job": {
                "source": job.get("source"),
                "card": job.get("card"),
                "source_text": (job.get("source_text") or "")[:4000],
            },
        },
        ensure_ascii=False,
    )
    out = llm.complete_json(SYSTEM.replace("{language}", lang_name(lang)), user, max_tokens=1600)
    raw_fields = out.get("fields") if isinstance(out, dict) else None
    if not isinstance(raw_fields, list) or not raw_fields:
        return _mock_fields(entrepreneur, job, lang)
    cleaned = []
    seen = set()
    for i, f in enumerate(raw_fields[:MAX_QUESTIONS]):
        if not isinstance(f, dict):
            continue
        key = re.sub(r"[^a-z0-9_]", "_", str(f.get("key") or f"field_{i+1}").lower()).strip("_") or f"field_{i+1}"
        if key in seen:
            continue
        seen.add(key)
        choices = f.get("choices") if isinstance(f.get("choices"), list) else []
        cleaned.append({
            "key": key,
            "label": str(f.get("label") or key.replace("_", " ").title()).strip(),
            "question": str(f.get("question") or "").strip() or key,
            "required": bool(f.get("required", key in ("scope", "materials", "workers", "days", "price"))),
            "prefilled": str(f.get("prefilled") or "").strip(),
            "default": str(f.get("default") or "").strip(),
            "choices": [str(c) for c in choices if str(c).strip()][:4],
            "suggested_note": str(f.get("suggested_note") or "").strip(),
        })
    return cleaned[:MAX_QUESTIONS] or _mock_fields(entrepreneur, job, lang)


def resolve_answer(field: dict, raw_answer: str, skip: bool = False) -> str:
    """Resolve user answer or skip/'I don't know' to a safe default where allowed."""
    if skip or is_skip_text(raw_answer):
        if field.get("default"):
            return field["default"]
        return "" if field.get("required") else "Not specified"
    return (raw_answer or "").strip()


def next_step(entrepreneur: dict, job: dict, answers: dict, lang: str = "en",
              fields: list = None, edit_key: str = "") -> dict:
    fields = fields or build_fields(entrepreneur, job, lang)
    clean_answers = {k: str(v).strip() for k, v in (answers or {}).items() if k in {f["key"] for f in fields}}
    total = len(fields)

    target = None
    target_idx = total
    if edit_key:
        for i, f in enumerate(fields):
            if f["key"] == edit_key:
                target, target_idx = f, i
                break
    else:
        for i, f in enumerate(fields):
            if f["key"] not in clean_answers:
                target, target_idx = f, i
                break

    if target is None:
        return {
            "done": True,
            "field": None,
            "index": total,
            "total": total,
            "progress_pct": 100,
            "question": "",
            "choices": [],
            "prefilled": "",
            "suggested_note": "",
            "answers": clean_answers,
            "fields": fields,
        }

    answered_count = len([f for f in fields if f["key"] in clean_answers])
    pct = min(99, max(8, int(round((answered_count / max(1, total)) * 100))))
    return {
        "done": False,
        "field": target,
        "index": target_idx + 1,
        "total": total,
        "progress_pct": pct,
        "question": target["question"],
        "choices": target["choices"],
        "prefilled": target["prefilled"],
        "suggested_note": target["suggested_note"],
        "answers": clean_answers,
        "fields": fields,
    }


def validate_answers(fields: list, answers: dict) -> list:
    """Return list of required fields that are missing or blank."""
    missing = []
    for f in fields:
        if not f.get("required"):
            continue
        val = str((answers or {}).get(f["key"]) or "").strip()
        if not val or is_skip_text(val):
            missing.append({"key": f["key"], "label": f["label"]})
    return missing


def format_summary(entrepreneur: dict, job: dict, fields: list, answers: dict, lang: str = "en") -> dict:
    rows = []
    lines = []
    for f in fields:
        val = str((answers or {}).get(f["key"]) or "").strip()
        rows.append({
            "key": f["key"],
            "label": f["label"],
            "value": val,
            "required": bool(f.get("required")),
            "question": f["question"],
        })
        lines.append(f"{f['label']}: {val or '-'}")
    missing = validate_answers(fields, answers)
    return {
        "ok": not missing,
        "rows": rows,
        "summary_text": "\n".join(lines),
        "missing": missing,
    }


def parse_price_amount(text: str):
    cleaned = ascii_digits(str(text or "")).replace(",", "")
    m = re.search(r"(\d+(?:\.\d+)?)", cleaned)
    if not m:
        return None
    val = float(m.group(1))
    return int(round(val)) if val.is_integer() else val


def answers_to_description(fields: list, answers: dict) -> str:
    """Convert structured interview answers into a concise prompt description for writer_agent."""
    lines = []
    for f in fields:
        val = str((answers or {}).get(f["key"]) or "").strip()
        if val:
            lines.append(f"{f['key']}: {val}")
    return "; ".join(lines)
