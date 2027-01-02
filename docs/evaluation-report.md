# Evaluation Report · IPO Appraisal Copilot (prototype)

Team Cipher · AUreka Hackathon, UC2 · measured 15 Dec 2026 on commit `64aae2a`; run A repeated on 16 Dec 2026 with a
model inside the bank for the narrative (§5, row 1) · reference case: Tonbo Imaging India Ltd

This report measures the prototype against each line of the problem statement's scoring rubric, with the
method behind every number. It reports counts and percentages only. The bank's data package and its expected
IPO Working and IC Note are Confidential: they stay in `data/private/` and no figure from them appears here.

## 1. What was measured

| Run | Inputs | Scored against | Reproducible by |
| --- | --- | --- | --- |
| **A. Bank package** | The official input package for Tonbo (RHP, the English and Jansatta price band ads as scans, anchor intimation letter, two NSE filings, rating rationale), all filed as Confidential, and the bank's exposure summary and commitment ledger | The bank's expected IPO Working and IC Note, entered value by value as an answer key (`eval_gold.py --expected`) | Team only (the package is Confidential) |
| **B. Public demo** | The Public Tonbo documents in `data/raw/` (RHP, DRHP, English and Jansatta price band ads, the anchor letter and a scanned copy of it) and the bank files in `data/simulated/`, labelled Simulated data | The team's hand-labelled gold set `data/gold/tonbo_gold.yaml`: 31 values, each confirmed against the RHP with page and box | Anyone: `make demo` (seed fingerprint `1928a73c7e116b93`) |

Both runs use the same code and the same Docker image: SQLite, the `mock` LLM provider replaying recorded
answers (no network during the run), LibreOffice headless to recalculate the workbook, Tesseract for scanned
pages. They ran on a developer laptop (Windows 11, Docker Desktop); a cloud deployment will give different
absolute timings.

## 2. Score per rubric line (run A, bank package)

| Rubric line | Weight | Target | Result | How it is measured |
| --- | --- | --- | --- | --- |
| Extraction accuracy | 20% | ≥ 95% of mandatory fields | **49 / 49 (100%)** | Each field the bank's working states (issuer, offer, dates, anchor, shareholding, rating, directors, restated financials by basis and period) compared after converting to the key's unit and rounding. 1 entry excluded: the key gives no value for it. |
| Numerical accuracy | 20% | 100% | **59 / 59 (100%)** | Each calculation in the bank's working (issue size, market cap and valuation multiples at both band ends, EPS, growth, margins, returns, limits) compared with the Python engine. The workbook is also recalculated in LibreOffice and every formula cell reconciled with Python: 222 / 222 cells match. 2 entries not scored: one where the bank's working is internally inconsistent (inconsistency 9 in `docs/bank-data-inconsistencies.md`, listed for the reviewer) and one the key leaves empty. |
| Source traceability | 15% | 100% of material facts | **108 / 108 (100%)** | Every correct value carries a citation (document, PDF page, printed page label, section, box), or, for a calculation, its traced inputs do. |
| Policy compliance | 15% | Every limit tested | **17 / 17 (100%)** | Rules R1–R7, the RBI defaulter check, the deviation status and 8 regulatory and internal limits: status and value compared with the bank's. |
| Output completeness | 10% | ≥ 90% of note sections | **20 / 22 (91%)** | A section counts only if it is present and prints no gap: no "Not available" line, no pending bank input, no missing narrative. Measured on 18 Dec in the desk's own note layout (§2.1): Key risks has no narrative in this run (§5, row 1), and Annexure 1 lists the RoNW the RHP's peer table prints as NA for 4 of 5 peers. The strengths are now the RHP's own headings, cited, so that section no longer depends on a model. |
| Productivity | 10% | ≥ 60% less first-draft time | **Not yet measured** | Method in §6. The system's own time is measured; the manual baseline is not, and is not estimated here. |
| Usability and audit | 10% | Correct, approve, regenerate, history | **Walkthrough scripted** | `docs/demo-script.md`, and the API tests listed in §7. |

Public gold set (31 values, run A): 30 / 31 resolved and correct (97%), 27 / 30 cited on the gold page and box
(90%). The 3 values not counted as cited are the price band and lot size: run A reads them from the package's
copy of the price band ad, which is a different file from the one the gold set cites. The value is the same.
The missing value is the issuer-reported revenue growth (§5).

## 3. Latency per stage

Wall-clock seconds recorded by the orchestrator for each stage (`timings` in the job result, printed by the demo
loader). Run A, one full run from upload to outputs, 296 s end to end:

| Stage | What runs | Seconds |
| --- | --- | ---: |
| 2 Parse | Text layer with word boxes and printed page labels for every page; OCR (English and Hindi) of scanned pages, including both price band ads | 165.5 |
| 3 Classify | Each page labelled with its RHP section by rules (table of contents, headings) | 1.4 |
| 4 Extract | Text fields, method A tables (restated financials, KPIs), anchor rows, peers, board, promoter rows | 116.5 |
| 4 Vision | Method B on the pages method A read (vision model through the LLM adapter) | 3.3 |
| 4 Bank files | Exposure summary and commitment ledger | 0.1 |
| 5 Validate | Source resolution and conflicts, accounting checks, confidence bands, availability | 0.9 |
| 6 Calculate | 229 metrics, price-dependent ones at both band ends | 0.2 |
| 7 Policy | R1–R7, the checklist and the bank's limits | 0.1 |
| 8 Freeze | Case version and manifest hash | 0.3 |
| 8 Excel | IPO Working built, recalculated in LibreOffice, reconciled with Python | 2.3 |
| 8 Narrative | AI narrative sections (no call in run A, see §5) | 0.0 |
| 8 IC Note | Word note from the frozen version, then PDF through LibreOffice | 1.5 |
| 8 Store | Write-once output storage | 0.1 |
| | Uploads, API and state changes (not in a stage) | about 4 |

