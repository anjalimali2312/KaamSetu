"""Verifier agent: the last check before anything is shown to the user.

Checks
  1. Every quoted clause really appears in the tender text (no invented clauses).
  2. The label produced by the LLM matches the deterministic rules_check() label.
     If they disagree the rules label wins and the issue is recorded.
  3. Pass 2 (real LLM only): re-read the reason against the tender and flag claims
     about the tender that the source text does not support.
Every issue is written to the verifier_log table when a database context is open.
"""
import json
import re
import llm
import db


def _norm(s: str) -> str:
    import re
    return re.sub(r"\s+", " ", (s or "")).strip().lower()


PASS2_SYSTEM = """You are the Verifier of KaamSetu, doing a second read of a match explanation.
Compare the reason with the tender source text.
Flag a claim only when it states a rule, amount, date, clause, or exemption that the source text does not contain.
Do not flag the ready/prepare/not-eligible label itself.
Do not flag facts about the entrepreneur (years, registrations, turnover, certificates, team).
Do not flag advice about what the person should do next.
If nothing about the tender is unsupported, return {"unsupported": []}.
Otherwise return {"unsupported": [{"claim": "short claim", "why": "what is missing from the source"}]}.
"""


def verify_match(result: dict, job: dict, rules: dict, entrepreneur_id=None, job_id=None) -> dict:
    issues = []
    source = job.get("source_text", "") or ""
    source_n = _norm(source)
    if source_n:
        for r in result.get("requirements", []):
            q = _norm(r.get("quote", ""))
            if q and q not in source_n:
                issues.append(f"Quoted clause for {r.get('id')} was not found in the tender text.")
                r["quote"] = ""  # never show an unverifiable quote
    proposed = result.get("label")
    final = proposed
    if final != rules["label"]:
        issues.append(f"Label '{final}' disagreed with rules check '{rules['label']}'; using the rules label.")
        final = rules["label"]
    issues.extend(_pass2(result.get("reason", ""), source, result.get("requirements") or []))
    jid = job.get("id") if job_id is None else job_id
    db.log_verifier_issues(issues, job_id=jid, entrepreneur_id=entrepreneur_id)
    return {
        "ok": not issues,
        "issues": issues,
        "final_label": final,
        "proposed_label": proposed,
        "rules_label": rules["label"],
        "overridden": proposed != rules["label"],
    }


def _pass2(reason: str, source: str, requirements: list) -> list:
    """LLM re-read. Skipped in mock mode and when there is no tender text to check against."""
    if llm.is_mock() or not (source or "").strip() or not (reason or "").strip():
        return []
    user = json.dumps(
        {
            "source_text": source[:12000],
            "reason": reason,
            "checklist": [
                {"id": r.get("id"), "text": r.get("text"), "gap": r.get("gap"), "quote": r.get("quote")}
                for r in requirements
            ],
        },
        ensure_ascii=False,
    )
    try:
        out = llm.complete_json(PASS2_SYSTEM, user, max_tokens=800)
    except llm.LLMError as exc:
        return [f"Unsupported claim check could not be completed ({exc})."]
    items = out.get("unsupported") if isinstance(out, dict) else None
    if not isinstance(items, list):
        return ["Verifier pass 2 returned an unexpected result."]
    found = []
    for item in items:
        if isinstance(item, str) and item.strip():
            found.append(f"Unsupported claim: {item.strip()}")
        elif isinstance(item, dict):
            claim = str(item.get("claim") or "").strip()
            why = str(item.get("why") or "").strip()
            if claim:
                found.append(f"Unsupported claim: {claim}" + (f" — {why}" if why else ""))
    return found


_MONTH_RE = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
)
_EXPERIENCE_RE = re.compile(r"\b(\d+(?:\.\d+)?)\s*(?:\+\s*)?years?(?:\s+of)?\s+experience\b", re.I)
_WARRANTY_CLAUSE_RE = re.compile(
    r"(?:\s+and\s+|\s+with\s+)?(?:a\s+)?(?:\d+[\s-]*(?:day|week|month|year)s?\s+)?warranty[^.,;]*",
    re.I,
)
_DATE_RE = re.compile(
    rf"\b(?:\d{{1,2}}(?:st|nd|rd|th)?\s+{_MONTH_RE}(?:\s+\d{{4}})?|{_MONTH_RE}\s+\d{{1,2}}(?:,?\s+\d{{4}})?|\d{{4}}-\d{{2}}-\d{{2}})\b",
    re.I,
)


