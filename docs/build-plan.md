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

## Rules for the week

- Slice first: no file outside the ✓ rows of `file-ownership.md` before 15 Dec.
- Every finished step ends with `make test` and `make lint` green, a commit, a merge into `main` and a push, so `main` always works.
- Anything uncertain becomes an assumption in design §14, not a silent guess.
