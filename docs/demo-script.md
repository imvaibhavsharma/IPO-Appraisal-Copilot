# Demo script: the 5-minute walkthrough (Tonbo Imaging)

For the person presenting the prototype to the judges. Every step below has been run against the API on the
frozen demo case (re-frozen on 15 Dec 2026, in Docker, through the API). Timings are measured in Docker on a laptop. Where a step is not
yet within the 5 minutes, it says so and gives the fallback.

The message to land: **the LLM extracts, code computes, rules decide, a human approves**. The system never
recommends. Every number has a source a judge can click.

## Before the demo (about 10 minutes, once)

1. Start Docker Desktop. Put the Tonbo PDFs in `data/raw/tonbo/` (never in git; see `data/sources.yaml`).
2. `docker compose up -d --build`, then `make demo`. It takes nine to twelve minutes on PostgreSQL and ends with
   `fingerprint 4931351903f2fd45 (as expected)` and a summary of the case (SQLite gives the same fingerprint). A
   different fingerprint means an input or the code changed: stop and check before presenting.
3. Frontend: `cd frontend && npm install && npm run dev`. With no `frontend/.env` it calls the live API. The sign-in
   page lists the four demo roles: click one. Switch or sign out later from the top bar (or set `VITE_DEMO_USER` to an
   ID below).
4. Keep a second browser profile (or curl) logged in as the second reviewer, for the maker-checker approval.

| Who | X-Demo-User / VITE_DEMO_USER | Role in the demo |
|---|---|---|
| Demo Analyst | `0c6b82af-bffa-5623-8c3b-831b63516abd` | uploads, runs the pipeline, generates outputs |
| Demo Reviewer | `84b8f6d4-bb07-5295-a2e3-0e00b547d0b2` | resolves the P/E conflict, picks the industry, confirms the policy version |
| Second Reviewer | `4a00432d-bede-511f-9f4e-c92022a58a14` | approves the IC note sections (checker) |
| IC Member | `d60e50ee-d74b-5fb7-a15c-c37a940f8b02` | not used live |
| Demo Viewer | `2681243e-4757-5543-bfab-19b1d1b1c299` | not used live |

Demo case: `403f65ed-db4b-5a28-810b-fd1c5b974c0f` (Tonbo Imaging India Ltd, offer for sale, ₹665–700, as-of
17 Oct 2026 09:00 IST (the bank's IC Note date), application (amount tested) ₹375 crore, so ₹15 crore expected allotment at 25×). All bank figures are **Simulated data**, and every output says so.

## The walkthrough

The five moments the judges asked for are marked **[required]**.

| # | Time | Beat | Screen |
|---|---|---|---|
| 1 | 0:00 | The seeded case | Overview |
| 2 | 0:30 | Table validation and click to source **[required]** | Review workspace |
| 3 | 1:20 | Valuation calculation at both price-band ends **[required]** | Metrics |
| 4 | 1:50 | Source conflict: printed against computed P/E **[required]** | Exceptions |
| 5 | 2:30 | Policy-limit check: industry pick, R6 **[required]** | Policy checks |
| 6 | 3:20 | Reviewer override: confirm the policy version **[required]** | Policy checks |
| 7 | 3:50 | Narrative guard block | IC note preview |
| 8 | 4:10 | Approve (maker-checker), outputs, audit trail | IC note preview, Outputs, Audit trail |

### 1. The seeded case (0:00–0:30)

Open the app: the case list. Click **Tonbo Imaging India Ltd**. State **In review**. Conclusion: **Manual review required**. The system never writes
"Invest" or "Do not invest". The Recommendation section is empty and needs a human.

Point at the counts: 340 fields, 229 metrics, R1–R7 and the policy's qualitative checks. Open Critical: 2, the
bank's industry utilisation and pending commitments, which wait on the industry pick (beat 5). Open High: 4,
the two P/E conflicts (beat 4), the industry mapping (beat 5) and the narrative guard (beat 7).

Say: "A full RHP takes about nine minutes, so this case is pre-loaded. Each document is hashed, classified and
read; the stages are on this page."

### 2. Table validation and click to source (0:30–1:20) [required]

Review workspace → Financials → **Revenue from operations, FY26, Consolidated: ₹362.65 crore, High,
Auto-validated**. Click it. The RHP opens at **PDF page index 93 (printed page 89)**, with the figure's box
highlighted.

Show the candidates panel: two independent readings, the table parser on the text layer and the vision reader
on the page image, agree. Say: "That is why it is High. Every value carries the document, PDF page, printed
page, section and box. The statements are also checked against themselves: total assets = equity + liabilities,
income to PBT, PBT to PAT. A failed check is a High exception, never a silent fix."

If there is time: Anchor → **Anchor allocations: Auto-validated**. The anchor letter was filed as text and as a
scan. Same figures in all 43 rows, so the text copy is used and the scan's OCR misreads are logged as Info.

### 3. Valuation calculation at both price-band ends (1:20–1:50) [required]

Metrics → **P/E, FY26, Consolidated: 74.87 at ₹665, 78.81 at ₹700**. Open it: formula "Price / EPS (latest
full-year PAT / post-issue shares)", the inputs with their sources, and the Excel cell that recomputes it.

Say: "The LLM never does arithmetic. Code computes every metric at both ends of the price band from verified
inputs, as Decimal. The Excel working has the same formula live, and LibreOffice's recalculation is
reconciled against Python, cell by cell, before export."

### 4. Source conflict: printed against computed P/E (1:50–2:30) [required]

Exceptions → **Conflicting value, High: P/E at the upper band: computed 78.81 against printed 78.83** (and
74.87 against 74.89 at the lower band). The price band ad prints P/E on diluted EPS; the bank's method divides
full-year PAT by post-issue shares.

Say: "Two sources disagree beyond tolerance, so the system does not pick. A reviewer does, with a reason, and
the choice is audited." As the **Demo Reviewer**, click **Use the computed value** with a reason (for example
"bank method: computed P/E used; printed P/E kept as the cited reference"). Choosing the printed value is refused:
the outputs use the bank's method. Resolve both band ends.

