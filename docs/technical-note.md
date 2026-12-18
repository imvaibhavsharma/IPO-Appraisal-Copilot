# Technical Note

IPO Appraisal Copilot, Team Cipher, AUreka Hackathon by AU Small Finance Bank, UC2: AI-Powered IPO Note and
Investment Working Automation. Prototype as submitted on 20 Dec 2026.

The full design is `docs/design.md`. This note is the short version: what the system does, how it is built, how it
keeps the bank's data safe, and how to run it. External models, services and libraries are listed in
`docs/disclosure.md`; measured results are in `docs/evaluation-report.md`.

## 1. What it does

The DCM desk uploads an IPO's documents: the RHP (and DRHP), price band advertisements (English and Hindi, including
scans), the anchor allocation filing, the bank's investment policy extract and its capital market exposure summary.
The system produces a cited, policy-checked **first draft** of the four required outputs:

- **IPO Working (Excel)** with live formulas, recalculated by LibreOffice and reconciled against the Python results
  cell by cell; a mismatch stops the export.
- **IC Note (Word and PDF)** in the bank's section order. Each section keeps extracted facts, system calculations and
  AI narrative apart, and every fact is cited to its document and page.
- **Exception Report (Excel and PDF)**: missing fields, conflicting values, stale market data, unsupported
  calculations and policy breaches, each with its linked records and source page.
- **Audit Trail (Excel and CSV)** with the problem statement's columns and the result of the hash chain check.

A reviewer corrects values with a reason, resolves exceptions, approves sections and approves the case. The system
never recommends: the Recommendation section stays empty for a human, and the strongest automated conclusion is
"Eligible subject to conditions".

## 2. Principles

**The LLM extracts, code computes, rules decide, a human approves.**

- The LLM never does arithmetic, never applies a threshold and never writes a number into the note. Narrative uses
  placeholders that code fills from verified fields; a sentence with any other number is blocked by a guard and
  raises an exception.
- No fact without a source: every value carries its document, PDF page, printed page label, section and position.
- The system never picks silently between sources: a disagreement beyond tolerance raises a Conflicting value
  exception for a reviewer.
- Nothing is invented: a value is Not available, Not applicable (set by a rule, never by the LLM) or Pending.
  Uncertainty gives Manual review, never Pass or Fail.
- Money is `Decimal`, parsed from the printed text; never floating point. A metric never mixes consolidated and
  standalone figures. Price-dependent metrics and checks run at both ends of the price band.
- Records are append-only: a correction is a new version, the original candidates are kept, and every action is an
  event in a hash-chained audit trail.
- Point-in-time: data published after the case's appraisal as-of time is left out.
- Every output is built from one frozen case version and stamped with its manifest hash.

## 3. Architecture

```
Upload ─► 1 Ingest ─► 2 Parse/OCR ─► 3 Classify pages ─► 4 Extract ─► 5 Validate ─► 6 Calculate ─► 7 Policy ─► 8 Generate
          checksum,     text layer,     sections of        table parser,   resolve sources,  Decimal, both    YAML rules     freeze version,
          versions,     Tesseract       the RHP            OCR, vision     conflicts,        price bands      R1-R7 and      Excel, IC Note,
          confidential- (Hindi too)                        model (Public   accounting                         limits         reports
          ity                                              pages only)     checks, as-of
                                                                                                    ▲
                                       Reviewer: corrections, exception resolutions, approvals ─────┘ (re-runs downstream only)
```

