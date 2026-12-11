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

## Rules for the week

- Slice first: no file outside the ✓ rows of `file-ownership.md` before 15 Dec.
- Every finished step ends with `make test` and `make lint` green, a commit, a merge into `main` and a push, so `main` always works.
- Anything uncertain becomes an assumption in design §14, not a silent guess.
