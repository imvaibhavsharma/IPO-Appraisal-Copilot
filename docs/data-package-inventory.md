# UC2 data package: inventory and alignment plan (14 Dec 2026, sanitised)

For the team. HackerEarth released the official UC2 package `usecase 2_IPO Working Note.zip` (kept in
`data/private/`, extracted to `data/private/usecase2/`, both gitignored). The webinar said **accuracy is the top
priority**. This document lists what is in the package, how it differs from what we built on, and what to
change. No engine code has been changed for it yet.

**Sanitised: no bank figures, no verbatim policy or package wording, no personal data.** Read Me §6: the package is Confidential unless a file is marked
public; only `02_Public_Input_Data/` is. Bank figures, internal limits and the bank's proposal are in
`data/private/usecase2/INVENTORY-CONFIDENTIAL.md` (gitignored) and cited here as `[C1]`–`[C4]`.

Page references: "PDF page index n" counts from 0, as the system does; "page n" for the policy extract is the
scan's page (1–13) with the policy's printed page in brackets.

## Summary

- **The expected IC Note and IPO Working are the answer key we have.** No `06_Answer_Key_Restricted/`, exception
  report or audit trail example is in the package. The Detailed Data Document (§8) says evaluation uses a
  **held-out unseen IPO** and **adversarial cases** (missing pages, conflicting fields, scanned table, amended
  price band, policy exception). Generality matters as much as Tonbo.
- **The expected note copies the RHP's own printed KPIs** (PAT margin, ROCE, ROE from the KPI table, PDF page
  index 148). Our engine recomputes them with different definitions and disagrees on PAT margin, ROE and ROCE.
  This is the largest accuracy gap.
- **The bank's proposal model differs from ours.** The expected working tests an application amount against
  oversubscription scenarios (expected allotment, lot-rounded) and uses that allotment for the 1% holding and the
  ₹50 crore concentration checks. We test a fixed "amount tested" against industry exposure from a simulated file.
  The real exposure file has no industry or group split.
- **The policy extract confirms R1–R5 and R7, reinterprets R6, and adds two internal limits** and a set of
  qualitative conditions. It prints **no version or date**, so the policy version stays unconfirmed and outputs
  cannot leave Draft on that basis.
- Two inputs became scans: the official English price band ad (Financial Express) and the policy extract.
- The package contains defects: broken `#REF!` formulas, a hidden sheet with personal data (excluded:
  never ingest, copy or quote), a flawed P/B, and internal contradictions on the bank's exposure
  figures ([C1]–[C4]).

## A. Files we already had

SHA-256 compared with every file in `data/raw/`, `data/simulated/` and `docs/references/`.

| Package file | Our copy | SHA-256 | Verdict and what changed |
|---|---|---|---|
| `02/Tonbo imaging India limited RHP.pdf` | `data/raw/tonbo/rhp.pdf` | `85e1fde8…` both | **Same as ours.** 554 pages. |
| `02/POSTANCHOR_PARAMETERS_TONBO.pdf` | `data/raw/tonbo/nse_post_anchor.pdf` | `57ce4638…` both | **Same as ours.** 3 pages. |
| `02/Anchor Intimation Letter.pdf` | `data/raw/tonbo/anchor_letter.pdf` | `ff254e0d…` vs `1535eb67…` | **Different bytes, same content.** Text identical on all 7 pages, embedded images identical. Ours was re-saved through PDFium on 12 Dec; theirs is the original Word export, **created 14 Oct 2026 21:04 IST, after our 09:00 as-of**. Theirs becomes the official source. |
| `02/TIIL_Price Band Ad_Jansatta_12.10.2026.pdf` | `data/raw/tonbo/price_band_ad_jansatta.pdf` | `87d56042…` vs `36f860fd…` | **Different bytes, same content.** 6 pages, same page images (hash-identical); ours re-saved through PDFium. Theirs becomes the official source. |
| `02/TIIL_Price Band Ad_FE_12.10.2026.pdf` | `data/raw/tonbo/price_band_ad_en.pdf` | `0e7e0856…` vs `94721183…` | **Different publication of the same ad.** Ours: Business Standard e-paper, vector PDF with a text layer (CorelDRAW, created 11 Oct). Theirs: **Financial Express, 12 Oct 2026, a scan** (one 1500×2383 JPEG per page, no text layer). OCR (Tesseract, offline) finds the same terms: price band, P/E 78.83×/74.89×, offer ₹8,520.92 mn net of the employee discount, 12,174,046 shares, bid 15–19 Oct. OCR reads **₹ as "%"** ("PRICE BAND: %665"). Theirs becomes the official source; the English ad is now an OCR input. |
| `02/Issue Information - NSE India.pdf` | `data/raw/tonbo/nse_issue_info.pdf` | `5c694c54…` vs `bd33ec09…` | **Different capture, same body.** Theirs: 6 pages, browser print **15 Oct 2026 12:25 PM**, status "Active", with Demand Graph/Data tabs. Ours: 3 pages, 12 Dec, "Past". Issue terms identical. Theirs becomes the official source (inside the bid window). |
| `01/01_Detailed_Problem_Statement…docx` | `docs/references/problem-statement.pdf` | different | Ours is the earlier 4-page UC2 statement; the package's is the detailed version of 27 Oct 2026. Same seven policy thresholds and the same evaluation weights (extraction ≥95%, numerical 100%, traceability 100%). The package version adds the Demonstration Scenario (§11) and the "any Mainboard or SME IPO" template requirement (§12). |

