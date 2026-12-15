# Build plan · prototype phase (12 to 20 Dec 2026)

Goal: a working **vertical slice by Tue 15 Dec**, then breadth, then polish. Feature freeze on the morning of Sat 19 Dec.

Context (decided 12 Dec): no bank data package (bank files are simulated in `data/simulated/`), no sample IPO Working
(metric definitions stay provisional), LLM through Groq for Public documents only
([decision 0002](decisions/0002-groq-llm-for-prototype.md)), new frontend built from scratch
([decision 0003](decisions/0003-new-frontend.md)).

| Day | Focus | Done when |
| --- | --- | --- |
| Sat 12 Dec | DB models for the five required records + supporting records, `core/db.py`, first Alembic migration; docs updated for the decisions above; Tonbo RHP into `data/raw/tonbo/rhp.pdf` | `make test` green; migration matches the models |
| Sun 13 Dec | Simulated bank files (`data/simulated/`); deterministic core: `normalise`, calculation registry + financial and issue/valuation metrics at both bands, policy loader, evaluator, rating scale, limits, conclusion | Every metric and R1–R7 tested with Tonbo numbers |
| Mon 14 Dec | Ingest service, storage, text layer, page labels, tables, rule-based classifier; table reader + text fields for ~30 slice fields; resolver, availability, sanity checks; gold set confirmed with RHP pages | Slice fields extracted from the real RHP with page + box; gold accuracy reported |
| Tue 15 Dec | Freeze, Excel working, IC Note, orchestrator; Groq provider + router + cache behind `llm/adapter.py` | **Vertical slice runs end to end on Tonbo** |
| Wed 16 Dec | API routers; new frontend (Vite + React + TS + Tailwind + shadcn/ui + TanStack Query + react-pdf): review workspace with click-to-source and basis toggle, case overview | Correct a value → dependents update, audit event logged |
| Thu 17 Dec | Vision reader (second method, Groq vision), OCR for the price band ads, exception report, confidence bands, audit export; policy checks + exceptions screens | Conflict and stale-data demos work |
| Fri 18 Dec | Excel recalculation + reconciliation, narrative guard, scenario tests, IC Note preview + audit trail screens, Docker Compose, AWS plan + cost per IPO | Accuracy scoreboard filled in |
| Sat 19 Dec | **Feature freeze (morning).** Bug fixes, README, demo data, recording | Demo recorded on pre-processed case |
| Sun 20 Dec | Submit | Submitted |

## Data package alignment (from 14 Dec, decisions of 14 Dec)

The official UC2 package arrived on 14 Dec (`data/private/`, Confidential; sanitised inventory in
[data-package-inventory.md](data-package-inventory.md)). Work goes in order of accuracy impact. After each step:
`make test`, `make lint`, and eval_gold reported against the rubric (extraction, numerical, traceability, policy,
completeness). The specification is the expected working's "IPO Summary" sheet and the expected IC Note; the other
sheets are excluded (one holds personal data, one is stale, one is broken).

| Step | Change | Done when |
| --- | --- | --- |
| A0 | Gold set rebuilt from "IPO Summary" and the expected IC Note (kept in `data/private/`, never committed); eval_gold scores field, calculation and policy keys | Baseline reported |
| A1 | As-of 17 Oct 2026; official package files as sources (FE ad by OCR, NSE 15 Oct, rating rationale, official anchor letter) | eval_gold on the official files |
| A2 | Calculation definitions as the working (EPS on post-issue shares with the printed P/E as a cited reference and a source conflict, PAT margin on total income, ROE and ROCE as printed, free float on offered shares, computed promoter %, issue size net of employee discount); rounding and `definition_source` per metric | Numerical key matches |
| A3 | Application and allotment model: application (reviewer input), scenarios 25/50/75/100×, lot-rounded allotment, full book, category split, stop loss per share, GMP (reviewer input with source and caveat); R5 and R6 on the expected allotment | Proposal parameters match |
| A4 | Policy: R3 with the tech-led parameter, board-type rule sets (Mainboard, SME), the extract's other limits with cited bank inputs, qualitative conditions as Manual review items with RHP evidence; bank document types forced non-Public | Policy key matches |
| A5 | Bank-data inconsistencies as exceptions, and `docs/bank-data-inconsistencies.md` (sanitised) | Each raised and listed |
| A6 | IC Note in the expected note's order plus the policy's required contents; verified facts, calculations and reviewer judgement visibly separate; Recommendation prefilled with computed parameters only; Excel "IPO Summary" sheet | Completeness ≥ 90% of sections |
| A7 | Demo re-frozen on the official files: table validation, valuation calculation, policy-limit check, source conflict (P/E), reviewer override | New fingerprint |

Submission deliverables (besides the code and the demo):

- **Evaluation Report**: accuracy per rubric line, latency per stage, completeness, failure cases.
- **Technical Note**: architecture, dependencies, security, run steps.
- **Sample Exception Report and Audit Trail** from the frozen demo case.
- **Productionisation roadmap.**
- **Disclosure** of every external model, API and library (Groq and its models included).

