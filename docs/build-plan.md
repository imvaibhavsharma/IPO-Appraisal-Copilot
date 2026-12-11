# Build plan · prototype phase (12 to 20 Dec 2026)

Goal: a working **vertical slice by 15 Dec**, then breadth, then polish. Feature freeze on the morning of 19 Dec.

| Day | Focus | Done when |
| --- | --- | --- |
| Fri 12 Dec | Repo pushed; env runs; DB models + first migration; download the Tonbo RHP into `data/raw/tonbo/`; send the infra request to support (if needed) | `make test` green; tables created; RHP on disk |
| Sat 13 Dec | Ingest service, text layer, page labels, table extraction, rule-based classifier | Every RHP page has a printed label and a section |
| Sun 14 Dec | Table reader + text fields for ~30 slice fields; normalise; resolver; availability; gold set confirmed with RHP pages | Slice fields extracted with page + box; gold accuracy reported |
| Mon 15 Dec | Calculations (both bands), policy R1–R7 + conclusion, freeze, Excel working, IC Note | **Vertical slice runs end to end on Tonbo** |
| Tue 16 Dec | Frontend port from Lovable; review workspace with PDF.js click-to-source and basis toggle; correction loop | Correct a value → dependents update, audit event logged |
| Wed 17 Dec | Vision reader (second method), OCR for the price band ads, exception report, confidence bands, audit export | Conflict and stale-data demos work |
| Thu 18 Dec | Excel recalculation + reconciliation, narrative guard, scenario tests, Docker Compose, AWS plan + cost per IPO | Accuracy scoreboard filled in |
| Fri 19 Dec | **Feature freeze (morning).** Bug fixes, README, demo data, recording | Demo recorded on pre-processed case |
| Sat 20 Dec | Submit | Submitted |

## Rules for the week

- Slice first: no file outside the ✓ rows of `file-ownership.md` before 15 Dec.
- Every day ends with `make test` green and a push.
- Anything uncertain becomes an assumption in design §14, not a silent guess.