Ours, not in the package: `drhp.pdf`, `anchor_letter_scanned.pdf` (**our own test scan**, print-to-PDF of 12 Dec;
the package has no scanned anchor letter), `basis_of_allotment_ad_en_2026-10-22.pdf`, `chittorgarh_2026-12-12.pdf`,
`investorgain.pdf`, `jmfl_track_record_2026-11-15.pdf`, `nse_bid_details_2026-12-12.pdf`, and the simulated
bank files in `data/simulated/`.

## B. Every file in the package

| # | File | Type | Pages/sheets | What it is | Company | Dates | Scanned | Confidentiality |
|---|---|---|---|---|---|---|---|---|
| 1 | `01_Governance/01_Detailed_Problem_Statement_IPO_Note_and_Working.docx` | DOCX | ~4 pp | Problem statement: scope, MVP stages, controls, evaluation weights, demonstration scenario | — | 27 Oct 2026 | No | Confidential (package default; shared with participants) |
| 2 | `01_Governance/02_Detailed_Data_Document_IPO_Note_and_Working.docx` | DOCX | ~6 pp | Data dictionary (§4.1–4.5), source hierarchy, calculation standards, quality rules, benchmark split, output schema | — | 27 Oct 2026 | No | Confidential (default) |
| 3 | `01_Governance/05_Read_Me.docx` | DOCX | ~4 pp | Package guide v1.0: folder structure, permitted use, source priority, assumptions, limitations | — | 27 Oct 2026 | No | Confidential (default) |
| 4 | `02_Public_Input_Data/Anchor Intimation Letter.pdf` | PDF | 7 | Issuer's anchor allocation letter to the exchanges | Tonbo | Letter 14 Oct 2026; file created 14 Oct 21:04 IST | No (text) | Public |
| 5 | `02_Public_Input_Data/Chittorgarh, Investorg gain, NSE Link.docx` | DOCX | 1 | **Three URLs only** (Chittorgarh, InvestorGain, NSE). No snapshots | Tonbo | — | No | Public |
| 6 | `02_Public_Input_Data/Issue Information - NSE India.pdf` | PDF | 6 | NSE issue information (browser print) | Tonbo | Captured 15 Oct 2026 12:25 PM | No | Public |
| 7 | `02_Public_Input_Data/POSTANCHOR_PARAMETERS_TONBO.pdf` | PDF | 3 | NSE post-anchor security parameters | Tonbo | Created 14 Oct 2026 14:45 IST | No | Public |
| 8 | `02_Public_Input_Data/Rating Rationale.pdf` | PDF | 8 | Crisil rating rationale: **BBB+/Stable (Assigned), A2 (Assigned)** on ₹500 cr bank loan facilities | Tonbo | **Rationale dated 14 Aug 2026**; captured 16 Oct 2026 | No | Public |
| 9 | `02_Public_Input_Data/TIIL_Price Band Ad_FE_12.10.2026.pdf` | PDF | 6 | Price band ad, Financial Express | Tonbo | 12 Oct 2026 | **Yes** | Public |
| 10 | `02_Public_Input_Data/TIIL_Price Band Ad_Jansatta_12.10.2026.pdf` | PDF | 6 | Price band ad, Jansatta (Hindi masthead, English body) | Tonbo | 12 Oct 2026 | **Yes** | Public |
| 11 | `02_Public_Input_Data/Tonbo imaging India limited RHP.pdf` | PDF | 554 | Red Herring Prospectus | Tonbo | 10 Oct 2026 | No | Public |
| 12 | `03_Redacted_Internal_Data/Capital Market Exposure as on Sep 2026.pptx` | PPTX | 1 slide | Bank's capital market exposure: one aggregate row, regulatory and internal limit, utilisation % [C2] | Bank | As on 30 Sep 2026 | No (table) | Confidential |
| 13 | `03_Redacted_Internal_Data/Equity_Investments_IPO_Extract.pdf` | PDF | 13 | Investment Policy extract, policy pages 25–26, 38–43, 45–46, 56–58 [C1] | Bank | **None printed**; file created 27 Oct 2026 | **Yes** (rotated page images) | Confidential |
| 14 | `04 Expected Output/Tonbo imaging India limited.docx` | DOCX | ~8 pp | Expected IC Note ("Investment Approval Note") [C4] | Tonbo / bank | Dated **17 Oct 2026** | No | Confidential |
| 15 | `04 Expected Output/Tonbo imaging India limited.xlsx` | XLSX | 4 sheets (2 hidden) | Expected IPO Working [C3] | Tonbo / bank | — | No | Confidential |