| Layer | Technology | Notes |
| --- | --- | --- |
| API | Python 3.11, FastAPI | Routers for cases, documents, fields, metrics, exceptions, policy checks, IC Note review, outputs, jobs and audit |
| Records | SQLAlchemy 2 on PostgreSQL 16 (SQLite for tests), Alembic migrations | The five required records with the problem statement's field names, plus candidates, documents, snapshots, exceptions, versions |
| Pipeline | `backend/app/pipeline/s1_ingest` … `s8_generate`, one orchestrator | Runs inline in the prototype; SQS and workers in AWS |
| Catalogue | YAML: fields, calculations, policy rules, source hierarchy, IC Note template | Rules are loaded with `yaml.safe_load` and evaluated with a fixed set of operators; never `eval` |
| LLM | One adapter, a router and providers: `local` (self-hosted open-weight model), `azure_openai` (bank's tenant), `none`, `groq` (prototype only), `mock` | Internal and Confidential documents reach only a model inside the bank; hosted APIs get Public documents only ([decision 0004](decisions/0004-llm-routing-inside-the-bank.md)) |
| Outputs | openpyxl, docxtpl, LibreOffice headless | Excel recalculated and reconciled; IC Note converted to PDF |
| Frontend | Vite, React, TypeScript, Tailwind, TanStack Query, react-pdf | Eight screens; click any number to open its source page |

**Source hierarchy.** Each field has a ranked list of acceptable document types (for example the RHP before a price
band advertisement before an aggregator page). The resolver groups readings by field, reporting basis and period,
leaves out what must not count (a superseded DRHP, a replaced document, a post-decision snapshot, a reading for
another industry), and compares the rest. Readings that agree within their printed precision resolve; readings that
disagree raise a conflict.

**Calculations.** 91 metrics are declared in `catalogue/calculations.yaml` with formula, inputs, units and the
Excel formula. The engine computes them in `Decimal`; the IPO Working writes the same formula into the cell; the
reconciliation compares the two.

**Policy.** R1 to R7 from the problem statement plus the qualitative checklist. Each test stores the rule, clause,
threshold, actual value and status. The bank's own percentages and clauses come from a private overlay, never from
the committed file. The policy version stays UNCONFIRMED until a reviewer confirms it, which caps the conclusion.

**Review.** A correction, exception resolution or approval is a new record version with a reason, by a named user,
in the audit trail. A correction re-runs only the downstream stages. A section approval is bound to the record
versions it showed: it is withdrawn when one of them, the printed text or the template changes. Case approval is
refused while any exception that must be cleared is open, the policy version is unconfirmed, a section is not
approved, or the approver made the case.

## 4. Security and confidentiality

- **Clearance.** Every document has a confidentiality level (Public, Internal, Confidential). A figure that rests on
  a document above the user's clearance shows as "Restricted (Confidential)" on every screen, in the audit trail and
  in exports; a download of a file built from such documents needs the clearance.
- **Hosted models get Public documents only.** Enforced in `llm/router.py`, not by convention. Internal and
  Confidential documents go only to a model inside the bank (self-hosted, or Azure OpenAI in the bank's tenant). With
  `LLM_PROVIDER=none` no model is called at all: extraction, calculations, rules and both output files still run,
  and the two AI narrative sections are left for the reviewer.
- **Roles.** Analyst, Reviewer, IC member, Admin and Demo viewer. Maker-checker: the person who made a case cannot
  approve it. The demo identifies users by a header; in AWS, Amazon Cognito (or the bank's identity provider) issues
  the user's token with the role.
- **Integrity.** Each audit event carries the hash of the previous one; a changed or deleted event breaks the chain,
  and `GET /cases/{id}/audit-events/verify` reports the first bad one. Uploaded files are stored by checksum and never
  changed.
- **Safe parsing.** Uploads are checked for type and size; rules are YAML with a fixed operator set; text from
  documents is passed to models as data inside marked blocks and cannot change prompts or rules.
- **Secrets.** Keys live in `.env` (never committed); the bank's data package lives in `data/private/` (gitignored)
  and is used only for the private evaluation run.

## 5. Running it

Requirements: Docker Desktop, and the public Tonbo PDFs in `data/raw/tonbo/` (they are not in git; see
`data/sources.yaml`).

```bash
cp .env.example .env
docker compose up -d --build      # PostgreSQL 16 and the API on http://localhost:8000
make demo                         # loads the Tonbo demo case once (about 8 minutes); prints its fingerprint
```

Without `make` (Windows):

```bash
docker compose run --rm -v ./data:/data:ro api sh -c "alembic upgrade head && python scripts/seed_demo.py --data /data"
```

The frontend:

```bash
cd frontend
npm install
npm run dev                       # http://localhost:5173, calls the API through the dev proxy
```

With no `frontend/.env` the screens call the live API. `VITE_USE_MOCKS=true` serves the mock data instead, with no backend.

Pick a demo user in the top bar (Demo Analyst, Demo Reviewer, Second Reviewer, IC Member). The walkthrough is in
`docs/demo-script.md`. `docker compose down -v` drops the database to start again.

Tests: `make test` (or `cd backend && pytest -q`), lint `make lint`, frontend `npm run build`.

**Reproducibility.** The demo uses the mock model provider, which replays recorded answers, so a fresh load gives
the same records every time; the loader prints a fingerprint of the fields, metrics, tests and exceptions and says
whether it matches the frozen one.

## 6. Limits of the prototype

- The self-hosted model in the prototype is a small one (`phi4-mini`) on a laptop CPU: slow (minutes per section)
  and weaker prose than a large model. The narrative guard still blocks any sentence with a number or a claim it
  cannot place on a cited page. Azure OpenAI is configuration only: no tenant was available to call.
- Jobs run inline in the API process; the SQS queue and workers are for AWS.
- OCR uses Tesseract; Amazon Textract is the AWS plan.
- The demo's bank figures, pending commitments and policy overlay are simulated and labelled so.
- The readers are tuned and measured on one RHP (Tonbo). A second RHP (APPL Containers) reads its cover, offer
  details and strengths, but not yet its restated statements, so most financial fields stay Not available and
  are raised as exceptions (evaluation-report.md §5.1). The website says so when a new case is created.

The plan to production is in `docs/roadmap.md`, and the AWS deployment and cost per IPO in `infra/aws-plan.md`.
