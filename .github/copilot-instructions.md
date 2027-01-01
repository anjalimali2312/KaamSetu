# Project instructions for AI coding assistants

KaamSetu is a Flask + SQLite website. GenAI agents (in `agents/`) do the reasoning; a verifier checks their output.

Rules
- Only `llm.py` talks to an LLM provider. Agents call `llm.complete_json(system, user)` and must keep a scripted fallback used when `llm.is_mock()` is true.
- Never show an eligibility claim or quoted clause that is not verified: every tender requirement needs an exact `source_quote` that is a substring of the source text, and every label passes through `agents/verifier.py`.
- Money amounts are stored in lakh rupees (1 lakh = 100000) in profiles and thresholds, and in rupees in job budgets and deposits.
- Keep UI mobile-first, large buttons, short sentences, voice input via `data-voice` attribute on inputs and textareas.
- UI text goes through `i18n.py` (`t('key')`). LLM replies to users are written in the selected language (`en`, `hi`, `mr`).
- All seed data is fictional demo data. Do not add real people, organisations or unverified policy figures. `data/policy_notes.json` entries must be verified against official sources.
- After every change run `pytest -q`; add a test for each new route or agent.

Structure
- `app.py` routes · `db.py` SQLite helpers · `agents/` one file per agent · `services/` PDF and text extraction · `templates/` Jinja · `static/` CSS and JS.