## C. Files we did not have

### C.1 Expected IPO Working (file 15) vs `catalogue/calculations.yaml`

Sheet `IPO working`: most cells are `#REF!` (a QIB return model, cost of funds, oversubscription tables with
typed numbers). Not usable as a formula reference. Sheet `IPO Summary `: the real working. Hidden `Sheet3`:
personal data (excluded: never ingest, copy or quote). Hidden `Sheet1`: stale, from an older IPO (excluded).

Values below are computed on public data and compared with our seeded case (`make demo`, fingerprint
`5ab12be311128741`; the 14 Dec re-seed, `1e026ba563d322dc`, changed only the anchor resolution and the
narrative, not these values).

| Metric | Expected (cell, formula) | Ours | Mismatch | Kind |
|---|---|---|---|---|
| Issue size (upper) | ₹852.09222 cr: `(Fresh+OFS) − Employee discount` = 852.18322 − 0.091 (B5; discount = ₹65 × 14,000) | ₹852.18322 cr | ₹0.091 cr | **Definition**: net of employee discount (the ad also prints ₹8,520.92 mn net) |
| Issue size (lower) | ₹809.57 cr, no discount deducted (F5) | ₹809.57 cr | — | Their lower end is gross: inconsistent with their upper |
| Market cap post issue | ₹4,009.747 cr (B41 = post shares × 700) | ₹4,009.747 cr | none | — |
| EPS | ₹8.8824: `PAT FY26 (50.88 cr, rounded input) / 12 × 12 / pre-issue shares` (B20) | ₹8.88 printed diluted EPS (RHP) | 0.0024 | **Definition**: computed basic-style EPS vs printed diluted EPS |
| P/E upper / lower | 78.81 / 74.87 (B21, B22) | 78.83 / 74.89 | 0.02 | Follows from EPS. **The ad prints 78.83× / 74.89×**, as ours |
| EBITDA margin FY26/25/24/Q1 | 28.85 / 29.65 / 26.23 / (36.21)% (note) | 28.85 / 29.65 / 26.23 / −36.21% | none | — |
| PAT margin FY26/25/24/Q1 | 13.75 / 15.34 / 15.87 / (47.52)% (note) | 14.03 / 15.51 / 16.01 / −49.26% | 0.16–1.74 pp | **Definition**: theirs = PAT / **Total income** (RHP KPI table, PDF page index 148, footnote 8); ours = PAT / revenue |
| ROE FY26/25/24/Q1 | 9.75 / 20.20 / 52.72 / (3.25)% | 9.20 / 14.84 / 29.78 / −3.29% | up to 23 pp | **Definition**: theirs = PAT / **average** total equity (RHP RoNW, PDF page index 144, 408; Q1 not annualised); ours = closing |
| ROCE FY26/25/24/Q1 | 14.54 / 27.41 / 67.76 / (4.31)% | 12.04 / 20.59 / 31.31 / −3.01% | up to 36 pp | **Definition**: theirs = RHP's EBIT (IV) / capital employed (XI = equity + borrowings + … − cash − …), reconciliation at PDF page index 432; ours = (PBT + finance cost) / (net worth + borrowings) |
| Revenue FY26 display | 362.64 cr | 362.65 cr | 0.01 | **Rounding**: theirs truncates to 2 dp (also FY24 428.18 from 428.189); ours rounds half-up |
| P/B | 2.65: `Mcap / (Networth 610.84 + issue size 852.09 + expected FY27 profit 50.88)` (G26) | 7.25 (Mcap / post-issue net worth) | — | **Do not follow**: adds an offer for sale to net worth, and 610.84 has no source. Data Document §4.3 defines P/B as issue price / book value per share |
| Free float post issue | 21.25%: `offered shares / total shares` (M67) | 85.44%: `1 − promoter post / post shares` | 64 pp | **Definition**: the policy's free-float definition excludes promoter and locked-in shares [C1 p5]; theirs follows it (only offered shares are free of lock-in) |
| Promoter pre / post | 18.58% (10,642,300 / 57,282,100) / 14.56% | printed 18.57% / 14.56% | 0.01 pp pre | **Basis**: theirs computes; ours keeps the printed total (decision of 13 Dec) |
| QIB portion | 6,080,022 shares (K31) | `qib_portion_max` 6,080,023 | 1 share | **Rounding**: the actual reservation; our derived maximum is labelled a maximum |
| Anchor | 3,648,013 shares (60% of QIB) | 3,648,013, 60.00% of QIB | none | — |
| Category split | NIB 1,824,007 (NIB2 1,216,005, NIB1 608,002), Retail 4,256,017, Employee 14,000 | not computed | missing | New metrics |
| Full book | ₹595.84 cr = issue − employee − anchor (60% of 50%) | not computed | missing | New metric |
| Application / expected allotment | application (bank input) at 25/50/75/100× → expected allotment, shares, % of post-issue; lot-rounded down (ROUNDDOWN) [C3] | "amount tested" ₹15 cr, no oversubscription | model | **Definition** |
| Bank holding post allotment | expected allotment shares (lot-rounded) / post shares, vs 1% [C3] | (existing + amount tested / price) / post shares | model | **Definition** |
| Stop loss | ₹35 per share = 5% × upper price (D22) | trigger price ₹665 = 0.95 × price, both ends | presentation | Same rule; show both |
| Annualised PAT FY26 | 50.88 / 12 × 12 | — | — | Identity for a full year; Q1 not annualised (matches ours) |
| Days money blocked | 3 = refund date − close date (B14) | not computed | missing | New: allotment 22 Oct, listing 23 Oct (RHP indicative timetable) |
| Grey market premium | typed constant, no source [C3] | not available | missing | Needs an approved, timestamped InvestorGain snapshot (only a link is provided) |
| Limits and headroom | regulatory direct CME (20% of paid-up capital and reserves), internal single-IPO, total mainboard and SME limits as % of net worth [C1]; current exposure by bucket [C3] | simulated issuer/annual/industry rows | model | **New limits**, see C.3 |
| Units | crore, typed constants for bank figures | INR base units, displayed in crore | — | Units fine; bank figures need a cited source |