## Work split from 15 Dec (Vaibhav and Kushagra)

Rashmi has no new work for now; the frontend stays as merged in PR #2. Kushagra's items need no file from
`data/private/`: tests use synthetic values or `data/simulated/`. Each item: branch `feat/<item>`, test first,
`make test` and `make lint` green, fast-forward into `main`, update the row in `file-ownership.md`.

**Kushagra** (API, outputs, tests, deliverable documents)

| # | Item | Files | Done when |
| --- | --- | --- | --- |
| K1 | Exception Report: exceptions grouped by type and severity, each row with its linked records and source page (document, page label, PDF page); built from the frozen case version and stamped with its manifest hash; listed by `GET /outputs` as kind "Exception Report" | `s8_generate/exception_report.py`, `api/outputs.py`, `tests/test_exception_report.py` | Every row links to a source page; xlsx (and pdf through LibreOffice) downloads from the API |
| K2 | Audit Trail export: move the CSV logic out of `api/audit.py` into `audit_export.py` with the problem statement's columns; also produced with the outputs as kind "Audit Trail" (xlsx) with the chain verification result | `s8_generate/audit_export.py`, `api/audit.py`, `api/outputs.py` | Export equals the event list; a tampered event shows as a broken chain |
| K3 | Case approval (maker-checker): `POST /cases/{id}/approve` refused while a blocking exception is open or a section is not approved; the maker cannot approve; audited; contract row added. Finish `deps.py` (row 3) | `api/review.py`, `api/deps.py`, `docs/api-contract.md` | Contract tests pass |
| K4 | **Done 16 Dec (Vaibhav).** Snapshot staleness: flag stale and post-decision snapshots against the appraisal as-of time; post-decision data excluded | `s5_validate/snapshots.py` | Tests from design §13.1 for stale and post-decision data |
| K5 | Scenario and resilience tests (design §13.1, §13.3) on synthetic data: conflict beyond tolerance, mixed basis, missing field, corrupt/duplicate upload, LLM failure falls back to Manual review, re-run idempotency | `tests/test_scenarios.py`, `tests/test_resilience.py` | Each scenario in §13.1/§13.3 has a test or a note why not |
| K6 | Remove `frontend/public/local/rhp.pdf` (the RHP stays Confidential; the viewer loads `/documents/{id}/file` in API mode); run the frontend against the real API (`VITE_USE_MOCKS=false`) and fix API-side contract mismatches | `frontend/public/local/`, `api/*` | Every screen loads from the API with no console error |
| K7 | **Done 16 Dec (Vaibhav).** Docker Compose with Postgres runs the seed and the API; Alembic migration matches the models; README run steps | `docker-compose.yml`, `README.md`, `alembic/` | Fresh clone to running demo with the README only |
| K8 | **Done 16 Dec (Vaibhav):** `docs/technical-note.md`, `docs/disclosure.md`, `docs/roadmap.md`, `infra/aws-plan.md`. Deliverable documents: Technical Note (architecture, dependencies, security, run steps), Disclosure of every external model, API and library (Groq and its models included, versions from the lock files), Productionisation roadmap, AWS plan with cost per IPO | `docs/technical-note.md`, `docs/disclosure.md`, `docs/roadmap.md`, `infra/aws-plan.md` | Reviewed by Vaibhav |

**Vaibhav** (pipeline, bank data, evaluation, demo)

| # | Item | Done when |
| --- | --- | --- |
| V1 | Completeness ≥ 90%: current exposure summary (equivalent industry categories shown, group fields Not applicable by rule when the issuer has no group), GMP as a reviewer input with source and caveat | eval_gold completeness ≥ 21/23 · **done 15 Dec** (21/23, 91%) |
| V2 | Orchestrator: downstream re-run after a correction (dependents update) | Correct a value → metrics, checks and note update, audited · **done** (`api/writes.rerun_downstream`) |
| V3 | A7: demo re-frozen on the official files; narrative fixtures re-recorded (Public documents only); seed fingerprint; `demo-script.md` | New fingerprint, demo runs offline · **done 15 Dec** (`47791532f2be31a7`) |
| V4 | Evaluation Report (accuracy per rubric line, latency per stage, completeness, failure cases) and the sample Exception Report and Audit Trail from the frozen demo case (uses K1, K2) | In `docs/` · report **drafted 15 Dec** (`docs/evaluation-report.md`); samples wait for K1, K2 |
| V5 | Review of K1–K8 and the final merge before the feature freeze (19 Dec morning) | Frozen |

Order: K1, K2 and K3 first (the demo and V4 need them), then K6, K7, K5, K4, K8.

## Rules for the week

- Slice first: no file outside the ✓ rows of `file-ownership.md` before 15 Dec.
- Every finished step ends with `make test` and `make lint` green, a commit, a merge into `main` and a push, so `main` always works.
- Anything uncertain becomes an assumption in design §14, not a silent guess.
