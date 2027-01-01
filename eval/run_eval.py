"""Score 20 hand-labelled matches.

Prints label accuracy, quote accuracy, and the verifier override rate.

  python eval/run_eval.py

Label accuracy uses the label shown to the user (rules win if the model disagrees).
Quote accuracy: a valid source quote must still be shown unchanged; a quote that is
not in the tender must be blanked. Verifier override rate is how often the model's
label was replaced by the rules label. In mock mode that rate is zero.
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402
from agents import matching_agent  # noqa: E402
from eval.cases import CASES  # noqa: E402


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "")).strip().lower()


def quote_ok(shown: str, original: str, source: str) -> bool:
    shown_n, orig_n, source_n = _norm(shown), _norm(original), _norm(source)
    if orig_n and source_n and orig_n in source_n:
        return shown_n == orig_n
    return shown_n == "" or (bool(source_n) and shown_n in source_n)


def score_case(case: dict) -> dict:
    entrepreneur = dict(case["entrepreneur"])
    job = {"id": case["id"], "source_text": case["job"].get("source_text", ""), "card": case["job"]["card"]}
    result = matching_agent.match(entrepreneur, job, "en")
    by_id = {r.get("id"): r for r in job["card"].get("requirements", [])}
    good = total = 0
    for shown in result.get("requirements", []):
        total += 1
        original = (by_id.get(shown.get("id")) or {}).get("source_quote") or ""
        good += int(quote_ok(shown.get("quote") or "", original, job["source_text"]))
    verifier = result.get("verifier") or {}
    return {
        "id": case["id"],
        "expected": case["expected_label"],
        "label": result.get("label"),
        "label_ok": result.get("label") == case["expected_label"],
        "quote_good": good,
        "quote_total": total,
        "overridden": bool(verifier.get("overridden")),
        "note": case.get("note", ""),
    }


def run() -> dict:
    rows = [score_case(case) for case in CASES]
    n = len(rows)
    label_hits = sum(r["label_ok"] for r in rows)
    quote_good = sum(r["quote_good"] for r in rows)
    quote_total = sum(r["quote_total"] for r in rows)
    overrides = sum(r["overridden"] for r in rows)
    return {
        "provider": config.LLM_PROVIDER,
        "n": n,
        "label_hits": label_hits,
        "label_accuracy": label_hits / n if n else 0,
        "quote_good": quote_good,
        "quote_total": quote_total,
        "quote_accuracy": (quote_good / quote_total) if quote_total else 1,
        "overrides": overrides,
        "override_rate": overrides / n if n else 0,
        "failures": [r for r in rows if not r["label_ok"] or r["quote_good"] != r["quote_total"]],
    }


def main():
    report = run()
    print(f"KaamSetu eval — {report['n']} cases (provider: {report['provider']})")
    print(f"label accuracy:         {report['label_hits']}/{report['n']} ({report['label_accuracy']:.1%})")
    print(
        f"quote accuracy:         {report['quote_good']}/{report['quote_total']} "
        f"({report['quote_accuracy']:.1%})"
    )
    print(f"verifier override rate: {report['overrides']}/{report['n']} ({report['override_rate']:.1%})")
    for row in report["failures"]:
        print(f"  {row['id']}: label {row['label']} expected {row['expected']} — {row['note']}")
    return 0 if not report["failures"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