### C.2 Expected IC Note (file 14) vs `catalogue/ic_note_template.yaml`

| Expected note, in order | Our template | Gap |
|---|---|---|
| Memo header: Date, To (Investment Committee), From (Treasury Front Office), Subject | — | Missing |
| Executive summary table: issuer (symbol), sector/industry/date of incorporation, business, promoters, registered and corporate office, present issue details (fresh, OFS, size at upper, QIB/NIB/retail split, price band, margin money, lot), EPS & P/E, open/close dates, lead managers, underwritten by, listing, objects | Executive summary; Issue details | Restructure into the bank's table and field list |
| Promoter background (board bios) | — | Missing (policy [C1 p5–6]: composition of board; track record of promoters) |
| Background; Business overview | Company profile | Rename/split |
| Competitive strengths (RHP headings verbatim) | Strengths (AI narrative) | Theirs lists the RHP's own strength headings |
| Key business strategies | — | Missing (policy: growth prospects) |
| Limits table; current exposure summary | Policy compliance and limits | Split; bank exposure by bucket [C2], [C3] |
| Proposal: amount reserved for QIB, investment proposal, days blocked, listing date, expected oversubscription, expected allotment, expected listing premium, stop loss per share | — | Missing (policy: views on expected listing price and stop loss) |
| Investment policy guidelines table (rating, mcap, profitability, max allotment, max holding, free float, RBI defaulter list) + Deviation | Policy compliance and limits | Restructure to the bank's table and order |
| Regulatory limits table (Sec 19(2) 30%, CME 40%/20%, single/group borrower, bank/FI cross-holding) | — | Missing |
| Recommendation (a recommendation with share count, price and amount) + rationale | Recommendation (always empty) | **Principle conflict**: we never recommend. Keep empty for the human; prefill computed facts only (max application shares, lot-rounded) |
| Proposed by / Checked by / Approved by | — | Missing sign-off block |
| Annexure 1: directors; key financial numbers (equity share capital, other equity, total equity, revenue, PAT, EBITDA, margins, ROCE, ROE, incl. the Q1 stub, in ₹ crore); issued share capital pre/post; promoter and public % pre/post; post-issue P/E at both ends; peer comparison | Financial performance; Valuation and peers | Move into the Annexure layout |
| — | Key risks | **Not in the expected note**, but required by policy (risk factors of the issue) and the problem statement §8. Keep |
| — (anchor names in the rationale only) | Anchor analysis | Not a section in theirs; required by problem statement §8 ("anchor assessment"). Keep |

