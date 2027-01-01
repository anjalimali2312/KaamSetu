"""Advisor agent (ReadyPath): turns the missing requirements into a step-by-step readiness plan.

Uses `services/retrieval.py` (FAISS or Chroma when installed, otherwise pure-Python TF-IDF
cosine-similarity retrieval) over `data/policy_notes.json` instead of stuffing every note
into the prompt. Always preserves `official_link` and `verified_on` dates for the UI.

IMPORTANT: policy_notes.json is a placeholder. Verify each entry against the official site before the demo.
"""
import json

import llm
from agents.common import lang_name
from services import retrieval

SYSTEM = """You are the Advisor agent (ReadyPath) of KaamSetu. Given the requirements an entrepreneur is missing, write a
short step-by-step plan. Use ONLY the retrieved policy documents provided; if they do not cover something, say
"check the official website". Never state fees, thresholds or dates that are not in the retrieved documents.
Preserve official_link and verified_on from the matching retrieved document verbatim.
Write in {language} with very simple words.
Return one JSON object with this shape:
{"steps": [{"title": "short title", "how": "what to do", "official_link": "https://example.gov.in", "verified_on": null}],
 "disclaimer": "Rules change. Confirm each step on the official website."}"""


def _retrieve_for_gaps(missing: list, money_note: str) -> dict:
    """Retrieve the top relevant policy documents for each missing requirement and money note."""
    retrieved = {}
    for r in missing:
        q = " ".join(str(r.get(k) or "") for k in ("name", "type", "text", "gap"))
        hits = retrieval.retrieve(q, top_k=2)
        for h in hits:
            retrieved.setdefault(h["key"], h)
    if money_note:
        for h in retrieval.retrieve(money_note + " emd exemption udyam deposit", top_k=2):
            retrieved.setdefault(h["key"], h)
    return retrieved


def plan(entrepreneur: dict, match_result: dict, lang: str = "en") -> dict:
    missing = [r for r in match_result.get("requirements", []) if r.get("met") is False]
    money = match_result.get("money", {})
    money_note = money.get("note", "")
    if not missing and not money_note:
        return {"steps": [], "disclaimer": "", "retrieval_backend": retrieval.active_backend()}

    docs_map = _retrieve_for_gaps(missing, money_note)
    backend = retrieval.active_backend()

    if llm.is_mock():
        steps = []
        for r in missing:
            q = " ".join(str(r.get(k) or "") for k in ("name", "type", "text", "gap"))
            hits = retrieval.retrieve(q, top_k=1)
            n = hits[0] if hits else {}
            steps.append({
                "title": n.get("title", r.get("text", "")),
                "how": n.get("summary", r.get("gap", "")),
                "official_link": n.get("official_link", ""),
                "verified_on": n.get("verified_on"),
            })
        if money_note:
            hits = retrieval.retrieve("emd exemption udyam deposit", top_k=1)
            n = hits[0] if hits else {}
            steps.append({
                "title": n.get("title", "Deposit and payment terms"),
                "how": money_note + (f" {n.get('summary', '')}" if n.get("summary") else ""),
                "official_link": n.get("official_link", ""),
                "verified_on": n.get("verified_on"),
            })
        return {
            "steps": steps,
            "disclaimer": "Rules change. Confirm each step on the official website.",
            "retrieval_backend": backend,
        }

    retrieved_docs = [
        {
            "key": d["key"],
            "title": d["title"],
            "summary": d["summary"],
            "official_link": d["official_link"],
            "verified_on": d["verified_on"],
        }
        for d in docs_map.values()
    ]
    user = json.dumps(
        {"missing": missing, "money_note": money_note, "retrieved_documents": retrieved_docs},
        ensure_ascii=False,
    )
    out = llm.complete_json(SYSTEM.replace("{language}", lang_name(lang)), user)
    if not isinstance(out, dict):
        out = {}
    by_link = {d["official_link"]: d for d in retrieved_docs if d.get("official_link")}
    steps = []
    for step in out.get("steps") or []:
        if not isinstance(step, dict):
            continue
        link = str(step.get("official_link") or "")
        verified_on = step.get("verified_on")
        if not verified_on and link in by_link:
            verified_on = by_link[link].get("verified_on")
        steps.append({
            "title": str(step.get("title") or ""),
            "how": str(step.get("how") or ""),
            "official_link": link,
            "verified_on": verified_on,
        })
    return {
        "steps": steps,
        "disclaimer": str(out.get("disclaimer") or "Rules change. Confirm each step on the official website."),
        "retrieval_backend": backend,
    }
