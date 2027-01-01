"""Interviewer agent: voice/chat conversation that builds the Capability and Readiness profiles.

State (kept in the Flask session) looks like:
  {"step": int, "answers": {key: text}, "history": [{"role": "assistant"|"user", "text": str}],
   "profile": {...} | None, "done": bool, "awaiting_confirmation": bool, "lang": str}

The profile is not marked done until the user has heard a read-back in their language
and confirmed it. The save button stays hidden until then.

Real mode  -> the LLM reads the whole transcript, fills the profile JSON and asks the next question.
Mock mode  -> a fixed question script with simple parsers (works offline, good for demos and tests).
"""
import re

import llm
from agents.common import ascii_digits, lang_name, to_lakh

# Same field order in every language. The read-back is a separate step after the last answer.
_FIELDS = [
    "name", "trade", "years", "team_size", "equipment", "past_clients",
    "largest_job", "registrations", "certificates", "turnover", "capital",
]

_QUESTIONS = {
    "en": [
        "Hello! I am KaamSetu. What is your name?",
        "What work do you do? For example tailoring, catering, welding.",
        "How many years have you been doing this work?",
        "How many people work with you?",
        "What machines or equipment do you have? You can list a few.",
        "Who are your past clients? For example schools, societies, shops.",
        "What is the value of the largest job you have done? For example 1 lakh.",
        "Which of these do you have: Udyam, GST, PAN, bank account, FSSAI? Say none if none.",
        "Do you have any skill certificates? Say none if none.",
        "Roughly how much work do you do in a year, in rupees? For example 3 lakh.",
        "How much money can you keep ready for materials or deposits? For example 50 thousand.",
    ],
    "hi": [
        "नमस्ते! मैं कामसेतु हूँ। आपका नाम क्या है?",
        "आप कौन सा काम करते हैं? जैसे सिलाई, खाना बनाना, वेल्डिंग।",
        "यह काम आप कितने साल से कर रहे हैं?",
        "आपके साथ कितने लोग काम करते हैं?",
        "आपके पास कौन सी मशीनें या औजार हैं? कुछ नाम बताइए।",
        "आपके पुराने ग्राहक कौन हैं? जैसे स्कूल, सोसाइटी, दुकान।",
        "अब तक का सबसे बड़ा काम कितने रुपये का था? जैसे 1 लाख।",
        "इनमें से आपके पास क्या है: उद्यम, जीएसटी, पैन, बैंक खाता, एफएसएसएआई? कुछ नहीं तो 'कुछ नहीं' कहें।",
        "क्या आपके पास कोई कौशल प्रमाणपत्र है? नहीं तो 'नहीं' कहें।",
        "साल में लगभग कितना काम होता है? जैसे 3 लाख।",
        "सामग्री या जमा राशि के लिए कितना पैसा तैयार रख सकते हैं? जैसे 50 हजार।",
    ],
    "mr": [
        "नमस्कार! मी कामसेतू आहे. तुमचे नाव काय आहे?",
        "तुम्ही कोणते काम करता? उदाहरणार्थ शिवणकाम, जेवण पुरवठा, वेल्डिंग.",
        "हे काम तुम्ही किती वर्षांपासून करता?",
        "तुमच्यासोबत किती लोक काम करतात?",
        "तुमच्याकडे कोणती यंत्रे किंवा साहित्य आहे? काही नावे सांगा.",
        "तुमचे जुने ग्राहक कोण आहेत? उदाहरणार्थ शाळा, सोसायटी, दुकान.",
        "आतापर्यंतच्या सर्वात मोठ्या कामाची किंमत किती? उदाहरणार्थ 1 लाख.",
        "यापैकी तुमच्याकडे काय आहे: उद्योग, जीएसटी, पॅन, बँक खाते, एफएसएसएआय? काही नसेल तर 'काही नाही' म्हणा.",
        "काही कौशल्य प्रमाणपत्र आहे का? नसेल तर 'नाही' म्हणा.",
        "वर्षभरात साधारण किती काम होते? उदाहरणार्थ 3 लाख.",
        "साहित्य किंवा अनामत रकमेसाठी किती पैसे तयार ठेवू शकता? उदाहरणार्थ 50 हजार.",
    ],
}

SCRIPTS = {lang: list(zip(_FIELDS, questions)) for lang, questions in _QUESTIONS.items()}

THANKS = {
    "en": "Thank you. Tap Confirm to save this profile.",
    "hi": "धन्यवाद। यह प्रोफ़ाइल सहेजने के लिए पुष्टि करें पर टैप करें।",
    "mr": "धन्यवाद. ही प्रोफाइल जतन करण्यासाठी निश्चित करा वर टॅप करा.",
}