Defects in the expected note not to copy: the peer table's RoNW column repeats EPS for every peer; the
annexure designations contradict the bios; the "Equity Share Capital" row is shifted by one column.

### C.3 Investment Policy extract (file 13) vs R1–R7

Full clause list in [C1]. The scan prints **no version, approval date or effective date**; the PDF was
generated 27 Oct 2026. **It does not confirm a policy version, so outputs cannot leave Draft on that basis**
(Data Document §7: an uncertain policy version blocks an automated compliance conclusion). Ask the organisers for
the version or let a human confirm it at sign-off.

| Rule | Policy (scan page [policy page]) | Our rule | Verdict |
|---|---|---|---|
| R1 rating | p5 [40]: minimum long-term rating and outlook, as in the problem statement | `rating_at_least BBB-`, outlook Stable/Positive | **Confirmed.** The policy names Stable only; our Positive allowance is an interpretation to confirm. Source: rating rationale (file 8), dated 14 Aug 2026; it rates bank facilities, not the issuer as such (R1 note stays) |
| R2 mcap | p5 [40]: minimum post-issue market cap, as in the problem statement | `gte 2,000 cr`, both ends | **Confirmed** |
| R3 profitability | p5 [40]: three-year profitability, with a shorter period for tech-led companies [C1] | PAT > 0 each of 3 full years | **Changed**: add the tech-led alternative (who decides "tech-led": human). Expected note: met on three years |
| R4 free float | p5 [40]: free-float minimum as in the problem statement, with a definition that excludes promoter and locked-in shares | `1 − promoter/post` ≥ 10% | **Changed definition** (C.1) |
| R5 holding | p5 [40]: post-IPO holding cap, as in the problem statement | (existing + amount/price)/post < 1% | **Confirmed threshold; input changes** to the expected allotment |
| R6 concentration | p5 [40]: industry or group concentration cap, as in the problem statement, measured on allotment [C1] | industry/group utilisation + pending + amount ≤ ₹50 cr | **Reinterpreted**: the expected note applies it to this IPO's expected allotment (₹50 cr max allotment). The exposure file has no industry/group split. Decision needed |
| R7 stop loss | p10 [46]: stop loss for mainboard and SME IPOs, as in the problem statement | monitoring condition at 0.95 × price | **Confirmed** |
| New: internal total IPO limit | p5 [40], p9 [45]: a % of net worth (previous audited BS) for all equity IPO investments at any time [C1] | — | **Add** (limit, current exposure, headroom, application) |
| New: internal single-IPO limit | p5 [40]: a % of net worth for any single IPO [C1] | — | **Add** |
| New: regulatory equity limits | p4 [39]: single entity ≤ 10%, aggregate ≤ 20% of paid-up capital and reserves | — | **Add** (RBI rules) |
| New: SME variant | p6–7 [41–42]: a separate SME set (own limit, profitability, free float, holding and track-record thresholds) [C1] | SME skips some checks | **Add** an SME rule set |
| New: other conditions | p5 [40]: qualitative conditions (track record, legal cases, defaults, listing, conflict of interest) [C1] | — | **Add as checklist items** (Manual review with RHP evidence: litigation, defaults) |
| In note, not in extract | RBI defaulter list condition | — | Add as a reviewer-confirmed check, clause "not in extract" |
| Approval authority | p6 [41]: a named committee recommends and a named executive approves, deviations included [C1] | — | Add to the note's sign-off and the audit (Data Document §4.5) |

