# CLAUDE.md: context for Claude Code

## What this project is

**IPO Appraisal Copilot**, Team Cipher's entry for **AUreka Hackathon by AU Small Finance Bank**, use case **UC2: AI-Powered IPO Note and Investment Working Automation**. We are in the **prototype phase**. The submission deadline is **20 Dec 2026**, and feature freeze is the morning of **19 Dec**.

A bank's DCM desk appraises IPOs for treasury investment. The system takes in the IPO documents: RHP, DRHP, anchor allocation file, price band ads (scanned English and Hindi), the bank's Investment Policy extract (scanned) and its Capital Market Exposure summary. It produces a cited, policy-checked **first draft** of:

- the IPO Working (Excel)
- the IC Note (Word/PDF)
- an Exception Report
- an Audit Trail

A human reviews and approves everything. The reference case is **Tonbo Imaging India Ltd**: offer for sale only, price band ₹665–700, anchor date 14 Oct 2026.

## Sources of truth (in this order)

1. `docs/references/problem-statement.pdf`: the requirements and the scoring rubric.
2. `docs/design.md`: the system design. **If the slides and the design disagree, the design wins.**
3. `docs/references/system-design.pdf` and `docs/references/idea-phase-deck.pdf`: what we promised the judges.
4. The contract header at the top of each file: what that file must do.

## Non-negotiable principles (from design §1)

- **The LLM extracts, code computes, rules decide, a human approves.** The LLM never does arithmetic, never applies a threshold and never writes a number into narrative text. Narrative uses `{{placeholder}}` IDs, and code fills in the numbers.
- **The system never recommends or decides.** The Recommendation section stays empty and needs a human sign-off. The best possible automated conclusion is "Eligible subject to conditions".
- **No fact without a source:** every value carries its document ID, PDF page index, printed page label, section and bounding box.
- **Never silently pick between sources:** a disagreement beyond tolerance raises a Conflict exception.
- **Never invent:** a value is Not available, Not applicable (set by a rule, never by the LLM) or Pending.
- **Uncertainty gives Manual review,** never Pass or Fail.
- **Money is `Decimal`, parsed straight from strings.** Never use `float`. Use `app.core.decimal_ctx.D`.
- **Reporting basis:** consolidated by default, standalone on a toggle. **A metric never mixes the two bases** (raise `MixedBasisError`).
- **Price-dependent metrics and checks run at both price-band ends.**
- **Append-only, with a hash-chained audit trail.** Corrections create new versions, and original candidates are kept.
- **Point-in-time:** data published after the case's appraisal as-of time is excluded.
- **Outputs come from one frozen case version** and are stamped with its manifest hash.
- **Policy rules are YAML,** loaded with `yaml.safe_load` and evaluated with a fixed operator set. Never `eval`.

## Stack

- Python 3.11, FastAPI, SQLAlchemy 2, PostgreSQL, Alembic. SQLite for local dev and tests: models use only portable types.
- PDFs and tables: PyMuPDF, pdfplumber, Camelot. OCR: Textract, with Tesseract as the fallback.
- Excel: openpyxl, then a headless LibreOffice recalculation and a reconciliation against Python. IC Note: docxtpl, then PDF through LibreOffice.
- Frontend: new build (not the Lovable prototype): Vite, React, TypeScript, Tailwind, shadcn/ui, TanStack Query, react-pdf. See `docs/decisions/0003-new-frontend.md`.
- LLM: **only through `app/llm/adapter.py`**. Providers are `mock` (the default, with no network), `local` (self-hosted open-weight model, the production default), `azure_openai` (the bank's tenant), `none`, and `groq` (prototype only). `groq` accepts Public documents only, enforced in `llm/router.py`. See `docs/decisions/0004-llm-routing-inside-the-bank.md`.
- Queue: `inline` locally, SQS in AWS.

## Repo map

```
backend/app/
  api/          FastAPI routers (cases, documents, fields, exceptions, review, outputs, audit)
  core/         db, storage, hashing, audit_chain, decimal_ctx, errors
  models/       SQLAlchemy models (five required records + supporting records)
  schemas/      Pydantic: required records, strict LLM JSON
  pipeline/     s1_ingest … s8_generate, orchestrator, states
  llm/          adapter, router, cache, providers/, prompts/*.v1.md
  catalogue/    fields, calculations, policy_rules, source_hierarchy, sections, ic_note_template (YAML)
backend/tests/  pytest; implemented tests: health, hashing, audit_chain
frontend/       React app (owner Rashmi): mocks-first, built against docs/api-contract.md
data/           raw/ and private/ (gitignored), simulated/, gold/
docs/           design.md, build-plan.md, file-ownership.md, decisions/, references/
```

## How to run

```bash
cp .env.example .env
make install && make test     # backend tests
make run                      # API on :8000, GET /health
docker compose up --build     # Postgres + API
```

## How to work in this repo

- Implement **one file at a time**, following its contract header. Write or extend the matching test first, then run `make test` and `make lint`.
- When a file is done, update its row in `docs/file-ownership.md` (Owner and Status).
- **Build the vertical slice first** (rows marked ✓ in `docs/file-ownership.md`): Tonbo RHP → about 30 fields → calculations → R1–R7 → Excel and IC Note → review screen with click-to-source. Breadth comes after 15 Dec.
- Do not change thresholds, the source hierarchy or field definitions in `catalogue/` without asking. They encode the problem statement.
- Never commit secrets, `.env`, or anything in `data/private/`. The repo is private for now but may be made public for judging, so treat it as **public**.
- Previous IC notes are a format reference only. Never pass them to extractors.
- Every output built from `data/simulated/` must be labelled "Simulated data".
- Keep changes minimal and scoped to the task. Don't refactor unrelated files.
- Unknowns go in design §14 (assumptions and open questions). Don't guess silently.
- Never add Co-Authored-By or 'Generated with Claude Code' lines to commit messages or PR descriptions.
