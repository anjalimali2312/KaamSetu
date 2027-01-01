# Backlog (copy each task into your coding copilot)

Read `WORKFLOW.md` and `.github/copilot-instructions.md` first. Keep the mock fallbacks working and run `pytest -q` after each task.

## Priority 1: make GenAI the real engine
- [ ] **Connect a real LLM.** Set `LLM_PROVIDER` and keys in `.env`. Run through the golden path and fix any prompt that returns bad JSON.
- [x] **Interviewer in the user's language.** Test `agents/interviewer.py` in Marathi/Hindi. Add a read-back confirmation step in the user's language before saving.
- [x] **Verifier pass 2.** In `agents/verifier.py`, add an LLM call that re-reads the final reason against the source text and flags unsupported claims. Log every issue to a new `verifier_log` table.
- [x] **Evaluation script.** Create `eval/run_eval.py` that runs 20 hand-labelled (profile, job) cases and prints label accuracy, quote accuracy and verifier override rate.

## Priority 2: finish the must-build list
- [x] **Photo evidence.** Profile page: upload photos of past work, bills or work orders. Add `document_agent.extract_from_image` using a vision model and `llm.complete(images=...)`. Save results as portfolio items with `verified=0` (self-reported).
- [x] **Better tender extraction.** Test with 3 real tender PDFs. Handle multi-page text and scanned PDFs (send page images to the vision model). Keep the "quote must be a substring of the source" rule.
- [x] **Updating readiness.** Add `/profile/edit` so an entrepreneur can tick "I now have Udyam / GST" and re-run matching (the `matches` cache already uses a profile hash).
- [x] **Voice replies.** Add text-to-speech for assistant messages (browser `speechSynthesis` first, then Sarvam or Bhashini).
- [x] **Better Marathi speech input.** Add `POST /api/speech` that sends audio to Sarvam or Bhashini and returns text; use it in `static/app.js` instead of the browser API.

## Priority 3: polish for judges
- [ ] **Language everywhere.** Move all UI strings to `i18n.py` *(done in code)*; get Hindi and Marathi reviewed by a native speaker.
- [x] **Writer agent extras.** `translate_message` for client and entrepreneur chat; `portfolio_story` to turn a rating plus photos into a portfolio paragraph.
- [x] **Quotation edit.** Let the user edit line items before sending; add voice editing.
- [x] **ReadyPath retrieval.** Replace prompt-stuffing with FAISS or Chroma over official documents (Udyam, EMD exemption policy, prior-learning certification, FSSAI, GST). Keep source links and `verified_on` dates visible in the UI.
- [ ] **Deploy.** Render, Railway or Hugging Face Spaces *(config files added: `render.yaml`, `Procfile`, `Dockerfile`; live deploy still needed)*. Use a persistent disk for SQLite or switch to Postgres/Supabase. Never commit `.env`.
- [ ] **Backup demo video.** Record the golden path in case live voice or the network fails.

## Pitch only (do not build now)
Mentor network and subcontracting marketplace · live tender feeds · WhatsApp channel · loan application support · more trades and languages.
