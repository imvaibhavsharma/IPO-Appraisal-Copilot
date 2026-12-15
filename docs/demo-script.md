# Demo script: the 5-minute walkthrough (Tonbo Imaging)

For the person presenting the prototype to the judges. Every step below has been run against the API on the
frozen demo case (dry run of 14 Dec 2026, in Docker, through the API). Timings are measured in Docker on a laptop. Where a step is not
yet within the 5 minutes, it says so and gives the fallback.

The message to land: **the LLM extracts, code computes, rules decide, a human approves**. The system never
recommends. Every number has a source a judge can click.

## Before the demo (about 10 minutes, once)

1. Start Docker Desktop. Put the Tonbo PDFs in `data/raw/tonbo/` (never in git; see `data/sources.yaml`).
2. `docker compose up -d --build`, then `make demo`. It takes six to eight minutes (371 s and 491 s measured) and
   ends with `fingerprint 1e026ba563d322dc (as expected)` and a summary of the case. A different fingerprint means an input or the code
   changed: stop and check before presenting.
3. Frontend: in `frontend/.env`, set `VITE_USE_MOCKS=false`, `VITE_API_BASE_URL=/api/v1` and
   `VITE_DEMO_USER` to the reviewer's ID below. Then `npm run dev`.
4. Keep a second browser profile (or curl) logged in as the second reviewer, for the maker-checker approval.

| Who | X-Demo-User / VITE_DEMO_USER | Role in the demo |
|---|---|---|
| Demo Analyst | `0c6b82af-bffa-5623-8c3b-831b63516abd` | uploads, runs the pipeline, generates outputs |
| Demo Reviewer | `84b8f6d4-bb07-5295-a2e3-0e00b547d0b2` | reads the anchor Info, picks the industry |
| Second Reviewer | `4a00432d-bede-511f-9f4e-c92022a58a14` | approves the IC note sections (checker) |
| IC Member | `d60e50ee-d74b-5fb7-a15c-c37a940f8b02` | not used live |
| Demo Viewer | `2681243e-4757-5543-bfab-19b1d1b1c299` | not used live |