_REG_LABELS = {
    "en": {"udyam": "Udyam", "gst": "GST", "pan": "PAN", "bank_account": "bank account", "fssai": "FSSAI"},
    "hi": {"udyam": "उद्यम", "gst": "जीएसटी", "pan": "पैन", "bank_account": "बैंक खाता", "fssai": "एफएसएसएआई"},
    "mr": {"udyam": "उद्योग", "gst": "जीएसटी", "pan": "पॅन", "bank_account": "बँक खाते", "fssai": "एफएसएसएआई"},
}
_NONE_WORD = {"en": "none", "hi": "कोई नहीं", "mr": "काही नाही"}
_NONE_ANSWERS = {
    "none", "no", "nothing", "नहीं", "नही", "नाही", "काही नाही", "कुछ नहीं", "कुछ नही", "नको",
}
_NAME_RETRY = {
    "en": "I still need your name to create your profile. What is your name?",
    "hi": "प्रोफ़ाइल बनाने के लिए आपका नाम ज़रूरी है। कृपया अपना नाम बताइए।",
    "mr": "प्रोफाइल तयार करण्यासाठी तुमचे नाव आवश्यक आहे. कृपया तुमचे नाव सांगा.",
}
_NON_NAME_ANSWERS = {
    "hello", "hello there", "hi", "hi there", "hey", "namaste", "good morning",
    "good afternoon", "good evening", "no", "none", "nothing", "skip",
    "i dont know", "i do not know", "dont know", "not sure",
    "नमस्ते", "नमस्कार", "हाय", "हेलो", "नहीं", "नही", "नाही",
    "कुछ नहीं", "कुछ नही", "मुझे नहीं पता", "काही नाही", "माहित नाही",
}

REQUIRED_SCHEMA = """{
  "name": str,
  "trade": str,
  "capability": {"trade": str, "years_experience": number, "team_size": number,
                 "equipment": [str], "past_clients": [str], "largest_past_job_lakh": number},
  "readiness": {"udyam": bool, "gst": bool, "pan": bool, "bank_account": bool, "fssai": bool,
                "certificates": [str], "annual_turnover_lakh": number, "working_capital_lakh": number}
}"""

MAX_TURNS = 16


def new_state(lang: str = "en") -> dict:
    lang = lang if lang in SCRIPTS else "en"
    first = SCRIPTS[lang][0][1]
    return {
        "step": 0, "answers": {}, "history": [{"role": "assistant", "text": first}],
        "profile": None, "done": False, "lang": lang, "awaiting_confirmation": False,
    }


def valid_name(value) -> bool:
    text = str(value or "").strip()
    normalized = re.sub(r"[^\w\s]", "", text, flags=re.UNICODE).casefold()
    return any(char.isalpha() for char in text) and normalized not in _NON_NAME_ANSWERS


def restart_for_name(state: dict, lang: str = "en") -> dict:
    lang = lang if lang in SCRIPTS else "en"
    state.update({
        "step": 0,
        "answers": {},
        "profile": None,
        "done": False,
        "awaiting_confirmation": False,
        "lang": lang,
        "history": [
            {"role": "assistant", "text": SCRIPTS[lang][0][1]},
            {"role": "assistant", "text": _NAME_RETRY[lang]},
        ],
    })
    return state


def turn(state: dict, user_text: str, lang: str = "en") -> dict:
    """Advance the interview by one user message. Returns the updated state."""
    lang = lang if lang in SCRIPTS else state.get("lang") or "en"
    if state.get("step", 0) > 0:
        answers = state.get("answers") or {}
        profile = state.get("profile") or {}
        stored_name = answers.get("name") or profile.get("name")
        if not valid_name(stored_name):
            restart_for_name(state, lang)
            return state

    state["history"].append({"role": "user", "text": user_text})
    if state.get("step", 0) == 0 and not valid_name(user_text):
        state["history"].append({"role": "assistant", "text": _NAME_RETRY[lang]})
        state["done"] = False
        return state
    if state.get("step", 0) == 0:
        state.setdefault("answers", {})["name"] = user_text.strip()
    if llm.is_mock():
        return _mock_turn(state, user_text, lang)
    return _llm_turn(state, lang)