def _split_sentences(text: str) -> list:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", (text or "").strip()) if s.strip()]


def _clean_text(text: str) -> str:
    text = re.sub(r"\s+([.,;])", r"\1", text)
    text = re.sub(r"\s{2,}", " ", text)
    return text.strip()


def verify_quotation(body: dict, entrepreneur: dict, structured_answers: dict = None,
                     job_id=None, entrepreneur_id=None) -> dict:
    """Verify factual claims in a quotation intro (experience, warranty, start date).

    Drops unsupported claims from `body['intro_message']` and logs every issue to `verifier_log`.
    """
    issues = []
    if not isinstance(body, dict):
        return {"ok": True, "issues": [], "removed": []}
    intro = str(body.get("intro_message") or "")
    if not intro.strip():
        return {"ok": True, "issues": [], "removed": []}

    cap = (entrepreneur or {}).get("capability") or {}
    actual_years = cap.get("years_experience")
    ans = structured_answers or {}
    allowed_warranty = str(ans.get("warranty") or "").strip().lower()
    has_warranty_answer = bool(allowed_warranty) and allowed_warranty not in (
        "no warranty", "none", "no", "not specified", "काही नाही", "कोई नहीं",
    )
    allowed_start = str(ans.get("start_date") or "").strip().lower()
    allowed_start_n = _norm(allowed_start)

    kept_sentences = []
    removed = []

    for sent in _split_sentences(intro):
        drop_sent = False
        cleaned = sent

        # 1. Years of experience claim must match entrepreneur capability
        for m in _EXPERIENCE_RE.finditer(cleaned):
            try:
                claimed = float(m.group(1))
                actual = float(actual_years) if actual_years is not None else None
            except (TypeError, ValueError):
                claimed, actual = None, None
            if claimed is not None and (actual is None or abs(claimed - actual) > 0.01):
                issues.append({
                    "kind": "quotation_claim",
                    "issue": f"Removed unsupported experience claim ({m.group(0).strip()}); profile has {actual_years}.",
                })
                removed.append(m.group(0).strip())
                drop_sent = True
                break

        if drop_sent:
            continue

        # 2. Warranty claim must match confirmed interview answer (if provided)
        if re.search(r"\bwarranty\b", cleaned, re.I):
            warranty_ok = False
            if has_warranty_answer:
                # Check any numeric duration claimed also appears in the confirmed warranty answer
                claimed_nums = re.findall(r"\d+", cleaned.lower())
                ans_nums = re.findall(r"\d+", allowed_warranty)
                if not claimed_nums or (ans_nums and any(n in ans_nums for n in claimed_nums)):
                    warranty_ok = True
            if not warranty_ok:
                m_w = _WARRANTY_CLAUSE_RE.search(cleaned)
                bad_txt = m_w.group(0).strip() if m_w else "warranty claim"
                issues.append({
                    "kind": "quotation_claim",
                    "issue": f"Removed unsupported warranty claim ({bad_txt}).",
                })
                removed.append(bad_txt)
                if m_w:
                    cleaned = _clean_text(cleaned[:m_w.start()] + cleaned[m_w.end():])
                    if len(re.findall(r"\w+", cleaned)) < 3:
                        drop_sent = True
                else:
                    drop_sent = True

        if drop_sent:
            continue

        # 3. Specific calendar start date claim must match confirmed start_date answer
        date_match = _DATE_RE.search(cleaned)
        if date_match and re.search(r"\b(?:start|starting|begin|commence)\b", cleaned, re.I):
            claimed_date_n = _norm(date_match.group(0))
            if not allowed_start_n or claimed_date_n not in allowed_start_n:
                issues.append({
                    "kind": "quotation_claim",
                    "issue": f"Removed unsupported start date claim ({date_match.group(0)}).",
                })
                removed.append(date_match.group(0))
                drop_sent = True

        if not drop_sent and cleaned:
            kept_sentences.append(cleaned)

    body["intro_message"] = " ".join(kept_sentences).strip()
    eid = (entrepreneur or {}).get("id") if entrepreneur_id is None else entrepreneur_id
    db.log_verifier_issues(issues, job_id=job_id, entrepreneur_id=eid)
    return {"ok": not issues, "issues": issues, "removed": removed}