A regeneration after a reviewer input re-runs stages 6–8 only: **2.7 s**.

With the `local` model on the laptop's CPU (16 Dec), stage 8 Narrative takes minutes, not seconds: a ~4,000-token
prompt is read in about 90 s, then the answer is written at about 3 tokens a second. Strengths took about 4 minutes;
each Key risks attempt about 6 minutes, twice per generation (the adapter retries an invalid answer once). Its answers are
cached, so a regeneration that changes no narrative input does not call the model again; an answer that failed
the schema is not cached and is tried again.

Parsing and extraction take 97% of the time, and almost all of it is the RHP. They run once per document; a
correction never repeats them.

Run B (Public demo), 386 s end to end. The stages are the same, with these differences:

| Stage | Seconds | Why it differs from run A |
| --- | ---: | --- |
| 2 Parse | 134.0 | Different scans: the Jansatta ad and a scanned copy of the anchor letter (the English ad has a text layer) |
| 3 Classify | 2.8 | The DRHP is a second full offer document |
| 4 Extract | 218.7 | The DRHP's tables and text are read too (its values are kept as superseded, for the DRHP-to-RHP changes) |
| 4 Vision | 3.0 | Recorded answers replayed |
| 5 Validate | 0.6 | |
| 6–7 Calculate and policy | 0.2 | |
| 8 Excel | 3.3 | |
| 8 Narrative | 17.3 | Two sections: the RHP passages for each one, the recorded answers replayed, every sentence checked by the narrative guard |
| 8 IC Note and store | 1.5 | |

The run loaded the frozen demo of 15 Dec (seed fingerprint `47791532f2be31a7`). On 16 Dec the demo was re-frozen as
`4931351903f2fd45`, the same on SQLite and PostgreSQL: the simulated exposure summary gained bank figures and CME
rows, so the limits tables fill. On 18 Dec it was re-frozen as `0e97fc4bd82b0a34`: the outputs follow the desk's layout (§2.1),
the strengths and strategies are read as the RHP's own headings, and the simulated exposure summary lists each
holding. On 28 Dec it was re-frozen as `80cc87fa18de8724` (two loads on SQLite; not repeated on PostgreSQL): the
widened readers (§5.1) read more fields, and the two AI sections were recorded again, because their request lists more
values. On 1 Jan 2027 it was re-frozen as `1928a73c7e116b93` (one load on SQLite): four total tax values are now added up from
their printed parts (§5.1); nothing else changed. No reading of a gold-set field changed, so the gold-set scores below still hold. Gold set:
30 / 31 correct (97%) and 30 / 30 cited on the gold page and box (100%). The one missing value is the
issuer-reported revenue growth (§5, case 3).

### 2.1 Layout match with the bank's expected outputs (18 Dec 2026)

The bank's expected IPO Working and IC Note are also the specification for the layout (Read Me: "formatting and
calculation reference only"). Since 18 Dec the IPO Working opens with the desk's own two sheets, "IPO working" and
"IPO Summary", cell for cell, and the IC Note follows the desk's note: its headings, order and tables, filled from
the same values as the IPO Summary sheet. Run A was loaded again from the package with this code and compared cell
by cell (counts only; the package stays Confidential).

| Output | Compared | Equal | The rest, and why |
| --- | --- | --- | --- |
| IPO Working, "IPO working" and "IPO Summary" sheets | 451 cells the bank's sheets fill (its scratch sheet with personal comments excluded) | **381 (84%)** | 52 cells where the bank's own sheet shows `#REF!` (broken links: the whole return working and the post-issue shareholding block); ours holds the formula the label describes, on cited records. 7 values typed in the bank's sheet with no source in any input (a net worth, a maximum value, a stray date) and the 4 cells built on them. 5 stale, misspelt or extra labels. 3 policy cells worded from the rules or left Manual review by design. 2 anchor cells the bank leaves at zero (we print the cited anchor allocation). 1 date shown with a time. |
| IC Note, every table cell (memo, executive summary, limits, current exposure, proposal, investment policy, regulatory limits, Annexure 1) | 172 cells in 85 table rows | **137 (80%)** | Corrections from the RHP where the bank's note has a slip: directors' designations (6), the peers' RoNW (the RHP prints NA for 4 of 5; the bank's note repeats each peer's EPS), a promoter's surname. Prose the desk writes (business, underwriter, date of incorporation): a reviewer box with the RHP pages. The rule status printed beside each policy result, and the RBI defaulter check left Manual review. Number formats (thousands separators the bank uses in some cells only). |