### 5. Policy-limit check: industry pick, R6 (2:30–3:20) [required]

Policy checks → R1–R5 **Pass at both price-band ends**; **R6: industry exposure ≤ ₹50 crore: Manual review**.
Policy uncertainty exception: the RHP calls Tonbo "defence electronics", which maps to two of the bank's
categories (Defence and Aerospace; Electronics and Electrical Equipment). The system does not choose.

| Pick | Used | Pending | Expected allotment | After | R6 |
|---|---|---|---|---|---|
| Electronics and Electrical Equipment | ₹31 cr | ₹8 cr | ₹15 cr | ₹54 cr | **Fail** |
| Defence and Aerospace | ₹18 cr | ₹10 cr | ₹15 cr | ₹43 cr | **Pass** |

Say: "The same IPO passes or fails the bank's limit depending on a classification only a human can make. The
rule is YAML; the numbers are code; the pick is the reviewer's, and it is in the audit trail."

Below the rules, the **Limits** and **Regulatory limits** tables: each limit, the current exposure, pending
commitments, the amount tested (the expected allotment, ₹15 crore) and the headroom, dated from the exposure
summary (30 Sep 2026). Six are **Conditional** (headroom is indicative on a dated snapshot); the binding one is
**Single IPO (internal): ₹55.5 crore limit, ₹40.5 crore headroom**. Single and group borrower stay **Manual
review**: the simulated summary has no borrower exposure, and the system does not assume zero.

**Timing:** a pick takes effect after a re-run from Extraction, about 6 minutes (357 s measured). For a recording,
make the pick before and show its audit event. Live: pick Electronics (a correction on `bank.industry_category`,
with a reason), start the re-run, go on to beats 6 and 7, then come back to R6 Fail. Show the Pass outcome from a
screenshot taken in rehearsal.

### 6. Reviewer override: confirm the policy version (3:20–3:50) [required]

Policy checks → banner: **policy version UNCONFIRMED**. The bank's policy extract does not state its version
with certainty, so the automated conclusion is capped at Manual review.

As the **Demo Reviewer**: **Confirm policy version** (`POST /cases/{id}/policy-version/confirm`) with a version
label, an effective date and a reason. The cap is lifted, and only that cap: the other open items still hold
the conclusion. Show that the analyst (the maker) is refused, and that the confirmation is in the audit trail
with the rule-set fingerprint it applies to. A changed rule set needs a new confirmation.

Say: "A human overrides, never silently: who, when, why, and on exactly which rules."

### 7. Narrative guard block (3:50–4:10)

IC note preview → **Competitive strengths**. The AI wrote the narrative from Public RHP passages with
placeholders (`{{P46}}`); code filled the numbers from verified fields. One sentence was **blocked and not
printed**:

> "…sub‑5 µrad multi‑axis gimbal stabilization." — unverified number 5 (numbers come only from placeholders)

Show the High **Narrative guard** exception. Say: "The LLM never writes a number into the note."

### 8. Approve, outputs, audit trail (4:10–5:00)

Before recording, as the Demo Reviewer: resolve the High **Narrative guard** exception (the sentence stays left
out) once beat 7 is shown, confirm the policy version (beat 6), then generate outputs and approve all but one or
two IC note sections as the Second Reviewer. Every section is approved one by one: there is no "approve all".

- As the **Second Reviewer**, approve the last IC note sections. The analyst cannot approve their own work. Each
  approval records the record versions approved.
- As the **Second Reviewer**, on the IC note screen, **Approve case** (`POST /cases/{id}/approve`). It is refused with the list of what
  blocks it while an exception that must be cleared is open, outputs are older than the records, the policy
  version is unconfirmed or a section is not approved. With all four cleared, the case is **Approved** (measured
  in rehearsal). The Recommendation stays empty for the IC: the system never decides.
- As the analyst, regenerate outputs (`POST /cases/{id}/outputs`, about 25 seconds): a new frozen version.
  Download the **IPO Working (Excel)**, live formulas reconciled against Python, and the **IC Note (Word and
  PDF)**. Both are stamped **"First draft · Simulated data"** with the case version and manifest hash, and stay
  Draft while blocking exceptions are open. The Excel's **Version changes** sheet shows what the DRHP printed
  differently: the offer for sale fell from 18,085,246 shares (DRHP cover) to 12,174,046 (RHP cover), and the
  objects wording changed; 66 other DRHP readings agree with the RHP. The DRHP is never used for a value.
- Audit trail → every action, by whom, before and after: the conflict resolution, the industry pick, the policy
  confirmation, the approval. Click **Verify**: the hash chain checks out (439 events after the load). Export CSV.
  The **Exception Report** and **Audit Trail** are listed and downloaded with the Excel and IC Note.

Say: "Append-only. A correction is a new version; the original reading is kept. Change one byte of history and
the chain breaks."

## If something goes wrong

- **The case is missing or the fingerprint differs:** `docker compose down -v`, then `make demo` again.
- **A re-run fails:** the case shows Failed with the reason. Show the Exceptions page, then reload from scratch
  after the demo.
- **Frontend not reachable:** run the same steps with curl against `http://localhost:8000/api/v1`, with the
  `X-Demo-User` header.

## What is missing for this flow (16 Dec 2026)

1. **Industry pick needs a 6-minute re-run.** The bank files are re-read only in a re-run from Extraction.
   Make the pick before recording.