### C.4 Exposure summary (file 12) vs our simulated file

| | Theirs (pptx, [C2]) | Ours (`data/simulated/exposure_summary.csv`) |
|---|---|---|
| Format | PowerPoint, one slide, one table, plus a text line | CSV: as_on_date, category, name, limit_inr, utilisation_inr, clause, notes |
| Rows | One: capital market exposure (regulatory %, internal %, utilisation % of net worth) + total in crore | bank net worth, CME, annual IPO limit, issuer limit, issuer, holding, 5 industries |
| Issuer / industry / group | **None** | Yes (simulated) |
| Pending commitments | **None** | Separate ledger (simulated) |
| As on | 30 Sep 2026 | 30 Sep 2026 |

Our ingestion accepts only .xlsx/.docx Office files: **a .pptx is refused today.** The per-bucket current
exposure and the net worth used in the expected working are typed constants that appear in no input file, and
they contradict the deck ([C2], [C4], "Inconsistencies").

### C.5 Mandatory fields: Data Document §4 vs `catalogue/fields.yaml`

There is no separate mandatory list; Data Document §4.1–4.5 is the dictionary. Missing from `fields.yaml`:

| §4 field | Status |
|---|---|
| Objects of issue (4.1) | **Missing** (the expected note states the listing benefits for an OFS) |
| Pre/post-issue shares (4.1) | Pre: field; post: metric. OK |
| Contingent liabilities: amount, nature, page (4.2) | **Missing** |
| RoNW/ROE with explicit basis (4.2) | Basis must be shown (average vs closing) |
| Enterprise value with components (4.3) | Inside EV/EBITDA only; **add the EV metric** |
| Subscription data, category-wise, timestamped (4.3) | **Missing** |
| GMP / market indicator with source, timestamp, caveat (4.3) | **Missing** |
| Anchor: share of anchor book per investor; domestic institutional share; top 10; MF scheme count (4.4) | **Missing** (we have top 5 and MF/insurer/FPI/other mix) |
| Single-issuer limit, annual IPO limit, approval authority, policy reference (clause, section, page) (4.5) | Limits per C.3; approval authority missing; clause references now citable from [C1]. **No annual IPO limit exists in the extract** |
| Bank's existing holding in the issuer | Not in any package file (expected note assumes none) |

### C.6 Evaluation instructions, gold answers, scoring

- Problem statement §10: extraction 20% (≥95% of mandatory fields), numerical 20% (100% of formula-driven
  calculations), traceability 15%, policy compliance 15%, output completeness 10% (≥90% of standard note
  sections), productivity 10%, usability and auditability 10%. Same as before.
- Problem statement §11 demonstration: one extracted-table validation, one valuation calculation, one
  policy-limit check, one source conflict, one reviewer override; separate verified facts, calculations and
  reviewer judgement.
- Data Document §8: development set (this package), validation set, **held-out unseen IPO with a hidden answer
  key**, adversarial cases. Only the development set is provided.
- Data Document §7: a formula mismatch with the validated working shows the reconciliation difference and
  requires review. The expected working is that validated working.
- No field-level answer key (`07_Answer_Key`) is provided. Our gold set (`data/gold/tonbo_gold.yaml`) stays the
  field-level key; expected-output values become a second key for calculations.

## D. Design §14 assumptions

