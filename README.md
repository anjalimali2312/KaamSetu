# KaamSetu (prototype starter)

Voice-first GenAI website that matches skilled micro-entrepreneurs (tailors, caterers, fabricators...) with work they can
realistically win, tells them honestly whether they are **Ready / need Preparation / Not eligible**, and helps them
get ready and quote professionally.

This starter runs end to end **without any API key** (demo mode, scripted agents). Add an LLM key to switch the agents to real GenAI.

## Quick start

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env               # Windows: copy .env.example .env
python app.py                      # open http://127.0.0.1:5000
pytest -q                          # smoke test of the whole golden path
```

## Try the golden path (demo mode)

1. Open the site. Use the **Demo persona** bar to pick *Rekha Patil (tailoring)*.
2. **Jobs**: see jobs labelled Ready / Preparation required / Not eligible, with reasons and quoted clauses.
3. Open the demo tender: see what is missing and the ReadyPath plan.
4. Open a *Ready* job, then **Create quotation**: describe the job, get an English quotation and download the PDF.
5. Switch to the **client** in the bar (Sunrise English School), open **My posts**, accept the quotation, then **Rate the work**.
6. Back on Rekha's **profile**: the job is now in her verified portfolio.
7. To create a new provider profile, log in with your phone number first and choose the provider role; the demo OTP is `123456`. Demo personas remain available for trying existing sample profiles. Also try **Post a need** as a client and **Tenders** (paste any tender text).

## Connect a real LLM

Edit `.env`:

```
LLM_PROVIDER=anthropic     # or openai | gemini
ANTHROPIC_API_KEY=...
ANTHROPIC_MODEL=<model name from your provider>
```

`llm.py` is the only file that talks to a provider. Each agent checks `llm.is_mock()` and falls back to its scripted
version, so the app keeps working if you remove the key.

## Project map

| Path | What it does |
|---|---|
| `app.py` | Flask routes for both sides (entrepreneur and client) |
| `llm.py` | Provider-agnostic LLM helper (`complete`, `complete_json`) |
| `agents/interviewer.py` | Voice/chat interview -> capability + readiness profiles |
| `agents/job_agent.py` | Client's free text -> structured job card |
| `agents/document_agent.py` | Tender text -> requirement checklist with exact quoted clauses |
| `agents/matching_agent.py` | Ready / prepare / not eligible + reason; `rules_check` is the deterministic safety net |
| `agents/verifier.py` | Checks quotes exist in the source and the label agrees with the rules |
| `agents/advisor_agent.py` | ReadyPath plan grounded in `data/policy_notes.json` |
| `agents/writer_agent.py` | Quotation + intro message |
| `services/pdf.py`, `services/text_extract.py` | Quotation PDF, tender PDF text extraction |
| `db.py`, `data/seed.json` | SQLite helpers and demo data (3 personas, 4 clients, 7 jobs, 2 demo tenders) |
| `templates/`, `static/` | Mobile-first UI, browser voice input (`app.js`) |
| `WORKFLOW.md` | Full workflow, data model, prompts |
| `TODO.md` | Backlog written as copy-paste tasks for your coding copilot |

## Important notes

- **All data is demo data** (fictional organisations and tender notices).
- `data/policy_notes.json` is a **placeholder**. Verify every entry against the official website before the demo and fill in `verified_on`.
- Hindi and Marathi UI strings (`i18n.py`) need a native speaker's review.
- Browser speech recognition quality for Marathi varies; test it early. `app.js` uses `POST /api/speech` (Sarvam AI / Bhashini) when configured, with browser `SpeechRecognition` as fallback.

## Deployment (Render / Railway / Hugging Face Spaces)

Ready-to-use files are included: [render.yaml](render.yaml), [Procfile](Procfile), and [Dockerfile](Dockerfile).

- **Render:** Connect the repo as a Blueprint (`render.yaml`). It mounts a persistent disk at `/var/data` for `DB_PATH` and `UPLOAD_DIR`, then set `GEMINI_API_KEY` (and optional `SARVAM_API_KEY`) in the dashboard.
- **Railway:** Uses `Procfile` (`gunicorn -w 2 -b 0.0.0.0:$PORT app:app`). Attach a persistent volume and point `DB_PATH` and `UPLOAD_DIR` to it (or switch `db.py` to Postgres/Supabase).
- **Hugging Face Spaces (Docker):** Uses `Dockerfile` (port `7860`, `/data` persistent storage). Add API keys under **Space Secrets**.
- **Security:** Never commit `.env` (it is already listed in `.gitignore`).


