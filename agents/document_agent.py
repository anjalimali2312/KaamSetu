"""Document agent: reads tender text, scanned PDFs, and photos of bills/work orders.

Every requirement carries `source_quote`, the exact sentence from the tender. We validate
every quote against the source text here AND in agents/verifier.py so the app never shows
an invented clause.
"""
import json
import re

import llm
from agents.common import lang_name, stabilise_job_card, trade_group

CHUNK_CHARS = 24000
CHUNK_OVERLAP = 1500
MAX_VISION_PAGES_PER_CALL = 5

SYSTEM = """You are the Document agent of KaamSetu. Read the tender notice and list every eligibility requirement
and money term. Copy each source_quote as an EXACT substring of the tender. If you cannot copy it exactly, use "".
Registrations (udyam, gst, pan, fssai, bank_account) and certificates use severity "fixable".
Turnover, experience years and past work value use severity "blocking".
threshold for turnover and past_work_value is in lakh rupees (1 lakh = 100000). Experience threshold is in years.
Return one JSON object with this shape and real values from the tender:
{"title": "short title", "work_type": "other", "quantity": "", "location": "", "deadline": "", "budget_rs": null,
 "requirements": [{"id": "r1", "type": "registration", "name": "gst", "threshold": null,
                   "text": "Valid GST registration", "severity": "fixable", "source_quote": "exact sentence from the tender"}],
 "money": {"emd_rs": 0, "emd_exempt_if_udyam": false, "payment_days": 30}}
work_type is one of tailoring, fabrication, catering, other.
type is one of registration, certificate, turnover, experience, past_work_value, other."""

SCANNED_PDF_SYSTEM = """You are the Document agent of KaamSetu reading scanned tender page images.
First transcribe the visible text faithfully into "source_text".
Then extract every eligibility requirement and money term into "card".
Every requirement's source_quote MUST be an EXACT substring copied verbatim from your "source_text".
If you cannot copy it verbatim, use "".
Registrations (udyam, gst, pan, fssai, bank_account) and certificates use severity "fixable".
Turnover, experience years and past work value use severity "blocking".
threshold for turnover and past_work_value is in lakh rupees (1 lakh = 100000). Experience threshold is in years.
Return one JSON object with this exact shape:
{"source_text": "verbatim transcription of the tender text visible on these pages",
 "card": {"title": "short title", "work_type": "other", "quantity": "", "location": "", "deadline": "", "budget_rs": null,
          "requirements": [{"id": "r1", "type": "registration", "name": "gst", "threshold": null,
                            "text": "Valid GST registration", "severity": "fixable",
                            "source_quote": "exact sentence copied from source_text"}],
          "money": {"emd_rs": 0, "emd_exempt_if_udyam": false, "payment_days": 30}}}
work_type is one of tailoring, fabrication, catering, other.
type is one of registration, certificate, turnover, experience, past_work_value, other."""

IMAGE_SYSTEM = """You are the Document agent of KaamSetu. Examine this photo uploaded by a small entrepreneur.
It may be a photo of past work, a bill/invoice, a work order, or a certificate.
Extract only facts clearly visible in the image. Never invent amounts, dates, or client names.
Write title and summary in {language} using very simple words.
Return one JSON object with this shape:
{"title": "short descriptive title", "kind": "work_photo", "work_type": "other",
 "quantity": "", "amount_rs": null, "date": "", "issuer": "",
 "summary": "1-2 short sentences describing what is visible", "client_note": ""}
kind must be one of work_photo, bill, work_order, certificate, other.
work_type must be one of tailoring, fabrication, catering, other.
amount_rs must be a number in rupees or null if not visible."""


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "")).strip().lower()


def _enforce_substring_quotes(card: dict, source_text: str) -> dict:
    """Blank out any source_quote that is not a substring of source_text (whitespace/case-normalized)."""
    source_n = _norm(source_text)
    if not source_n:
        for req in card.get("requirements", []):
            req["source_quote"] = ""
        return card
    for req in card.get("requirements", []):
        q = (req.get("source_quote") or "").strip()
        if q and _norm(q) not in source_n:
            req["source_quote"] = ""
    return card