Demo case: `403f65ed-db4b-5a28-810b-fd1c5b974c0f` (Tonbo Imaging India Ltd, offer for sale, ₹665–700, as-of
17 Oct 2026 09:00 IST (the bank's IC Note date), application (amount tested) ₹375 crore, so ₹15 crore expected allotment at 25×). All bank figures are **Simulated data**, and every output says so.

## The walkthrough

| # | Time | Beat | Screen |
|---|---|---|---|
| 1 | 0:00 | Upload and stages | new case |
| 2 | 0:40 | The seeded case | Overview |
| 3 | 1:00 | Click to source | Review workspace |
| 4 | 1:40 | Scan and text copy: Info, not a conflict | Review workspace |
| 5 | 2:10 | Industry pick, R6 both outcomes | Policy checks |
| 6 | 3:10 | Narrative guard block | IC note preview |
| 7 | 3:40 | Approve (maker-checker) | IC note preview |
| 8 | 4:10 | Excel and IC Note download | Outputs |
| 9 | 4:30 | Audit trail | Audit trail |

### 1. Upload and stages (0:00–0:40)

Create a case (`POST /cases`: issuer "Tonbo Imaging India Limited", Mainboard, as-of `2026-10-14T09:00:00+05:30`).
Upload **only the English price band ad** (`POST /cases/{id}/documents`, doc_type `price_band_ad_en`,
Public). Start the run (`POST /cases/{id}/run`, `from_stage: Extraction`). Show the stages ticking.

Measured: the upload and run finish in about 5 seconds, case In review. The ad is the same file as in the
seeded case, so it is recognised by its checksum and not stored twice: the Ingestion time shown is the first
upload's.

Say: "Each document is hashed, classified and read. A full RHP takes about 7 minutes, so the full case is
pre-loaded. This small file shows the pipeline live."

Do not upload the RHP live. It takes 7 to 10 minutes.

### 2. The seeded case (0:40–1:00)

Open the demo case. State **In review**. Conclusion: **Manual review required**. The system never writes
"Invest" or "Do not invest". The Recommendation section is empty and needs a human.

Point at the counts: 285 fields, 174 metrics, R1–R7. Open Critical: 2. These are the bank's industry
utilisation and pending commitments, which wait on the industry pick in beat 5. Open High: 2, the industry
mapping (beat 5) and the narrative guard (beat 6).

### 3. Click to source (1:00–1:40)

Review workspace → Financials → **Revenue from operations, FY26, Consolidated: ₹362.65 crore, High**.
Click it. The RHP opens at **PDF page 93 (printed page 89)**, with the figure's box highlighted.

Say: "Two independent readings agree: the table parser and the vision reader. That is why it is High.
Every value carries the document, PDF page, printed page, section and box."

Show the candidates panel: both readings, with their methods.

### 4. Scan and text copy: Info, not a conflict (1:40–2:10)

Review workspace → Anchor → **Anchor allocations: Auto-validated, High**. The anchor letter was filed twice,
as text and as a scan, both dated 14 Oct 2026. Open the note: "Info: a scan and its text-layer copy of the
same anchor_filing … carry the same figures (43 rows); the text-layer copy is used". It then lists the 11 scan
rows whose investor names or categories OCR misread.

Say: "Same document, same date, same figures in every row: the text copy is used, and the OCR misreads are
logged as Info, not hidden. If one share count or amount differed, it would be a Conflict for a human."

The demo case has no conflict left to confirm. To show one, a planted figure difference is needed (see
"What is missing", item 2).

### 5. Industry pick, R6 both outcomes (2:10–3:10)

Policy checks → **R6: industry exposure ≤ ₹50 crore: Manual review**. Policy uncertainty exception: the RHP
calls Tonbo "defence electronics", which maps to two of the bank's categories (Defence and Aerospace;
Electronics and Electrical Equipment). The system does not choose.

Pick the category on the `bank.industry_category` field (correction, with a reason), then re-run from
Extraction (about 3 minutes; 190–206 s measured). R6 reads "breaches the threshold" or "meets the threshold".

| Pick | Used | Pending | Expected allotment | After | R6 |
|---|---|---|---|---|---|
| Electronics and Electrical Equipment | ₹31 cr | ₹8 cr | ₹15 cr | ₹54 cr | **Fail** |
| Defence and Aerospace | ₹18 cr | ₹10 cr | ₹15 cr | ₹43 cr | **Pass** |

Say: "The same IPO passes or fails the bank's limit depending on a classification only a human can make.
The rule is YAML; the numbers are code; the pick is the reviewer's, and it is in the audit trail."

**Timing today:** the pick takes effect only after a re-run from Extraction, **about 3 minutes** per pick. Two
picks do not fit in 5 minutes. Until the fast path exists (see "What is missing", item 1):

- **Live:** pick Electronics and start the re-run. While it runs, narrate the rule and the table above. Then
  show R6 Fail.
- **The Pass outcome:** show it from a screenshot captured in rehearsal (pick Defence, re-run), or from the
  field history and audit trail, which keep both picks.

### 6. Narrative guard block (3:10–3:40)

IC note preview → **Competitive strengths**. The AI wrote the narrative with placeholders (`{{P42}}`). Code filled the
numbers from verified fields. One sentence was **blocked and not printed**:

> "…sub‑5 µrad multi‑axis gimbal stabilization." — unverified number 5 (numbers come only from placeholders)

Show the High **Narrative guard** exception. Say: "The LLM never writes a number. A number that does not come
from a verified field is blocked, not printed."

The first draft already has the narrative (Competitive strengths: 4 sentences printed, 1 blocked; Key risks: 5 printed),
so this beat does not depend on beat 5.

### 7. Approve, maker-checker (3:40–4:10)

As the **Second Reviewer**, approve the IC note sections. The analyst (maker) cannot approve their own work.
Each approval records the exact record versions approved.

Say: "Approval is per section and by a different person. The Recommendation stays empty for the committee."

### 8. Excel and IC Note download (4:10–4:30)

As the analyst, generate outputs (`POST /cases/{id}/outputs`, about 20 seconds). Download:

- **IPO Working (Excel)**: live formulas, recalculated by LibreOffice and reconciled against Python cell by
  cell.
- **IC Note (Word and PDF)**.

Both are stamped **"First draft · Simulated data"** with the case version and manifest hash. They stay Draft
while blocking exceptions are open.

### 9. Audit trail (4:30–5:00)

Audit trail → every action, by whom, before and after: the field resolutions (with the anchor Info), the industry pick, the
approvals, the generation. Click **Verify**: the hash chain checks out (about 510 events after this walkthrough). Export CSV.

Say: "Append-only. A correction is a new version; the original reading is kept. Change one byte of history
and the chain breaks."

## If something goes wrong

- **The case is missing or the fingerprint differs:** `docker compose down -v`, then `make demo` again.
- **A re-run fails:** the case shows Failed with the reason. Show the Exceptions page, then reload from scratch
  after the demo.
- **Frontend not reachable:** run the same steps with curl against `http://localhost:8000/api/v1`, with the
  `X-Demo-User` header. Every step above has been run that way.

## What is missing for this flow (14 Dec 2026)

1. **Industry pick needs a 3-minute re-run.** The bank files are re-read only in a re-run from Extraction.
   Fix: when `bank.industry_category` is corrected, re-read the bank files and re-resolve, then run stages 6–8
   (seconds). The fix goes in the corrections path (`api/fields.py`, Kushagra).
2. **No conflict in the demo case.** Since the scan and text rule (14 Dec), the two anchor copies agree on
   every figure, so nothing is left for a reviewer to confirm. Option: an adversarial case with a planted figure
   difference (for example an amended price band ad), filed live in beat 1 or as a second seeded case.
3. **Frontend against the real API.** The pages exist (Overview, Review workspace, Policy checks, Exceptions,
   IC note preview, Audit trail). There is no upload page and no outputs page yet. Running with
   `VITE_USE_MOCKS=false` against this case is not yet verified (Rashmi).
4. **Approve does not finish the case.** Approving every section leaves the case In review and the outputs
   Draft. This is by design while blocking exceptions are open and the bank's policy version is unconfirmed.
   Say so in the demo; it is the safe behaviour.