# ---------------------------------------------------------------- real mode
def _llm_turn(state, lang):
    lang = lang if lang in SCRIPTS else state.get("lang") or "en"
    state["lang"] = lang
    transcript = "\n".join(f"{m['role'].upper()}: {m['text']}" for m in state["history"])
    system = (
        "You are the Interviewer agent of KaamSetu, a platform that helps skilled small business owners in India "
        "(tailors, caterers, fabricators, electricians) find work they are eligible for. "
        f"Talk to the user in {lang_name(lang)} using very simple words, one question at a time. "
        "Goal: fill this profile JSON from the conversation. Never invent values; leave unknown fields null.\n"
        f"{REQUIRED_SCHEMA}\n"
        "The user's name is required. A greeting such as 'hello' is not a name; ask again until the user gives a name.\n"
        "Ask about the missing fields only. Amounts are in lakh rupees (1 lakh = 100000). "
        "When every field is known, set done to false and write a short read-back of the whole profile "
        f"in {lang_name(lang)} as next_message, asking the user to confirm or correct it. "
        "Only after the user clearly confirms that read-back, set done to true and thank them in one short sentence. "
        "If the user corrects a field, update the profile, keep done false, and read the profile back again.\n"
        'Reply JSON: {"profile": <profile so far or null>, "next_message": "string", "done": false}'
    )
    out = llm.complete_json(system, f"Conversation so far:\n{transcript}")
    if not isinstance(out, dict):
        out = {}
    if out.get("profile"):
        state["profile"] = _normalise(out["profile"])
        if not valid_name(state["profile"]["name"]):
            state["profile"]["name"] = state.get("answers", {}).get("name", "")
    message = str(out.get("next_message") or "").strip()
    user_text = state["history"][-1]["text"]
    model_done = bool(out.get("done"))
    profile = state.get("profile") or _normalise({})
    if not valid_name(profile.get("name")):
        restart_for_name(state, lang)
        return state

    if state.get("awaiting_confirmation"):
        if model_done or _confirmed(user_text):
            state["done"] = True
            state["awaiting_confirmation"] = False
            if not model_done:
                message = THANKS[lang]
            else:
                message = message or THANKS[lang]
        else:
            state["done"] = False
            message = message or _summary(profile, lang)
    elif model_done or state["step"] + 1 >= MAX_TURNS:
        # Never save on the same turn the profile is finished. Show the read-back first.
        state["awaiting_confirmation"] = True
        state["done"] = False
        message = message or _summary(profile, lang)
    else:
        state["done"] = False
        if not message:
            message = _QUESTIONS[lang][min(state["step"] + 1, len(_FIELDS) - 1)]

    state["history"].append({"role": "assistant", "text": message})
    state["step"] += 1
    return state


# ---------------------------------------------------------------- mock mode
def _mock_turn(state, user_text, lang):
    lang = lang if lang in SCRIPTS else state.get("lang") or "en"
    state["lang"] = lang
    script = SCRIPTS[lang]
    if state.get("awaiting_confirmation"):
        if _confirmed(user_text):
            state["done"] = True
            state["awaiting_confirmation"] = False
            state["history"].append({"role": "assistant", "text": THANKS[lang]})
        else:
            state["done"] = False
            state["history"].append({"role": "assistant", "text": _summary(state["profile"], lang)})
        return state

    step = state["step"]
    key = script[step][0]
    state["answers"][key] = user_text
    step += 1
    state["step"] = step
    if step >= len(script):
        state["profile"] = _profile_from_answers(state["answers"])
        state["done"] = False
        state["awaiting_confirmation"] = True
        state["history"].append({"role": "assistant", "text": _summary(state["profile"], lang)})
    else:
        state["history"].append({"role": "assistant", "text": script[step][1]})
    return state


def _confirmed(text: str) -> bool:
    t = (text or "").strip().lower().strip("।.!, ")
    if not t or t.startswith(("no", "not", "nah", "नहीं", "नही", "नाही", "नको")):
        return False
    if t in {"y", "yes", "ok", "okay", "correct", "confirm", "confirmed", "right", "haan", "ha",
             "हाँ", "हां", "हा", "सही", "ठीक", "पक्का", "हो", "होय", "बरोबर", "नक्की", "योग्य"}:
        return True
    return t.startswith(("yes", "ok", "okay", "correct", "confirm", "haan", "हाँ", "हां",
                         "सही", "ठीक", "पक्का", "होय", "बरोबर", "नक्की"))


def _split_list(text):
    raw = (text or "").strip().lower()
    if not raw or raw in _NONE_ANSWERS:
        return []
    return [p.strip() for p in re.split(r",|;| and | आणि | और ", text) if p.strip()]


def _registrations(text: str) -> dict:
    regs = ascii_digits(text).lower().strip()
    blank = {k: False for k in ("udyam", "gst", "pan", "bank_account", "fssai")}
    if regs in _NONE_ANSWERS or regs == "":
        return blank
    def has(*words):
        return any(w in regs for w in words)
    return {
        "udyam": has("udyam", "उद्यम", "उद्योग"),
        "gst": has("gst", "जीएसटी"),
        "pan": has("pan", "पैन", "पॅन"),
        "bank_account": has("bank", "बैंक", "बँक"),
        "fssai": has("fssai", "एफएसएसएआई", "एफएसएसएआय"),
    }


