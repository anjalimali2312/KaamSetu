"""Small helpers shared by the agents."""
import re

import config

TRADE_KEYWORDS = {
    "tailoring": [
        "tailor", "stitch", "garment", "uniform", "sewing", "boutique", "blouse", "scrub",
        "सिलाई", "दर्जी", "कपड़े सिलना", "कपडे शिवणे", "टेलरिंग", "शिवणकाम", "शिंपी",
    ],
    "fabrication": [
        "fabricat", "weld", "grill", "gate", "railing", "shutter", "steel", "iron",
        "फैब्रिकेशन", "फॅब्रिकेशन", "वेल्डिंग", "लोहे का काम", "लोखंडी", "गेट", "रेलिंग",
    ],
    "catering": [
        "cater", "cook", "tiffin", "food", "lunch", "meal", "kitchen", "snack",
        "कैटरिंग", "केटरिंग", "खानपान", "खाना बनाना", "भोजन", "टिफिन", "डब्बा", "नाश्ता",
        "रसोई", "जेवण", "डबा", "स्वयंपाक",
    ],
}


def lang_name(lang: str) -> str:
    return config.LANGUAGE_NAMES.get(lang, "English")


def trade_group(text: str) -> str:
    low = (text or "").casefold()
    for group, words in TRADE_KEYWORDS.items():
        if any(w in low for w in words):
            return group
    return "other"


DEVANAGARI_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")


def ascii_digits(text: str) -> str:
    """Turn Devanagari digits into ASCII so Hindi and Marathi amounts parse."""
    return str(text or "").translate(DEVANAGARI_DIGITS)


def first_number(text: str, default=None):
    """First number in a string. Understands '2.5 lakh' and '1,20,000'."""
    if text is None:
        return default
    low = ascii_digits(text).lower().replace(",", "")
    m = re.search(r"(\d+(?:\.\d+)?)\s*(lakh|lac|lakhs|crore|k|thousand)?", low)
    if not m:
        return default
    value = float(m.group(1))
    unit = m.group(2)
    if unit in ("lakh", "lac", "lakhs"):
        return value  # already in lakh
    return value


def to_lakh(text: str, default=0.0) -> float:
    """Parse a money amount into lakh. '3.5 lakh' -> 3.5, '350000' -> 3.5, '50 thousand' or '50 हजार' -> 0.5."""
    if not text:
        return default
    low = ascii_digits(text).lower().replace(",", "")
    m = re.search(
        r"(\d+(?:\.\d+)?)\s*(lakh|lac|lakhs|crore|k|thousand|लाख|हजार|हज़ार|करोड़|कोटी)?",
        low,
    )
    if not m:
        return default
    value, unit = float(m.group(1)), m.group(2)
    if unit in ("lakh", "lac", "lakhs", "लाख"):
        return value
    if unit in ("crore", "करोड़", "कोटी"):
        return value * 100
    if unit in ("k", "thousand", "हजार", "हज़ार"):
        return value / 100
    return value / 100000 if value >= 1000 else value  # bare big numbers are rupees


def stabilise_job_card(card: dict) -> dict:
    """Fill missing job-card keys and coerce the shapes the templates expect.

    Models sometimes return numbers as strings, a single budget instead of a pair,
    or requirements as null. That used to break the job page and the PDF.
    """
    if not isinstance(card, dict):
        card = {}
    card.setdefault("title", "Job")
    card.setdefault("work_type", "other")
    card.setdefault("quantity", "")
    card.setdefault("location", "")
    card.setdefault("deadline", "")
    budget = card.get("budget_rs")
    if isinstance(budget, (int, float)):
        card["budget_rs"] = [int(budget), int(budget)]
    elif isinstance(budget, str):
        nums = re.findall(r"\d+(?:\.\d+)?", budget.replace(",", ""))
        card["budget_rs"] = [int(float(n)) for n in nums[:2]] or None
        if card["budget_rs"] and len(card["budget_rs"]) == 1:
            card["budget_rs"] = [card["budget_rs"][0], card["budget_rs"][0]]
    elif isinstance(budget, list) and budget:
        try:
            pair = [int(float(str(n).replace(",", ""))) for n in budget[:2]]
        except (TypeError, ValueError):
            pair = []
        if len(pair) == 1:
            pair = [pair[0], pair[0]]
        card["budget_rs"] = pair or None
    elif not isinstance(budget, list):
        card["budget_rs"] = None
    reqs = card.get("requirements")
    if not isinstance(reqs, list):
        reqs = []
    clean = []
    for i, req in enumerate(reqs, start=1):
        if not isinstance(req, dict):
            continue
        req.setdefault("id", f"r{i}")
        req.setdefault("type", "other")
        req.setdefault("text", "")
        req.setdefault("severity", "fixable")
        req.setdefault("source_quote", "")
        if req.get("source_quote") is None:
            req["source_quote"] = ""
        clean.append(req)
    card["requirements"] = clean
    money = card.get("money") if isinstance(card.get("money"), dict) else {}
    money.setdefault("emd_rs", 0)
    money.setdefault("emd_exempt_if_udyam", False)
    money.setdefault("payment_days", 30)
    try:
        money["emd_rs"] = int(float(money.get("emd_rs") or 0))
    except (TypeError, ValueError):
        money["emd_rs"] = 0
    money["emd_exempt_if_udyam"] = bool(money.get("emd_exempt_if_udyam"))
    card["money"] = money
    if "clarifying_questions" in card and not isinstance(card["clarifying_questions"], list):
        card["clarifying_questions"] = []
    return card


def yes_no(text: str) -> bool:
    low = (text or "").strip().lower()
    return low.startswith(("y", "ha", "हो", "हां", "हाँ", "होय", "आहे")) and not low.startswith(("yet",))