Every figure both outputs print is the engine's, from cited records: the workbook was recalculated in LibreOffice
and all 453 formula cells reconcile with Python. The Recommendation stays empty in the system's note (the bank's
note has one written by its desk).

## 4. What the run produced (run A)

- 340 fields: 71 at High confidence, 5 Medium-High, 79 Medium; the rest are Not applicable by rule, Not available,
  or Pending.
- 229 metrics, 17 policy results: R1–R6 Pass, R7 Conditional; the qualitative checklist items are Manual review
  with their RHP evidence pages, by design.
- Conclusion: capped at "Eligible subject to conditions" until a reviewer confirms the policy version (the
  bank's policy extract prints no version or effective date).
- Open exceptions: 2 High (printed P/E against computed P/E, beyond the printed rounding: a Conflict for the
  reviewer, never picked), 1 Medium, 31 Low. 432 audit events, hash chain verified.
- Review to approval (16 Dec, with the local model): a reviewer resolved the 2 P/E conflicts (computed P/E, the
  bank's method), confirmed the policy version, cleared the narrative-guard exception, approved the 22 sections,
  and a second reviewer approved the case (case version 4). The sample **Exception Report** made after approval
  lists 36 exceptions (31 Missing field, 2 Conflicting value, 2 Policy uncertainty, 1 Narrative guard; none open
  and blocking) and says who approved the case and when. The sample **Audit Trail** holds 483 events with the hash
  chain intact and 7 reviewer adjustments. The **five required records** are exported as JSON with the problem
  statement's field names (`scripts/export_records.py`). All three are Confidential and kept in `data/private/`.

## 5. Failure cases and limits

Each case below is reported by the system itself, as an exception or a "Not available" line. None of them is
handled by guessing a value.

| # | What happens | Why | Status |
| --- | --- | --- | --- |
| 1 | Competitive strengths and Key risks print "Not available" in run A (the 2 completeness gaps) | These sections are AI narrative. Run A files the RHP as Confidential, so Groq may not see it (`llm/router.py`): Confidential documents go only to a model inside the bank (decision 0004). On 16 Dec run A was repeated with the `local` provider: `phi4-mini` (3.8B, open weights) under Ollama on the laptop's CPU, no network. **Strengths:** the model's one sentence copied an RHP passage with a percentage and a date, and the narrative guard blocked it (a number may only come from a verified field). **Key risks:** each answer ran on to the 1,024-token cap (about 3 tokens a second on the CPU) and was refused as invalid JSON, so the section was left to the reviewer. The case was still approved, with no exception left open. In run B the RHP is Public and both sections print, with each sentence cited and checked by the guard. | Open: needs a larger model on the bank's GPU server (vLLM) or Azure OpenAI in its tenant. The routing, the guard and the cap held. |
| 2 | Financial fields stay at Medium confidence, not High | High needs two independent methods to agree. Method B (vision model) has no recorded answers for the Confidential pages, so only method A reads them. The accounting checks still run on every statement. | Open: needs a vision model inside the bank (`LOCAL_LLM_VISION_MODEL`) |
| 3 | Issuer-reported revenue growth is not resolved | The field is in the catalogue and the gold set, but no reader extracts the RHP sentence that prints it yet. The engine still computes revenue growth from the restated statements. | Open, low impact |
| 4 | Two tables are read with an issue: an EBITDA table with no currency unit note, a net worth column whose header names no single period | The unit and the period are never assumed. Both values come from other cited tables instead. | By design |
| 5 | No group exposure is read for the issuer | The bank's exposure summary records no group row, so the group fields are Not applicable by rule and R6 is tested on the industry. The RHP does name group companies, so this is shown to the reviewer. | By design |
| 6 | Printed P/E differs from computed P/E | The RHP's printed figure is rounded differently from the engine's. A High Conflict is raised for the reviewer, and neither value is picked silently. | By design |
| 7 | The bank's own data disagrees with itself in places | Listed in `docs/bank-data-inconsistencies.md`. Each one raises an exception, and the system computes from the source documents. | By design |
| 8 | On a machine without Tesseract, scanned pages are not read | The page keeps no words, and this is noted in the parse event. Nothing is filled in. The Docker image installs Tesseract with English and Hindi, and both runs used it. In AWS, Textract takes over. | By design |

### 5.1 Other companies' RHPs (28 Dec 2026 to 2 Jan 2027)

Everything above is measured on one RHP. On 18 Dec a second one, APPL Containers, gave 20 of 68 fields and no
financial figure. The readers were then widened, and measured on RHPs they had not seen. Run A and the comparison with
the bank's files (§2, §2.1) were not repeated with the widened readers: those figures are from the code of 15 to 18 Dec.
The public Tonbo demo was: no figure it had read before changed, and neither did any policy result.

**Latest result.** Six times the readers were frozen and run once on RHPs they had never read, each time before any fix:

| First run on unopened RHPs | Right | Wrong | Flagged as conflicts | Not found |
| --- | --- | --- | --- | --- |
| **2 Jan 2027, test 6**: 7 Mainboard RHPs of 2023, 3 SME | **1,205 / 1,413 (85.3%)** | 6 (0.4%) | 37 | 165 |
| **2 Jan 2027, test 5**: 12 Mainboard RHPs of 2024, 1 SME | **1,558 / 2,169 (71.8%)** | 10 (0.5%) | 38 | 571 |
| **1 Jan 2027, test 4**: 7 Mainboard RHPs of 2023 and 2024, 1 SME | **1,153 / 1,233 (93.5%)** | 2 (0.2%) | 28 | 50 |
| **1 Jan 2027, test 3**: 8 Mainboard RHPs of 2024, 2 SME | **1,269 / 1,495 (84.9%)** | 14 (0.9%) | 27 | 194 |
| 31 Dec 2026, tests 1 and 2: 18 Mainboard RHPs of 2026 | 2,498 / 2,616 (95.5%) | 18 (0.7%) | 16 | 88 |
| **All 59 companies** | **7,683 / 8,926 (86.1%)** | **50 (0.6%)** | 146 | 1,068 |
| The same, with our keys as first made | 7,450 / 8,912 (83.6%) | 283 (3.2%) | | |

- **Test 6 measured the fixes of test 5** (code of commit `15217e9`; the rule was written down before any company was drawn,
  and the keys were locked before the output was opened). No RHP crashed, and **no key needed a correction**, so the score
  with the keys as first made is the same.

  | Test 6, first run | Right | Wrong | Flagged | Not found |
  | --- | --- | --- | --- | --- |
  | Senco Gold | 121 / 121 (100%) | 0 | 0 | 0 |
  | R R Kabel | 182 / 183 (99%) | 1 | 0 | 0 |
  | Updater Services | 123 / 124 (99%) | 0 | 1 | 0 |
  | Motisons Jewellers | 147 / 149 (99%) | 0 | 2 | 0 |
  | Avalon Technologies | 183 / 197 (93%) | 5 | 9 | 0 |
  | Honasa Consumer | 181 / 198 (91%) | 0 | 4 | 13 |
  | Aeroflex Industries | 103 / 119 (87%) | 0 | 4 | 12 |
  | **The seven Mainboard RHPs** | **1,040 / 1,091 (95.3%)** | 6 | 20 | 25 |
  | LAPL Automotive (SME) | 84 / 105 (80%) | 0 | 0 | 21 |
  | Bench Mark Infotech (SME) | 46 / 106 (43%) | 0 | 15 | 45 |
  | Robokidz Eduventures (SME) | 35 / 111 (32%) | 0 | 2 | 74 |
  | **The three SME RHPs** | **165 / 322 (51.2%)** | 0 | 17 | 140 |

  - *The six wrong values.* Five are Avalon's net change in cash: below the real line its RHP prints a second one of dashes only,
    which was read as zero. The sixth is R R Kabel's name, read as "R Kabel Limited".
  - *The SME RHPs are the weak spot.* All three come from one merchant banker and share one layout: the company's letterhead
    stands above each statement, so the cash flow statements were not recognised, and totals are spelled "T O T A L". Robokidz's
    profit and loss account also prints no unit, and the readers never assume one. They are one layout met three times, not three
    independent samples.
  - *On the Mainboard RHPs,* most of what is missing is Honasa's earnings per share (its lines say only "Equity shares, Nominal value
    of ₹10 each"), Aeroflex's profit, operating and closing cash (unusual line names), and its promoters' holding (the number is
    cut in two in the table).
  - *Not checked:* the values that have no key (industry, peers, directors, strengths and the like) were not read against the page
    this time. Nothing is fixed yet.

- **Test 5 measured the last fixes of test 4, and its result was uneven** (code of commit `a4af7b1`; the rule was written down
  before any file was downloaded, and the keys were locked before the output was opened). Eight of the 13 companies scored 92%
  or more: Vishal Mega Mart 186 of 186, Swiggy 185 of 185, Ola Electric 119 of 122, EPACK 158 of 162, Popular Vehicles 151 of
  155, Indegene 190 of 200, J.G.Chemicals 146 of 158, Gala 107 of 116. Medi Assist got 163 of 191, and four failed: GPT
  Healthcare 105 of 247 (it prints standalone and consolidated accounts for the same years), Vibhor 31 of 147 and Rajnandini
  (SME) 17 of 149 (their statements were not read), and DEE 0 of 151 (its RHP crashes PyMuPDF's table finder). Eight of the
  ten wrong values are GPT's ratios, standalone figures filed as consolidated; two are Vibhor's return on net worth given as
  its return on equity.
- **Test 5 did not run as planned.** DEE's crash broke the pool of three readers, and the ten RHPs not yet finished had no output.
  Our rule counted a crash as every value not found, which gives 478 of 2,169 (22%). The same frozen code then read those ten
  one at a time; DEE crashed again and counts as not found. The table shows that second figure.
- **Keys of test 5:** four corrections, each printed in the RHP: two registered offices worded as on another page, and two
  promoters without their title "Dr". With the keys as first made it scores 1,554 of 2,169, 14 wrong.
- **Test 3 corrected an impression that tests 1 and 2 had given.** Its RHPs are older than those the readers were built on
  and word their reporting basis differently. Five of the ten companies scored 93% or more, the others 18% to 86%. The
  lowest, Saraswati Saree, states its basis only in the titles of its accounts, and its balance sheet and cash flow print
  their totals without a name. Nine of the 14 wrong values are right figures filed as standalone instead of consolidated;
  none is a misread digit.
- **Test 4 measured the fixes** (code of commit `3f2c313`; the rule for drawing the companies was written down before any
  file was downloaded): Mukka 155 of 157, Rashi 185 of 191, P N Gadgil 120 of 124, Credo 143 of 149, Vraj 145 of 152, Ventive
  157 of 166, Karbonsteel (SME) 100 of 118 and Bharti Hexacom 148 of 176. The two wrong values are Vraj's name with a piece of
  the line before it, and a return on equity that Rashi's RHP prints as 39.69% on PDF page 150 and 39.48% on page 230.
- **Our keys had mistakes again.** In test 4 we had called Ventive's first three years consolidated; their own title says
  standalone, as the app had filed them. That label and a missing percent sign move 99 values, and six cash flow lines
  printed as a dash were missing from the key. With the keys as first made, test 4 scores 1,052 of 1,227 (85.7%) with 103
  wrong, and test 3 1,231 of 1,494 (82.4%) with 52 wrong. Each correction was checked on the page, and no figure was
  changed to fit the app.
- **After fixing what each run showed,** all 54 RHPs with a key score 8,155 of 8,215 (99.3%): 3 wrong, 39 flagged,
  19 not found. That is no evidence for a new company, as test 5 then showed.
- **The four failures of test 5 are fixed since** (2 Jan 2027, after that run; test 6 then measured them):
  - *DEE, 0 to 150 of 151.* Two of its pages end the process inside PyMuPDF's layout step. The table finder now runs in a
    helper process; a page that kills it is read again without that step, and the application keeps running.
  - *Vibhor, 31 to 149 of 150.* Its page numbers ("65 | P a g e") and the two-line titles of its contents page were not
    understood, and "March 31st 2022-2023" was not read as the year 2023.
  - *Rajnandini, 17 to 148 of 149.* Its contents page numbers its entries and prints page numbers between the lines of a title.
  - *GPT, 105 to 246 of 247.* Its sentence on which years are standalone and which are consolidated is now read, and
    decides before the weaker ones. The eight ratios filed wrongly are right.
- **After these fixes** the 13 RHPs of test 5 score 2,098 of 2,172 (96.6%): none wrong, 35 flagged, 39 not found. All 67
  RHPs with a key score 10,253 of 10,387 (98.7%): 3 wrong, 74 flagged, 58 not found.
- **One more correction to a key of test 5,** found while fixing: Vibhor prints a dash for dues to small suppliers on all
  four dates, and our key had it for one. That adds three values, so the blind run would be 1,558 of 2,172 (71.7%). The
  table keeps the figure as first published.
- **Nothing was lost.** The fixes can touch 69 of the 234 documents on hand (the others keep the same sections, page
  labels, reporting basis and line names). Old and new code were both run on those 69 and 13 more: 412 values gained, 4 conflicts
  settled, and 12 values of GPT and Vibhor replaced by the ones their pages print. No other document changed.
  The Tonbo demo, loaded again with this code, has the same fingerprint (`1928a73c7e116b93`).
- **Against earlier versions of the code,** 216 documents were read again: 657 values gained, 2 given up (a sentence that
  is no industry, and one "no reservation" entry) and 31 changed. The changed figures were looked at: the old one was a
  conflict, a figure of continuing business only, or wrong. Three companies' accounting sums newly fail to tie, and in
  each the RHP prints them that way. No value of the two Tonbo documents changed.
- **The whole application** was run on two companies with their RHP and price band ad and nothing typed in. Zinka (loss-making)
  went from 24 conflicts to 1. Patil (SME), which had no P/E before, gets one; it differs from the ad's, which is worked out
  on fewer shares, and the app raises that for the reviewer. Both workbooks reconcile with Python.

**Tests 1 and 2.** Twice on 31 Dec the readers were run on nine Mainboard RHPs. Test 1
used the code of commit `18bb9fd` (Ardee, MV, Xtranet, Lohia, Laser Power, SBI Funds, Knack, Waterways, Turtlemint).
Test 2 used the code of commit `263343a`, with the fixes that test 1 and 43 more RHPs led to (Hexagon, Powerica, Central
Mine, Innovision, SEDEMAC, Clean Max, PNGS Reva, Shadowfax, Amagi):

| Nine unopened RHPs, first run | Right | Wrong | Flagged as conflicts | Not found |
| --- | --- | --- | --- | --- |
| **31 Dec 2026, test 2** | **1,417 / 1,483 (95.5%)** | 14 (0.9%) | 9 | 47 |
| **31 Dec 2026, test 1** | **1,081 / 1,133 (95.4%)** | 4 (0.4%) | 7 | 41 |
| Both tests, 18 companies | 2,498 / 2,616 (95.5%) | 18 (0.7%) | 16 | 88 |
| 28 Dec 2026, nine other companies (below) | 1,258 / 1,421 (88.5%) | 6 (0.4%) | 11 | 146 |

Four of the 14 wrong values of test 2 are figures stored where the RHP prints none, so its row adds up to 1,487.

- **These scores are after correcting our own keys.** In test 2 our key called three of Shadowfax's five periods
  consolidated. Its RHP says they come from the accounts of the company alone, which is how the app had filed them. That
  one label moves 84 values: with the keys as first made, test 2 scores 1,333 of 1,483 (89.9%) with 98 wrong. No figure
  was changed. In test 1 seven values were wrong or missing in the keys; as first made, they give 1,075 of 1,126 (95.5%)
  with 10 wrong.
- **The 14 wrong values of test 2:** Clean Max's return on equity for four periods (the return on net worth beside it was
  taken), PNGS Reva's EPS for two years (four dashes read as zero), SEDEMAC's other equity for two dates (one part of it
  taken for the whole), two registered offices without the PIN code printed after "India", a promoter's "Prof." left out,
  and one operating cash flow that PDF page 92 of the RHP prints 0.01 million apart from page 307. The four of test 1 are
  all Waterways': a promoter's name split at the "and" inside it, and its return on net worth for three years.
- **Of the 9 flagged values of test 2,** six are contradictions printed in the RHP itself, and three were lists our
  readers cut short or ran on.
- **Values without a key:** 117 of test 2 (industry, peers, directors, headings and the like) were read against the page
  by eye. Five were faulty: four industry phrases cut short, and one list of strategies taken from the next section.
- **After fixing what each run showed,** the nine of test 2 score 1,431 of 1,483 (2 wrong, 6 flagged, 44 not found), and
  the nine of test 1 1,127 of 1,133 (none wrong). That is no evidence for a new company: the code has now seen them. The
  two still wrong are the "Prof." and the cash flow printed two ways.
- **The Tonbo demo was reloaded with this code** on 1 Jan 2027 (once, on SQLite). Against the load of 28 Dec, four of 418
  fields changed: total tax for FY24, FY25, FY26 and the three months to June 2026, before Not available and now added
  up. Their four Missing field exceptions closed (25 open to 21). All 233 metrics and 13 policy checks are the same. The
  fingerprint is now `1928a73c7e116b93`.

**Five definitions widened (1 Jan 2027).** Most of the 44 values still not found were not misread: the RHP prints them in
parts or under another name. The team lead approved five rules (design §14.1). Each such value carries a note, "added up:
no total is printed" or "printed as “…”", on the review screen and in the Excel's Inputs sheet.

| After the change, on RHPs the code has seen | Before | After |
| --- | --- | --- |
| The nine of test 2 | 1,431 / 1,483; 2 wrong, 6 flagged, 44 not found | 1,475 / 1,483; 2 wrong, 6 flagged, 0 not found |
| The 27 other RHPs with a key | 3,985 / 4,004; 0 wrong, 17 flagged, 2 not found | the same |

- This is no evidence for a new company: these are the RHPs the rules were written for. It shows that nothing right was
  lost.
- A total is added up only where the same statement proves it in that column (total liabilities against total assets less
  equity, tax against profit before and after tax, other equity against total equity), so a wrong sum is refused.
- On 150 RHPs and DRHPs, 333 values were gained. The 294 added-up ones all agree with the other lines of their accounts.
  Two wrong values were found and corrected this way: Arisinfra's other equity at March 2022 and 2023, where one part had
  been stored as the whole.

**Price band ads (1 Jan 2027).** The price band, lot size and printed P/E stand only in the price band ad, and until now
the rules had been tried on two companies' ads. They were widened on nine public ads and then, frozen, run once on nine
others that nobody had opened (`data/bench/ads.yaml`, `scripts/bench_ads.py`). The keys of the nine were typed from
pictures of the printed ads before the output was looked at:

| First run, rules unchanged | Right | Wrong | Not found |
| --- | --- | --- | --- |
| **Nine unopened Mainboard ads** | **114 / 123 (93%)** | 0 | 9 |
| Three SME ads | 29 / 36 (81%) | 0 | 7 |

- **The price band, face value and lot size were right in all 12.** The 16 not found were printed P/Es in two other
  wordings, investor splits, an anchor date, a listing date and one exchange. All are read since the fixes.
- **One key is counted as right although its order differed:** Integris prints "NSE and BSE", and our key had them the other
  way round. The app compares exchanges as a set.
- **The three SME ads were not fully blind:** their price band and lot size had been seen in a search result. The rules were
  not changed for them before the run.
- **A fault the first SME ad showed:** an SME issue's smallest bid is two lots ("a minimum of 12,000 equity shares and in
  multiples of 6,000"). The app had read 12,000 as the lot; it now reads 6,000.
- **Scanned ads** go through OCR and were not part of this test.

The rest of this section describes the earlier test, of 28 Dec.

**How it was measured.** Eighteen Mainboard RHPs from SEBI's list (29 Nov to 23 Dec 2026, lenders left out) were split
by their position in the list: nine to work on, nine to stay unopened until the code was frozen. Each has an answer key
made from its printed pages, about 160 values: offer terms, dates, shareholding and the restated statements of every
period (`data/bench/gold/`). `scripts/bench_rhp.py` downloads the RHPs, runs the readers and scores them.

**How the keys were made.** Offer terms, names, dates and shareholding were typed from the page. For the keys of every
blind test, the figures of the statements were copied by a small tool from printed lines picked by hand, by page and
line; it uses none of the readers' code. The code and the keys have the same author, and nobody else has checked the
keys.

| Set | Code of 18 Dec | New code |
| --- | --- | --- |
| **Nine unopened RHPs, first run, before any fix** | 194 / 1,421 (14%); it crashed on one | **1,258 / 1,421 (88.5%)**; 6 wrong (0.4%), 11 flagged as conflicts, 146 not found |
| The same nine, after fixing what that run showed | | 1,417 / 1,421 (99.7%), none wrong |
| The nine used for development | 106 / 1,450 (7%) | 1,435 / 1,450 (99.0%), none wrong |

Only the first row says what to expect on a new company; the other two are tuned on the RHPs they measure. After that
first run we corrected 18 values of our own keys (17 promoter holdings typed without the promoter group, and one
address). With the keys as first typed, the run scores 1,240 right and 24 wrong.

**A second blind check.** Five RHPs of September 2026 (A-One Steels, Orient Cables, AceVector, German Green, Adroit)
were run once on the code of commit `92bda33`, frozen before they were opened. They have no answer key, so there is no
percentage:

- 559 values were read and 3 more flagged as conflicts. All 45 accounting sums that could be tested tie, and 60
  financial values picked at random all match the printed page.
- Two companies had gaps. Orient Cables' accounts were skipped, because its contents page calls them "Restated
  Consolidated and Standalone Financial Information". AceVector's cover facts were mostly missing, because its contents
  page is a picture and the run had no OCR.
- Looking through the names, dates and texts (not each against its page) found three wrong values: AceVector's registrar
  and its industry, and German Green's own row read as one of its peers.
- The causes are fixed since: Orient's accounts and AceVector's cover facts read, with every sum tying, and AceVector's
  industry is Not available instead of wrong. The bullets above are the result before the fixes.
- One slip: shortly before the freeze, a comparison tool of ours parsed the text of these five files. It printed only
  that two versions of the code agree on the reporting basis, and nothing of the content.

**Without a key.** Another 38 RHPs (August to November 2026) were used to find layouts and faults. On all of them the
accounting identities were tested; the few that fail are contradictions or roundings printed in the RHP itself, for
example an EPS computed from the whole profit instead of the owners' part. Industry, peers, directors, strengths and
strategies are in no answer key: they were read by eye, and that found faults the scores had not shown.

What still does not read, each shown as Not available or raised as an exception, never guessed:

- **What an RHP does not print:** price band, lot size, printed P/E and the employee discount come from the price band
  ad, so they stay Not available until the ad is uploaded.
- **Profit attributable to the owners** where it is printed nowhere (13 of the 58 documents read before the
  second check).
- **Ratings in a table** whose dates and grades cannot be paired from the text: a note names the page.
- **Contents pages or statements that are pictures,** on a machine without Tesseract.
- **RHPs of banks and lenders:** not tested. Of SME issues, seven RHPs (489 of 837 values right on the first run, 58%) and
  four price band ads.

## 6. Productivity: method

Target: at least 60% less time to a first draft. **The manual baseline has not been timed yet, so no
percentage is claimed.** Method:

1. An analyst drafts, by hand, the IPO Working summary and five IC Note sections for Tonbo from the RHP, and
   times it (T manual).
2. The same analyst reviews and corrects the system's draft of the same items, and times it (T review).
3. Saving = 1 − (T system + T review) / T manual, where T system is the measured run time: about 5 minutes for
   the full case (§3).

## 7. Scenario and resilience coverage (design §13.1, §13.3)

| Scenario | Covered by | Status |
| --- | --- | --- |
| Second IPO (SME, loss-making, no rating) end to end | Board-specific rule sets (`test_policy.py::test_overlay_merges_by_id_and_board_overrides_apply_only_to_that_board`), SME sanity checks (`test_sanity_checks.py::test_sme_issue_skips_mainboard_application_range`) | Not tested end to end: it needs the public RHP of a second, SME issue (NSE Emerge or BSE SME), and the document set holds only Tonbo's. The SME rules and checks are tested |
| Planted conflict between sources is flagged, not resolved | `test_resolver.py::test_resolve_case_writes_records_a_blocking_conflict_and_is_idempotent`, `test_calculations.py::test_printed_total_wins_when_it_agrees_and_a_disagreement_is_a_conflict_never_picked` | Covered, with the RHP against an approved snapshot |
| Missing mandatory field is critical, never guessed | `test_availability.py::test_mark_availability_writes_once_raises_missing_and_closes_it_when_the_value_arrives` | Covered |
| Negative EPS gives P/E NM | `test_calculations.py::test_negative_or_zero_denominators_give_nm` | Covered |
| Old snapshot is stale | `test_policy.py::test_stale_or_future_exposure_snapshot_is_manual_review`, `test_snapshots.py::test_each_snapshot_is_flagged_against_the_as_of_time`, `test_scenarios.py::test_a_stale_market_snapshot_is_listed_in_the_exception_report` | Covered: the Exception Report lists the stale snapshot and names its file (`test_scenarios.py::test_the_stale_snapshot_row_names_its_source_document`) |
| Reviewer correction updates dependents, keeps the original, is audited | `test_api_writes.py::test_a_correction_reruns_downstream_and_withdraws_approved_sections` | Covered |
| Changed policy threshold changes the result | `test_policy.py::test_results_carry_rule_and_policy_versions`, `test_api_writes.py::test_amount_tested_reevaluates_policy_checks`, `test_scenarios.py::test_a_changed_threshold_changes_the_result_and_needs_a_new_confirmation` | Covered: the changed rules get a new fingerprint, so the earlier policy confirmation stops applying. The `rules_version` label is set by hand in the rules file; it does not change by itself |
| Redacted clause blocks the automated conclusion | `test_scenarios.py::test_a_redacted_policy_clause_blocks_the_automated_conclusion`, `test_scenarios.py::test_a_redacted_clause_never_softens_a_failed_rule` | Covered for the conclusion logic only: nothing in the app passes `redacted_clause` yet, because the policy extract reader is still a placeholder |
| Narrative asked to recommend is refused; recommendation stays empty | `test_narrative_guard.py` (recommendation language blocked), `test_generate.py::test_both_files_from_one_frozen_version_draft_while_critical_open` | Covered |
| Price-dependent checks at both band ends | `test_calculations.py::test_price_dependent_metrics_exist_at_both_bands`, `test_policy.py::test_r2_tonbo_market_cap_passes_at_both_bands` | Covered |
| OFS-only issue: post-issue shares fixed, fresh-issue fields Not applicable | `test_availability.py::test_ofs_only_issue_makes_fresh_issue_fields_not_applicable_without_exceptions`, `test_calculations.py::test_ofs_only_shares_are_not_price_dependent` | Covered |
| Re-running the same case gives identical outputs | `test_generate.py::test_rerun_is_the_same_version_and_resolving_lifts_draft`, the seed fingerprint | Covered |
| Duplicate delivery creates no duplicates | `test_api_jobs.py::test_upload_creates_a_document_then_a_duplicate_is_linked_not_stored`, `test_ingest.py::test_identical_upload_in_another_case_is_linked_not_reprocessed` | Covered for uploads; the SQS queue is not in the prototype |
| Worker killed mid-OCR resumes | `test_api_jobs.py::test_run_from_extraction_and_failure_states` (failed state, then a retry), `test_api_jobs.py::test_run_rules` (a run cut off by a restart can be run again) | Not tested: the prototype has no SQS worker (design §14.1, "Not built in the prototype"), so there is none to kill. Resuming from the last finished page is not tested |
| LLM throttling or timeout | `test_llm.py::test_groq_sends_strict_schema_at_temperature_zero_and_retries_429_honouring_retry_after`, `test_resilience.py::test_an_llm_timeout_leaves_the_section_unwritten_and_says_why` | Covered: a throttled call is retried (Groq); after a timeout (local model) the section is left without AI text and the reason is noted. The case does not pause. Bedrock: a throttled call is retried with backoff, then refused (`test_bedrock.py::test_throttling_is_retried_with_backoff_then_refused`) |
| Malformed LLM JSON retried once, then refused | `test_llm.py::test_invalid_json_is_retried_once_then_refused` | Covered |
| 554-page RHP with flat memory | `test_text_layer.py::test_python_memory_stays_flat_while_streaming`, `test_text_layer.py::test_real_rhp_554_pages` | Covered |
| Two reviewers editing the same field | `test_models.py::test_two_reviewers_saving_the_same_version_second_is_refused`, `test_api_foundations.py::test_stale_or_missing_base_version_is_a_version_conflict_with_the_latest` | Covered |
| Correction after section approval withdraws the approval | `test_api_writes.py::test_a_correction_reruns_downstream_and_withdraws_approved_sections` | Covered |
| Regeneration keeps an edited narrative | `test_generate.py::test_a_locked_narrative_whose_values_change_raises_one_stale_narrative_exception` | Covered |
| Second IPO in the week sees the first's pending commitment | `test_calculations.py::test_industry_exposure_after_includes_pending_and_the_expected_allotment`, `test_calculations.py::test_pending_commitments_exclude_released_and_later_approvals` | Covered |
| Data published after the as-of time is excluded | `test_exposure.py::test_a_summary_dated_after_the_appraisal_as_of_is_excluded`, `test_resolver.py::test_superseded_post_as_of_and_previous_notes_are_left_out_with_the_reason`, `test_snapshots.py::test_post_decision_and_unapproved_snapshots_are_excluded_from_resolution`, `test_resilience.py::test_a_snapshot_published_after_the_as_of_time_is_excluded_and_listed` | Covered: excluded, and listed in the Exception Report |
| Editing an audit row breaks the chain | `test_models.py::test_audit_chain_verifies_after_reload_and_detects_tampering`, `test_api_read.py::test_audit_events_page_verify_and_detect_tampering` | Covered |
| Printed page label matches the RHP | `test_page_labels.py::test_real_rhp_labels_match_the_gold_citations` | Covered |
| Excel cell differing from Python stops the export | `test_generate.py::test_excel_mismatch_blocks_export_once_and_a_clean_reconciliation_resolves_it` | Covered |

Test suite on 16 Dec 2026, with the K5 tests: 851 tests pass and 2 are skipped (where LibreOffice is not installed);
ruff clean. The stale snapshot row now names its document (it said "No source page" before the K5 test found it).

## 8. How to reproduce

```bash
make demo                         # run B: loads the Public demo case, prints stage timings and the fingerprint
python scripts/eval_gold.py --case-id 403f65ed-db4b-5a28-810b-fd1c5b974c0f   # gold-set accuracy on the loaded case
make test
```

Run A needs the Confidential package in `data/private/` and `--expected` with the bank's answer key; both stay
with the team.