| §14 entry | Status | Evidence |
|---|---|---|
| Consolidated by default, standalone toggle | **Confirmed** | Expected note uses consolidated FY25–26, standalone FY24 as the RHP prints |
| Seven checks use problem-statement thresholds; clause references placeholders | **Changed** | Thresholds confirmed with clauses (C.3); R4 definition and R6 interpretation change; new limits |
| Exposure summary mocked with issuer, group and industry utilisation | **Changed** | Real file: one aggregate CME row, no breakdown (file 12) |
| IC Note template standard; swapped on arrival | **Changed** | C.2 |
| Snapshot staleness 24 h; conflict tolerance = rounding | **Still open** | Read Me §8 asks for a staleness warning with timestamp; no threshold given |
| No data package (12 Dec) | **Changed** | This package |
| No sample IPO Working | **Changed** | File 15 |
| LLM: Groq, Public documents only | **Confirmed** | Read Me §6: no confidential data to unapproved public AI services |
| Frontend, local database, Docker | Unaffected | — |
| Provisional calculation choices | **Changed** | PAT margin on total income; ROE on average equity; ROCE as the RHP reconciles it (PDF page index 432); EBITDA as reported **confirmed**; stubs not annualised **confirmed** |
| Configured ages (exposure 31 days, rating 365 days) | **Still open** (thresholds); rating action date now available | Rating rationale dated 14 Aug 2026 (file 8) |
| Sanity checks on issue terms | **Confirmed** | Ad and expected working: issue size ₹852.09 cr net of employee discount; our ±rounding check compares the ad's net figure |
| Accounting check inputs; check 2 sign | Unaffected | — |
| Final document set (12 Dec) | **Changed** | Package adds rating rationale, FE ad, NSE (15 Oct), policy, exposure, expected outputs; R1 source moves from RHP risk factors (PDF page index 74) to the rating rationale |
| Tables and section labels; text fields; resolver; availability | Unaffected | English ad fields now come through OCR |
| Other financial information (EBITDA, net worth, borrowings, cash from accounting ratios) | **Confirmed** | Expected EBITDA margins match ours exactly |
| Anchor allocation letter (text layer) | **Confirmed** | Official letter = ours, text layer |
| Generate stage, Excel recalculation, Docker, vision reader, OCR | Unaffected | OCR now matters more (files 9, 10, 13) |
| Printed or derived (borrowings, PAT attributable) | Unaffected | — |
| Listed peers | **Confirmed** | Expected peer table = RHP peers (its RoNW column is wrong) |
| Industry mapping (approved 13 Dec) | **Changed / likely obsolete** | No industry exposure data; R6 applied to the expected allotment |
| QIB portion (approved 13 Dec) | **Changed** | Expected uses 6,080,022; ours derives 6,080,023 |
| Exposure summary and commitment ledger reader | **Changed** | Real input is a .pptx with no rows to cite per issuer/industry |
| AI narrative (Strengths, Key risks) | **Partly changed** | Expected strengths = RHP headings verbatim; no Key risks section in theirs (policy requires risk factors) |
| Narrative dates, IP ownership, promoter cross-check (printed 18.57%), peer average | **Changed** (promoter %) | Expected computes 18.58% |
| Known limitation: scanned anchor letter categories | Unaffected | The package has no scanned anchor letter |
| Resolver row-list fix; bank figures follow industry pick | Unaffected / likely obsolete with R6 | — |
| Frozen demo case | **Changed** | Re-freeze on the official files |
| Pending commitments | **Still open** | No ledger in the package; the expected working has none |
| §14.2 Profit definition for the 3-year check | **Still open** | Policy does not define profit; the expected note uses PAT |
| §14.2 Combining bases for 3 years | **Answered in practice** | Expected treats FY24 standalone + FY25–26 consolidated as met |
| §14.2 Free float definition | **Answered** | Policy p5 [40] (definition in [C1]) |
| §14.2 Which price band end | **Partly answered** | Expected: size, mcap, allotment at upper; P/E at both |
| §14.2 Exposure summary industry/group detail | **Answered: no** | File 12 |
| §14.2 Staleness threshold | **Still open** | — |
| §14.2 Other IPOs in evaluation | **Answered: yes** | Data Document §8: held-out unseen IPO, adversarial cases |
| Appraisal as-of time (gold: 14 Oct 2026 09:00 IST) | **Changed: decide** | Expected note dated 17 Oct; NSE 15 Oct; anchor letter file created 14 Oct 21:04 IST (after 09:00). Suggest 17 Oct 2026 |

## E. Prioritised change list (biggest accuracy impact first)

Effort: S ≤ 2 h, M ≈ half a day, L ≥ 1 day. Freeze is 19 Dec morning: about 4 working days.