def _chunk_text(text: str, max_chars: int = CHUNK_CHARS, overlap: int = CHUNK_OVERLAP) -> list:
    if len(text) <= max_chars:
        return [text]
    chunks = []
    start = 0
    length = len(text)
    while start < length:
        end = min(length, start + max_chars)
        if end < length:
            # Prefer breaking on paragraph or sentence boundary
            split = text.rfind("\n\n", start + max_chars // 2, end)
            if split == -1:
                split = text.rfind(". ", start + max_chars // 2, end)
                if split != -1:
                    split += 1
            if split != -1:
                end = split
        chunks.append(text[start:end].strip())
        if end >= length:
            break
        start = max(end - overlap, start + 1)
    return [c for c in chunks if c]


def _merge_cards(cards: list) -> dict:
    if not cards:
        return stabilise_job_card({})
    base = stabilise_job_card(dict(cards[0]))
    seen = set()
    merged_reqs = []

    def _req_key(r):
        return (
            (r.get("type") or "").lower(),
            (r.get("name") or "").lower(),
            str(r.get("threshold") or ""),
            _norm(r.get("source_quote") or r.get("text") or ""),
        )

    for c in cards:
        sc = stabilise_job_card(c)
        if not base.get("quantity") and sc.get("quantity"):
            base["quantity"] = sc["quantity"]
        if not base.get("location") and sc.get("location"):
            base["location"] = sc["location"]
        if not base.get("deadline") and sc.get("deadline"):
            base["deadline"] = sc["deadline"]
        if not base.get("budget_rs") and sc.get("budget_rs"):
            base["budget_rs"] = sc["budget_rs"]
        if (sc["money"].get("emd_rs") or 0) > (base["money"].get("emd_rs") or 0):
            base["money"]["emd_rs"] = sc["money"]["emd_rs"]
        if sc["money"].get("emd_exempt_if_udyam"):
            base["money"]["emd_exempt_if_udyam"] = True
        if sc["money"].get("payment_days") and base["money"].get("payment_days") in (None, 30):
            base["money"]["payment_days"] = sc["money"]["payment_days"]
        for req in sc.get("requirements", []):
            key = _req_key(req)
            if key in seen:
                continue
            seen.add(key)
            r_copy = dict(req)
            r_copy["id"] = f"r{len(merged_reqs) + 1}"
            merged_reqs.append(r_copy)
    base["requirements"] = merged_reqs
    return base


def _complete_json_via_complete(system: str, user: str, images=None, max_tokens: int = 1800):
    """Call `llm.complete(images=...)` and parse JSON, retrying once on parse failure."""
    sys_prompt = (
        system
        + "\n\nReply with one JSON object only. Use double quotes. "
        "No markdown fences, no comments, no trailing commas."
    )
    last = None
    prompt = user
    for _ in range(2):
        raw = llm.complete(sys_prompt, prompt, images=images, max_tokens=max_tokens, json_mode=True)
        try:
            return llm.extract_json(raw)
        except (llm.LLMError, ValueError) as exc:
            last = exc
            prompt = user + "\n\nYour previous reply was not valid JSON. Reply with JSON only."
    raise llm.LLMError(f"Could not parse JSON from vision model: {last}")


def _clean_evidence(data, note: str = "") -> dict:
    if not isinstance(data, dict):
        data = {}
    kind = str(data.get("kind") or "work_photo").strip().lower()
    if kind not in ("work_photo", "bill", "work_order", "certificate", "other"):
        kind = "other"
    work_type = str(data.get("work_type") or "other").strip().lower()
    if work_type not in ("tailoring", "fabrication", "catering", "other"):
        work_type = trade_group(str(data.get("title") or "") + " " + str(data.get("summary") or ""))
    raw_amt = data.get("amount_rs")
    amount_rs = None
    if isinstance(raw_amt, (int, float)):
        amount_rs = round(float(raw_amt), 2)
    elif isinstance(raw_amt, str):
        nums = re.findall(r"\d+(?:\.\d+)?", raw_amt.replace(",", ""))
        if nums:
            amount_rs = round(float(nums[0]), 2)
    summary = str(data.get("summary") or "").strip()
    client_note = (note or str(data.get("client_note") or "")).strip()
    return {
        "title": str(data.get("title") or "Uploaded photo evidence").strip()[:120],
        "kind": kind,
        "work_type": work_type,
        "quantity": str(data.get("quantity") or "").strip()[:120],
        "amount_rs": amount_rs,
        "date": str(data.get("date") or "").strip()[:40],
        "issuer": str(data.get("issuer") or "").strip()[:120],
        "summary": summary[:400],
        "client_note": client_note[:300],
    }


def extract_from_image(image_bytes: bytes, mime_type: str = "image/jpeg", lang: str = "en",
                       note: str = "") -> dict:
    """Read a photo of past work, a bill, or a work order using a vision model (`llm.complete(images=...)`)."""
    if llm.is_mock():
        title = note.strip()[:80] if note and note.strip() else "Uploaded photo evidence"
        return _clean_evidence({
            "title": title,
            "kind": "work_photo",
            "work_type": trade_group(note),
            "quantity": "",
            "amount_rs": None,
            "date": "",
            "issuer": "",
            "summary": "Self-reported photo evidence saved in demo mode. Connect a vision LLM to read bills and work orders automatically.",
            "client_note": note,
        }, note=note)

    user = "Extract details from this uploaded evidence image."
    if note and note.strip():
        user += f"\nEntrepreneur note: {note.strip()}"
    parsed = _complete_json_via_complete(
        IMAGE_SYSTEM.replace("{language}", lang_name(lang)),
        user,
        images=[(mime_type or "image/jpeg", image_bytes)],
        max_tokens=1000,
    )
    return _clean_evidence(parsed, note=note)


def extract_requirements(text: str, lang: str = "en") -> dict:
    """Extract structured eligibility requirements from plain or multi-page tender text."""
    text = (text or "").strip()
    if llm.is_mock():
        return _enforce_substring_quotes(stabilise_job_card(_mock_extract(text)), text)
    chunks = _chunk_text(text)
    if len(chunks) == 1:
        card = llm.complete_json(SYSTEM, chunks[0], max_tokens=2500)
        return _enforce_substring_quotes(stabilise_job_card(card), text)
    cards = []
    for idx, chunk in enumerate(chunks, start=1):
        prompt = f"[Tender part {idx} of {len(chunks)}]\n\n{chunk}"
        cards.append(llm.complete_json(SYSTEM, prompt, max_tokens=2500))
    return _enforce_substring_quotes(_merge_cards(cards), text)


def extract_from_pdf_images(page_images: list, lang: str = "en", existing_text: str = "") -> tuple:
    """Extract (card, source_text) from scanned PDF page images using the vision model.

    Always keeps source_quote values strictly as substrings of the returned source_text.
    """
    existing_text = (existing_text or "").strip()
    if not page_images:
        card = extract_requirements(existing_text, lang=lang)
        return card, existing_text

    if llm.is_mock():
        if existing_text:
            return extract_requirements(existing_text, lang=lang), existing_text
        card = stabilise_job_card({
            "title": "TENDER: Scanned PDF (demo mode)",
            "work_type": "other",
            "requirements": [],
            "money": {"emd_rs": 0, "emd_exempt_if_udyam": False, "payment_days": 30},
        })
        note = (
            f"[Scanned PDF: {len(page_images)} page image(s) detected. "
            "Connect a vision LLM to transcribe and extract requirements automatically.]"
        )
        return card, note

    transcripts = [existing_text] if existing_text else []
    cards = []
    for i in range(0, len(page_images), MAX_VISION_PAGES_PER_CALL):
        batch = page_images[i:i + MAX_VISION_PAGES_PER_CALL]
        user = (
            f"Read scanned tender pages {i + 1} to {i + len(batch)} of {len(page_images)}. "
            "Transcribe the text verbatim into source_text and extract requirements into card "
            "with exact source_quote substrings from source_text."
        )
        out = _complete_json_via_complete(SCANNED_PDF_SYSTEM, user, images=batch, max_tokens=3000)
        if not isinstance(out, dict):
            continue
        src = str(out.get("source_text") or "").strip()
        if src:
            transcripts.append(src)
        card_part = out.get("card") if isinstance(out.get("card"), dict) else out
        cards.append(card_part)

    full_source = "\n\n".join(t for t in transcripts if t).strip()
    merged = _merge_cards(cards) if cards else stabilise_job_card({})
    merged = _enforce_substring_quotes(merged, full_source)
    return merged, full_source


def _sentences(text):
    # Split on sentence punctuation followed by whitespace (preserve page breaks cleanly)
    return [s.strip() for s in re.split(r"(?<=[.;])\s+|\n{2,}", text) if s.strip()]


def _quote(sentence: str) -> str:
    """Return the sentence without trailing punctuation so it is a guaranteed substring of the source."""
    return sentence.rstrip(".;").strip()


def _mock_extract(text: str) -> dict:
    reqs, n = [], 0
    seen = set()

    def add(**kw):
        nonlocal n
        key = (kw.get("type"), kw.get("name", ""), kw.get("threshold"))
        if key in seen:
            return
        seen.add(key)
        n += 1
        reqs.append({"id": f"r{n}", "severity": "fixable", **kw})

    for s in _sentences(text):
        low = s.lower()
        if "udyam" in low and "exempt" not in low and ("register" in low or "registration" in low or "portal" in low):
            add(type="registration", name="udyam", text="Udyam registration", source_quote=_quote(s))
        if re.search(r"\bgst\b", low) and "exempt" not in low:
            add(type="registration", name="gst", text="Valid GST registration", source_quote=_quote(s))
        if re.search(r"\bpan\b", low):
            add(type="registration", name="pan", text="PAN card", source_quote=_quote(s))
        if "fssai" in low:
            add(type="registration", name="fssai", text="FSSAI registration", source_quote=_quote(s))
        m = re.search(r"turnover.*?rs\.?\s*([\d.,]+)\s*(lakh|lac|crore)", low)
        if m:
            val = float(m.group(1).replace(",", "")) * (100 if m.group(2) == "crore" else 1)
            add(type="turnover", threshold=val, severity="blocking",
                text=f"Annual turnover of at least Rs {val:g} lakh", source_quote=_quote(s))
        m = re.search(r"at least\s+(\d+)\s+years", low)
        if m:
            add(type="experience", threshold=int(m.group(1)), severity="blocking",
                text=f"At least {m.group(1)} years of experience", source_quote=_quote(s))
        m = re.search(r"similar\s+(?:completed\s+)?work.*?rs\.?\s*([\d.,]+)\s*(lakh|lac|crore)", low)
        if m:
            val = float(m.group(1).replace(",", "")) * (100 if m.group(2) == "crore" else 1)
            add(type="past_work_value", threshold=val, severity="blocking",
                text=f"One similar completed work of Rs {val:g} lakh or more", source_quote=_quote(s))
        m = re.search(r"valid\s+([a-z ]+?)\s+(?:skill\s+)?certificate", low)
        if m:
            add(type="certificate", name=m.group(1).strip().split()[-1],
                text=f"Valid {m.group(1).strip()} certificate", source_quote=_quote(s))

    emd = re.search(r"(?:earnest money deposit|emd).*?rs\.?\s*([\d,]+)", text, re.I)
    exempt = bool(re.search(r"exempt(?:ed)?\s+from\s+(?:the\s+)?(?:earnest money deposit|emd)", text, re.I)) and "udyam" in text.lower()
    pay = re.search(r"payment\s+within\s+(\d+)\s+days", text, re.I)
    first = _sentences(text)[0] if _sentences(text) else "Uploaded tender"
    title = re.sub(r"^DEMO TENDER NOTICE\s*-\s*", "", first).strip(" .")[:90]
    return {
        "title": f"TENDER: {title}", "work_type": _guess_work_type(text), "quantity": "", "location": "",
        "deadline": "", "budget_rs": None, "requirements": reqs,
        "money": {"emd_rs": int(emd.group(1).replace(",", "")) if emd else 0,
                  "emd_exempt_if_udyam": exempt, "payment_days": int(pay.group(1)) if pay else 30},
    }


def _guess_work_type(text):
    return trade_group(text)
