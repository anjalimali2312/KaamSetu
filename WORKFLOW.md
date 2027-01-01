# KaamSetu workflow (base version)

Principle: **GenAI reasons and explains; the verifier checks every claim against its source; we never promise an opportunity someone is not eligible for.**

## 1. End-to-end flow

```
ENTREPRENEUR                                   CLIENT
1 Interview (voice/chat)                        4 Posts a need (voice/text)
  Interviewer agent -> profile                    Job agent -> job card
2 Confirm profile (read-back)                   5 Job card appears on the Work Board
3 Profile = Capability + Readiness
              \                                  /
               6 Match and label (Matching agent + Verifier)
                  Ready  |  Preparation required  |  Not currently eligible
                    |            |                         |
        7a Quotation      7b ReadyPath plan         7c Other routes (TODO: subcontract, mentor)
        (Writer agent)    (Advisor agent), then
                          update profile, re-match
                    |
        8 Client views quotations, accepts one
        9 Work done -> client rates
       10 Verified portfolio entry -> better matches next time (loop)
```

## 2. Step by step (what exists in this starter)

| # | Step | Route / file | Agent | Status |
|---|---|---|---|---|
| 1 | Interview | `/onboard`, `POST /api/interview` | interviewer | Done (mock script + LLM mode) |
| 2 | Confirm and save | `POST /api/interview/confirm` | - | Done |
| 3 | Profile page | `/profile` | - | Done |
| 4 | Client posts need | `/client/post` | job_agent | Done |
| 5 | Tender intake | `/tenders` | document_agent | Done (text/PDF) |
| 6 | Match and label | `/jobs`, `/jobs/<id>` | matching_agent + verifier | Done |
| 7a | Quotation + PDF | `/jobs/<id>/quote`, `/quotations/<id>/pdf` | writer_agent | Done |
| 7b | ReadyPath | shown on `/jobs/<id>` | advisor_agent | Done (prompt-stuffed notes) |
| 8 | Client accepts | `/client/posts`, `POST /client/quotations/<id>/accept` | - | Done |
| 9 | Rating | `/jobs/<id>/rate` | - | Done |
| 10 | Verified portfolio | `/profile` | - | Done (basic) |

## 3. Labels and rules

Each requirement in a job card has a `type` and a `severity`.

| type | checked against | severity usually |
|---|---|---|
| registration (`udyam`, `gst`, `pan`, `fssai`, `bank_account`) | `readiness[name]` | fixable |
| certificate (`welding`...) | `readiness.certificates` | fixable |
| turnover (lakh) | `readiness.annual_turnover_lakh` | blocking |
| experience (years) | `capability.years_experience` | blocking |
| past_work_value (lakh) | `capability.largest_past_job_lakh` | blocking |
| other | not checked, shown as "?" | - |

Label: any unmet **blocking** requirement -> `not_eligible`; else any unmet **fixable** -> `prepare`; else `ready`.

Money check: deposit (EMD) vs working capital, with the Udyam exemption flag read from the tender text, plus payment days.

## 4. Verifier

1. Every `source_quote` must be a substring of the tender text, otherwise the quote is blanked and an issue is recorded.
2. The LLM's label must equal the rules label, otherwise the rules label wins and an issue is shown on the job page.

## 5. Data model (SQLite)

`entrepreneurs(id, name, language, district, trade, capability JSON, readiness JSON)` ·
`clients(id, name, type, location)` ·
`jobs(id, client_id, source private|tender, title, card JSON, source_text, status open|accepted|done)` ·
`quotations(id, job_id, entrepreneur_id, body JSON, status sent|accepted)` ·
`ratings(job_id, entrepreneur_id, score, note)` ·
`portfolio(entrepreneur_id, title, details JSON, verified)` ·
`matches(job_id, entrepreneur_id, profile_hash, result JSON)` (cache; cleared when a rating is saved).

Job card JSON is documented at the top of `agents/job_agent.py`.

## 6. Agent contracts (inputs and outputs)

- **Interviewer**: transcript -> `{profile, next_message, done}`; profile has `name`, `trade`, `capability{...}`, `readiness{...}`.
- **Job agent**: free text -> job card (+ `clarifying_questions`).
- **Document agent**: tender text -> job card with `requirements[]` each having an exact `source_quote`.
- **Matching agent**: profile + job -> `{label, reason, requirements[{met,gap,quote}], money, verifier}`.
- **Advisor agent**: missing requirements + `policy_notes.json` -> `{steps[{title,how,official_link}], disclaimer}`.
- **Writer agent**: profile + job + her description -> `{intro_message, items[], total, advance_pct, payment_terms, validity_days, coach_note}`.

## 7. Demo script (about 4 minutes)

1. Rekha: interview (or pick the persona), profile appears.
2. Jobs: uniform order *Ready*, hospital scrubs *Preparation required* (GST), demo tender *Preparation required* (Udyam + GST).
3. Open the tender: quoted clauses, ReadyPath plan, deposit note.
4. Create a quotation for the *Ready* job, download the PDF.
5. Switch to the school (client): accept, rate.
6. Back to Rekha: verified portfolio entry.
7. Switch to Suresh: the municipal maintenance tender is *Not currently eligible*, with the exact reasons.