| # | Change | Why (accuracy) | Effort | Owner / decision |
|---|---|---|---|---|
| 1 | Read the RHP's printed KPIs (KPI table PDF page index 148/256/416; RoNW 144/408; ROCE reconciliation 432) as cited fields; align PAT margin (÷ total income), ROE (÷ average total equity) and ROCE (RHP's EBIT ÷ capital employed) to the RHP definitions; cross-check computed vs printed, conflict beyond rounding | 12 of the expected note's financial numbers; numerical accuracy (20%) | L | Vaibhav. Catalogue change: approval needed |
| 2 | Application and allotment model: application amount (reviewer input), oversubscription scenarios, expected allotment lot-rounded down; feed R5 (holding) and R6 (allotment ≤ ₹50 cr); full book and category split | R5, R6, the Proposal section; policy compliance (15%) | M | Decision: R6 reinterpretation; replace "amount tested" |
| 3 | Free float = offered shares ÷ post-issue shares | R4 value 21.25% vs our 85.44% | S | Catalogue change: approval |
| 4 | New limits: internal total IPO and single-IPO (% NW), regulatory 10%/20% of paid-up capital and reserves, CME 40%; SME rule set | Policy compliance (15%); expected Limits table | M | Bank figures conflict ([C4]): ask organisers; until then reviewer-entered, cited to the deck |
| 5 | As-of time 17 Oct 2026 (note date); re-check point-in-time for the anchor letter (created 21:04 on 14 Oct) | Rating rationale, NSE and anchor letter otherwise excluded or borderline | S | Decision |
| 6 | Switch to the official files; English ad via OCR; fix ₹ read as "%" in OCR number parsing; re-run eval_gold | Extraction accuracy (20%) on official inputs | M | Vaibhav |
| 7 | Issue size net of employee discount (₹852.09 cr) | Matches ad and expected | S | Catalogue change: approval |
| 8 | P/E and EPS basis: show both (printed diluted 8.88 → 78.83/74.89, as the ad; computed 8.8824 → 78.81/74.87, as expected); pick the primary | 2 headline numbers | S | Decision |
| 9 | Rating rationale extractor (agency, rating, outlook, action date, instrument); R1 source | R1 traceability, rating age | S–M | Vaibhav |
| 10 | Display rounding: truncate vs half-up to 2 dp | Revenue 362.64 vs 362.65 | S | Decision (recommend half-up and note it; or match theirs) |
| 11 | Promoter pre %: computed 18.58% vs printed 18.57% | 1 number | S | Decision (reverses 13 Dec) |
| 12 | IC Note template to the bank's structure (C.2), keeping Key risks and Anchor analysis | Output completeness (10%) | L | Vaibhav + Rashmi (preview) |
| 13 | Excel working: an "IPO Summary" sheet in the bank's layout (issue, category split, full book, application and allotment, policy table, limits, exposure) with live formulas | Numerical accuracy shown in Excel; reconciliation to the validated working (Data Document §7) | M–L | Vaibhav |
| 14 | Missing fields: objects of issue, contingent liabilities, EV, subscription data, GMP (snapshot only), anchor top 10 / domestic share / MF scheme count / per-investor share | Extraction accuracy on the §4 dictionary | M | Vaibhav |
| 15 | Other conditions checklist (track record, litigation, defaults, listing, conflict of interest, RBI defaulter list), approval authority | Policy compliance; note completeness | M | Decision on evidence per item |
| 16 | Ingestion: accept .pptx (read slide tables); **force non-Public for bank document types** (investment_policy, exposure_summary) and for templates/previous notes | Security control (see below) | S | Kushagra (`api/documents.py`) / Vaibhav (`s1_ingest`) |
| 17 | QIB portion: show 6,080,022 when a source prints it; our maximum stays labelled | 1 share | S | — |
| 18 | Stop loss: show ₹ per share (5% of issue price) beside the trigger price | Presentation | S | — |
| 19 | Re-freeze the demo case on the official files; new fingerprint | Demo matches judges' files | S | After 1–9 |

## Confirmations

- **`data/private/` is gitignored, including the extracted files.** `.gitignore:19` (`data/private/*`) matches
  the zip, `data/private/usecase2/` and every file in it; `git status` shows nothing new after extraction.
  Checked with `git check-ignore -v`.
- **Bank files and the router.** `llm/router.py` refuses any request to Groq or OpenAI whose confidentiality is
  not exactly "Public" (tested in `tests/test_llm.py`). The two LLM call sites are safe today: the vision reader
  sends the RHP's pages with the RHP's own label, and the narrative sends only values whose sources are Public
  documents (`narrative.placeholders`; assumptions and bank values are excluded). **But the label is whatever
  the uploader chooses:** `POST /cases/{id}/documents` accepts `confidentiality=Public` for an investment policy
  or exposure summary. The demo seed tags the simulated bank files Confidential; nothing enforces it. Change 16
  closes this. Until then, upload bank files as Confidential.
- **Personal data.** The expected working's hidden `Sheet3` holds personal data. It is excluded: never
  ingested, copied, quoted or shown.