def _profile_from_answers(a):
    flags = _registrations(a.get("registrations") or "")
    years = re.search(r"\d+(?:\.\d+)?", ascii_digits(a.get("years", "")))
    team = re.search(r"\d+", ascii_digits(a.get("team_size", "")))
    cap = {
        "trade": (a.get("trade") or "").strip(),
        "years_experience": float(years.group()) if years else 0,
        "team_size": int(team.group()) if team else 0,
        "equipment": _split_list(a.get("equipment")),
        "past_clients": _split_list(a.get("past_clients")),
        "largest_past_job_lakh": to_lakh(a.get("largest_job")),
    }
    ready = {
        **flags,
        "certificates": _split_list(a.get("certificates")),
        "annual_turnover_lakh": to_lakh(a.get("turnover")),
        "working_capital_lakh": to_lakh(a.get("capital")),
    }
    return {"name": (a.get("name") or "").strip(), "trade": cap["trade"], "capability": cap, "readiness": ready}


def _num(value, default=0):
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        return value
    try:
        return float(ascii_digits(value).replace(",", ""))
    except ValueError:
        return default


def _as_list(value):
    if value is None:
        return []
    if isinstance(value, list):
        return [str(v) for v in value if str(v).strip()]
    if isinstance(value, str):
        return _split_list(value)
    return []


def _normalise(p):
    """Make sure an LLM-produced profile has every key the rest of the app expects."""
    if not isinstance(p, dict):
        p = {}
    cap = p.get("capability") if isinstance(p.get("capability"), dict) else {}
    rd = p.get("readiness") if isinstance(p.get("readiness"), dict) else {}
    cap["trade"] = cap.get("trade") or p.get("trade") or ""
    cap["years_experience"] = _num(cap.get("years_experience"), 0)
    cap["team_size"] = int(_num(cap.get("team_size"), 0))
    cap["equipment"] = _as_list(cap.get("equipment"))
    cap["past_clients"] = _as_list(cap.get("past_clients"))
    cap["largest_past_job_lakh"] = _num(cap.get("largest_past_job_lakh"), 0)
    for k in ("udyam", "gst", "pan", "bank_account", "fssai"):
        rd[k] = bool(rd.get(k))
    rd["certificates"] = _as_list(rd.get("certificates"))
    rd["annual_turnover_lakh"] = _num(rd.get("annual_turnover_lakh"), 0)
    rd["working_capital_lakh"] = _num(rd.get("working_capital_lakh"), 0)
    return {"name": p.get("name") or "", "trade": cap["trade"], "capability": cap, "readiness": rd}


def _summary(profile, lang="en"):
    lang = lang if lang in _REG_LABELS else "en"
    c, r = profile["capability"], profile["readiness"]
    labels = _REG_LABELS[lang]
    have = [labels[k] for k in ("udyam", "gst", "pan", "bank_account", "fssai") if r.get(k)]
    have_txt = ", ".join(have) if have else _NONE_WORD[lang]
    years = _num(c.get("years_experience"))
    team = _num(c.get("team_size"))
    largest = _num(c.get("largest_past_job_lakh"))
    turnover = _num(r.get("annual_turnover_lakh"))
    capital = _num(r.get("working_capital_lakh"))
    name = profile.get("name") or ""
    trade = c.get("trade") or profile.get("trade") or ""
    if lang == "hi":
        return (
            f"कृपया जाँच करें: {name}, काम {trade}, {years:g} साल, टीम {team:g} लोग। "
            f"सबसे बड़ा काम लगभग {largest:g} लाख। पंजीकरण: {have_txt}। "
            f"सालाना काम लगभग {turnover:g} लाख; तैयार पैसा {capital:g} लाख। "
            "सही हो तो 'हाँ' कहें, वरना बताएं क्या बदलना है।"
        )
    if lang == "mr":
        return (
            f"कृपया तपासा: {name}, काम {trade}, {years:g} वर्षे, टीम {team:g} लोक. "
            f"सर्वात मोठे कामाची किंमत सुमारे {largest:g} लाख. नोंदणी: {have_txt}. "
            f"वर्षभराचे काम सुमारे {turnover:g} लाख; तयार पैसे {capital:g} लाख. "
            "बरोबर असल्यास 'हो' म्हणा, नाहीतर काय बदलायचे ते सांगा."
        )
    return (
        f"Please confirm: {name}, {trade}, {years:g} years, team of {team:g}. "
        f"Largest job about {largest:g} lakh. Registrations: {have_txt}. "
        f"Yearly work about {turnover:g} lakh; money ready {capital:g} lakh. "
        "Say yes to save, or tell me what to change."
    )
