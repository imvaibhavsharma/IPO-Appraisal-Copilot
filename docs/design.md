# AUreka UC2 – IPO Appraisal Copilot: System Design & Architecture

Dec 5, 2026 · Vaibhav Sharma · exported from the team design doc (rev 63)

## 1. Purpose, scope and design principles

The IPO Appraisal Copilot turns a bank's IPO documents into a cited, policy-checked first draft of the IPO Working, IC Note, Exception Report and Audit Trail. Humans review and approve every output. The system never makes or executes an investment decision.

**Users.** DCM analyst (maker), senior reviewer (checker), Investment Committee member, administrator (policy and templates).

**In scope (MVP).** Document ingestion with OCR, cited field extraction, source validation and conflicts, deterministic calculations, configurable policy checks, Excel and Word/PDF generation, exception report, reviewer workflow, versioning and audit trail. Reference case: Tonbo Imaging India Limited.

**Out of scope.** Placing bids, any order or trade execution, live scraping of unapproved sites, writing the recommendation, and any automated investment decision.

### Design principles

1. **LLM extracts, code computes, rules decide, human approves.** The LLM never does arithmetic, never applies a policy threshold and never writes a number into narrative text.
2. **No fact without a source.** Every value carries its file, PDF page index, printed page label, section and bounding box. Calculated values carry the lineage of their inputs.
3. **Never silently pick.** When sources disagree beyond tolerance, the system raises an exception and a human chooses, with a recorded reason.
4. **Never invent.** A missing value is stored as Not available, Not applicable or Pending, never guessed. Not applicable is decided by a rule (for example, an OFS-only issue has no fresh issue), never by the LLM.
5. **Uncertainty blocks conclusions.** Uncertain inputs, a redacted clause or an unconfirmed policy version turn a check into Manual review.
6. **Append-only, tamper-evident history.** Source data is never overwritten. Every human and system action is an audit event, hash-chained to the one before it.
7. **Reproducible runs.** Results are cached by file, model, prompt and code version, so a re-run returns the same output. Temperature 0 (where a provider takes it) lowers variation, but the cache is what guarantees it.
8. **Generic, not Tonbo-specific.** Sections are located by standard SEBI ICDR headings, not page numbers. Templates handle Mainboard and SME IPOs, with or without a fresh issue.
9. **Point-in-time correctness.** Each case has an appraisal as-of time. Data published after it (subscription results, listing price) is excluded from the analysis, so the note never uses information the bank could not have had.
10. **Consistent snapshots.** Every output is generated from one frozen case version and stamped with its manifest hash. Outputs never mix values from two versions.
11. **Fail visibly, resume safely.** A failed stage leaves the case in a named error state that can be retried. Outputs from a case with open critical exceptions are watermarked Draft and cannot be approved.

## 2. Architecture

> Architecture diagram: see `docs/references/architecture.pdf` (8 pipeline stages, review loop, shared services).

Documents enter once, pass through eight stages that each write versioned records, and reach the reviewer as a draft. A correction re-runs only validation, calculation, policy checks and generation; outputs leave the system only after approval. Internal and Confidential documents go only to a model inside the bank's boundary (a self-hosted open-weight model, or Azure OpenAI in the bank's own tenant), or to no model at all (§10.3).

## 3. End-to-end flow

One appraisal is a **Case** (one IPO). A case has an **appraisal as-of time** (for Tonbo, the anchor date, 14 October 2026), and it pins the policy version, rules version, template version and exposure snapshot it uses. The case moves through seven stages that match the MVP journey in the problem statement. Each stage writes records and audit events; nothing later overwrites what an earlier stage stored.

1. **Ingestion.** The analyst creates a Case and uploads files straight to S3 through presigned URLs, entering document type, source owner and confidentiality. The system checks file type, size and safety, computes a SHA-256 checksum and writes a Document record.
2. **Public inputs.** The analyst uploads approved snapshots with two timestamps: when the data was published (data as-of) and when it was captured (retrieved at). Data published after the appraisal as-of time is marked Post-decision and excluded from analysis.
3. **Extraction.** Pages are parsed (text layer first, OCR where needed) and classified by section. Section-specific extractors write candidate values, one per source, with page and bounding box.
4. **Analytics.** Candidates are normalised (unit, period, sign). The validation layer resolves each field from its candidates, runs accounting checks and raises exceptions. The calculation engine computes every metric.
5. **Compliance.** The policy engine runs each rule against resolved values, the exposure snapshot and the bank's pending commitments, at both price-band ends where price matters.
6. **Output.** The case is frozen into a new case version. The generator builds the IPO Working, IC Note, Exception Report and Audit Trail from that version only, and stamps each file with the version and manifest hash.
7. **Review.** The reviewer resolves exceptions, corrects values with a reason and approves each IC Note section. Approvals are bound to the record versions they saw.

A correction re-runs only the steps downstream of what changed: a wrong table choice re-runs extraction onward; a corrected value re-runs validation onward; a rule change re-runs policy and output. Any approval whose underlying values changed returns to Changes since approval.

### Case states

Draft → Ingesting → Extracting → Analysing → In review → Approved → Archived. Each processing state can move to a named Failed state (for example Failed: OCR) that keeps all completed work and can be retried from the failed stage. An approved case is read-only; changes after approval open a new case version that needs fresh approval. No case is ever deleted (the audit trail is append-only): a Reviewer or Admin archives one instead, with a reason, from any state but a running one; it stays listed under Show archived and readable, read-only (`POST /cases/{id}/archive`; decided 17 Dec 2026).

## 4. Module design

Ten modules, each with one job and a clear contract. Modules talk through the database and a job queue, never by passing loose text. Every job is idempotent: running it twice gives the same records, not duplicates.

### 4.1 Ingestion service

- Files go straight to S3 through presigned URLs, so a 30 MB RHP never passes through the API server.
- Safety checks before processing: file size limit, type detected from content (not the extension), encrypted, corrupt or cut-off PDFs rejected (a download that stopped early opens, with its last pages missing: a PDF that needs repair and has no end-of-file mark is refused), macros stripped from Office files, malware scan.
- Metadata captured per file: document ID (UUID), file name, document type (RHP, DRHP, addendum, anchor letter, policy, exposure summary, snapshot, template, rating rationale), version or date, source owner, confidentiality (Public, Internal, Confidential), SHA-256 checksum, ingestion timestamp, uploaded by.
- Identity is the checksum, never the file name. The same checksum in a case is linked, not reprocessed.
- A new version of a document is declared by the analyst (same case and document type, "replaces" link), never inferred from a matching file name. The old version stays and a version diff is produced.
- Bank-level documents (policy extract, exposure summary) are stored once at bank level and referenced by cases, not uploaded per case.
- Policy version and effective date are read from the policy header and must be confirmed by a human before any rule runs.

### 4.2 Parsing and OCR

- Pages are processed one at a time in a streaming loop, so memory use stays flat on a 554-page RHP.
- Per page: try the PDF text layer (PyMuPDF), keeping word coordinates. Page rotation is normalised so landscape tables highlight correctly.
- Each page stores both its PDF page index and its printed page label (RHPs number pages differently from the PDF). Citations show the printed label.
- No usable text layer, or a scanned page: OCR with word-level boxes. English pages through Amazon Textract, with Tesseract as fallback if Textract is unavailable. Hindi pages (the Jansatta ad) through a vision model routed by confidentiality (§10.3), extracting only numbers and key fields. Hindi OCR quality is tested on Day 1.
- Tables: pdfplumber or Camelot for ruled tables; Textract tables for scanned ones. Each cell keeps its row and column header text and its box. Tables that continue on the next page are joined by matching column headers.
- Page images are rendered on demand at a fixed resolution and cached, not all at once.

### 4.3 Page classifier

- Labels each RHP page with its section, first by rules, then by an LLM only for pages the rules cannot label. The rules read the table of contents and the bold heading that opens each section (the Tonbo RHP prints no running header); headings are mapped to sections in `catalogue/sections.yaml`. Front matter is "Cover page". Pages of sections outside the list below get no section and are not sent to the LLM.
- Other documents are not split: every page gets one label by document type (Price band advertisement, Price band advertisement (Hindi), Anchor allocation, Exchange filing, Web page snapshot, and so on).
- Sections: Cover page, Offer document summary, Risk factors, Capital structure, Objects of the offer, Basis for offer price, Industry overview, Our business, Management, Promoters and promoter group, Restated financial information, Other financial information, Outstanding litigation, Regulatory disclosures, Offer structure.
- Extractors receive only the tables and pages they need, split into chunks that fit the model's context. A 60-page financial section is sent table by table, never whole.

### 4.4 Field extractors

- One extractor per field group (Section 6), returning strict JSON validated against a schema: value, raw text, unit as printed, period label, page, bounding box, and the table header path. Invalid JSON is retried once with the validation error, then raised as an exception; it is never patched by guesswork.
- Two independent methods for numeric table fields: (a) table parser on the text layer plus header mapping (`s4_extract/table_reader.py`: the table's statement from its title or marker rows, the field from its printed row label in `catalogue/row_labels.yaml`, the period from the column header, the basis from `period_basis`; a cell that is not one number, a column with no single period or basis, or a currency table with no unit note is an issue, never a guess), (b) a vision model reading the page image. Because they read different representations, a shared misread is unlikely.
- Non-table fields printed in fixed SEBI formats (`s4_extract/text_fields.py`): label-anchored patterns over each page's words in reading order, limited to the document types and sections the value is printed in (the cover's "DETAILS OF THE OFFER TO PUBLIC" table and offer calendar, the capital structure's pre-offer share capital, the price band advertisement's programme, price band and lot lines, and credit rating sentences anywhere in the offer document). The citation box is the union of the words matched. Issue type is read from the TYPE cell and checked against the fresh issue cell; a placeholder (₹[●]) or a disagreement is an issue, never a value. A rating sentence keeps its term, instrument, outlook and date together; what it does not print is null. No LLM: fields that need reading prose (industry, risk factors, objects) go to the LLM field-group extractor.
- A value is auto-accepted only when both methods agree after normalisation and it passes every accounting check that covers it. Fields no check covers need method agreement plus a valid unit and period.
- LLM calls have timeouts, retries with backoff for throttling, and a circuit breaker; a provider outage pauses the case in a resumable state.
- Results are cached by checksum, page range, model ID, prompt version and extractor code version.
- The sample IC Note and previous notes are never passed to extractors.

### 4.5 Normalisation

- Each value has a dimension with its own base unit: currency in ₹, counts in shares, ratios as decimals, per-share values in ₹ per share, dates as ISO dates. The original value and unit are kept.
- Currency units come from the table's unit note (₹ million, ₹ lakh, ₹ crore); a table without a unit note is a Low confidence exception, never assumed.
- Numbers: parsed from strings straight into `Decimal` (never through float). Indian and Western grouping, brackets as negatives, en dash as nil, footnote markers stripped and kept as notes, OCR fixes for the rupee symbol. Foreign-currency figures keep their currency and are not converted without a dated rate.
- Periods are structured: type (full year, stub, as-on date), start date, end date and months. FY26 means April 2025 to March 2026. Stub periods are never mixed with full years in growth figures.
- Dates: one parser with day-first rules. Timestamps are stored in UTC and shown in IST.

**Reporting basis: consolidated by default, standalone on a toggle.** Every financial value carries a basis, Consolidated or Standalone. Extractors read both restated statements when the RHP gives both. Consolidated is the default view because it covers the whole group; if the issuer has no subsidiaries, only standalone exists and it becomes the default, labelled as such. A toggle in the review workspace switches every financial value, metric, accounting check and table between the two bases. The calculation engine refuses inputs from different bases in one metric, so the two are never mixed.

### 4.6 Validation and field resolver

- Collects every candidate value for a field across sources and resolves it using the per-field source hierarchy (Section 9).
- Candidates within rounding tolerance: resolved automatically to the highest-ranked source and logged. Beyond tolerance: Conflict exception; the field stays unresolved and dependents are marked Unsupported until a reviewer picks a value (the top-ranked reading is suggested, never used until confirmed). Candidates left out (superseded, after the as-of) stay listed on the record.
- Runs accounting checks (Section 7.3). A failed check lowers confidence on the fields involved and raises an exception.
- Marks missing mandatory fields as critical or non-critical, and applies rule-based Not applicable (for example, fresh issue fields on an OFS-only issue).
- Flags market snapshots that are stale or published after the appraisal as-of time.

### 4.7 Calculation engine

- Pure Python functions using `Decimal` with a fixed precision context, one per metric, registered with formula text, the matching Excel formula, inputs, unit and period rule.
- Works on unrounded base values. Rounding happens only for display, using the bank's rounding convention.
- Guards: division by zero, negative denominators (result shown as NM), non-comparable periods, missing or conflicting inputs (result marked Unsupported).
- Metrics form a dependency graph that is checked for cycles at start-up. A corrected field re-computes only what depends on it.
- Price-dependent metrics are computed at both the lower and upper band.

### 4.8 Policy engine

- Rules live in a versioned YAML file, loaded with a safe loader and evaluated with a fixed set of operators. Rules can never run code.
- Each rule: ID, clause reference, description, inputs, operator, threshold, price-band handling, and status logic for missing or uncertain inputs.
- Status per rule: Pass, Fail, Conditional or Manual review. A rule with an uncertain input returns Manual review, never Fail or Pass.
- Limits module: issuer, annual, industry or group, and capital market exposure limits. Headroom subtracts both the exposure snapshot and the **pending commitments ledger** (amounts already approved for other open IPOs), so two IPOs in the same week cannot each use the same headroom.
- Policy deviations: a human with the right authority can record an approved deviation from a failed rule, with reference and reason. The rule stays Fail; the deviation is shown beside it.
- Rule edits need maker-checker approval and create a new rules version. A case keeps the rules version it ran with until a reviewer re-runs it.

### 4.9 Output generator

- Reads one frozen case version only, so a background job can never mix old and new values into one output.
- IPO Working (Excel, openpyxl): an Inputs sheet with values and source columns, calculation sheets with live Excel formulas referencing input cells (guarded with IFERROR to show NM), and sheets for Policy tests, Anchor analysis, Exceptions and Sources. Financial sheets come in a consolidated and a standalone version. A dedicated LibreOffice worker recalculates the file in an isolated profile with a timeout, and every formula result must match the Python engine at display precision before export. Sheets are protected; the system, not the spreadsheet, is the source of truth.
- IC Note (Word, PDF through LibreOffice): the DCM desk's own layout (`catalogue/ic_note_template.yaml`, bank-layout.1): the memo box, EXECUTIVE SUMMARY, Promoter Background, Background, COMPETITIVE STRENGTHS, Key Business Strategies, Limits, Current Exposure Summary, Proposal, Investment Policy guidelines, Deviation, Regulatory limits, an empty Recommendation, the sign-off and Annexure 1, with the desk's tables and wording (`ic_note_bank.py`). Every figure is read from the IPO Working's own IPO Summary values (`bank_sheets.values`), so the note and the workbook print the same number. Under each table a grey line cites the documents and tags it Extracted and Calculated; a missing value is listed under it as Not available. Prose the desk writes from the RHP (business, biographies, products) is a reviewer box with the pages to read; the strengths and strategies are the RHP's own headings, cited (`s4_extract/headings.py`). The investment policy's other required contents (key risks, anchors, industry outlook, promoter track record, board, capital market exposure, listing and stop-loss views) follow as Annexure 2, then the document control and the other basis's summary.
- Narrative guard: the LLM writes text with placeholders bound to verified field and metric IDs; code fills the numbers. Unknown placeholder IDs are rejected. A post-check compares every number in the final text, including number words and formatting variants (34.2%, 0.342, ₹34.2 crore), against verified data; dates and section numbers are allow-listed. Factual claims without a placeholder or citation (for example "market leader") are flagged for review.
- Reviewer-edited narrative is locked. Regeneration refreshes the numbers inside locked text and proposes other changes as a diff, never overwriting human edits.
- Recommendation section is left empty with a mandatory reviewer sign-off.
- Every file is stamped with case ID, case version, manifest hash, template version and generation time. Files from a case with open critical exceptions are watermarked Draft.
- Numbers display in Indian format (lakh and crore grouping) unless the template says otherwise.

### 4.10 Review workspace

- Three-pane view: the record list, the value detail with all candidates and history, and the source page with the cited box highlighted. A basis toggle switches every financial view between consolidated and standalone.
- Actions: comment, correct a value (reason required), resolve a conflict (pick candidate, reason), accept an exception as known risk (reason required), approve or reject an IC Note section, regenerate outputs.
- Original candidates are never changed; a correction creates a new version of the resolved field.
- Optimistic locking with a version number prevents two reviewers overwriting each other.
- A section approval stores the versions of the records it used. If any of them changes, the approval is withdrawn and the section shows what changed.

## 5. Data model

The five record types the problem statement requires are stored with exactly its field names, plus system fields. Supporting records hold candidates, documents, snapshots, exceptions, rules, commitments and versions. All records are versioned and append-only (PostgreSQL).

One field can have values from several sources. Each source's value is a **Field Candidate**; the **Extracted Field Record** holds the resolved value and points to the candidate it came from. This is what lets the system show a conflict instead of hiding it.

### 5.1 Extracted Field Record (required)

| Field | Type | Notes |
| --- | --- | --- |
| field name | text | Key from the field catalogue, e.g. `revenue_from_operations` |
| value | Decimal, text or date | Resolved value in the dimension's base unit |
| unit | text | Base unit, plus original unit as printed |
| period | structured | Type (full year, stub, as-on), start, end, months, label such as FY26 |
| source file | Document ID | Document of the chosen candidate |
| page/section | structured | PDF page index, printed page label, section, bounding box |
| confidence | High, Medium-High, Medium, Low | Rule-based bands (Section 9.3), not an uncalibrated score |
| validation status | enum | Extracted, Auto-validated, Conflict, Reviewer-confirmed, Overridden, Reviewer-entered |
| system fields |  | reporting basis (Consolidated, Standalone, Not applicable), availability (Available, Not available critical, Not available non-critical, Not applicable, Pending), chosen candidate ID, validation basis (two methods, two documents, two pages), suggested candidate ID (a Conflict's top-ranked reading, for the reviewer), left-out candidates with reasons, version, created at |

Availability and validation are two separate fields, because "missing" and "conflicting" are different questions.

### 5.2 Calculated Metric Record (required)

| Field | Type | Notes |
| --- | --- | --- |
| metric | text | Key from the calculation catalogue |
| result | Decimal or NM | Unrounded; NM when not meaningful |
| formula | text | Human-readable formula and the Excel formula |
| inputs | list | Field or metric IDs with their versions |
| period | structured | Must be comparable across inputs |
| unit | text | ₹, shares, %, x, days |
| exception status | enum | None, Division by zero, Negative denominator, Non-comparable period, Unsupported (missing input), Conflict in input |
| system fields |  | reporting basis, price basis (lower band, upper band, none), calculation code version, version |

### 5.3 Compliance Test Record (required)

| Field | Type | Notes |
| --- | --- | --- |
| rule | text | Rule ID and description |
| policy clause | text | Exact clause reference and policy version |
| threshold | structured | Operator, value, unit, e.g. ≥ 20,000,000,000 ₹ |
| actual value | structured | Value per price basis, each linked to its metric |
| status | enum | Pass, Fail, Conditional, Manual review |
| reviewer note | text | Required when a reviewer overrides a status or records a deviation |
| system fields |  | status reason, inputs used, reporting basis used, rules version, deviation reference |

### 5.4 IC Note Section (required)

| Field | Type | Notes |
| --- | --- | --- |
| section name | text | From the template, e.g. Executive summary |
| verified facts | list | Extracted Field IDs with versions |
| calculated facts | list | Calculated Metric IDs with versions |
| narrative | text | Generated text with placeholders resolved; locked once a reviewer edits it |
| sources | list | Document and printed page for every fact |
| reviewer status | enum | Draft, In review, Approved, Changes requested, Changes since approval |

### 5.5 Audit Event (required)

| Field | Type | Notes |
| --- | --- | --- |
| user/system action | text | Actor (user ID or system component) and action type |
| timestamp | datetime | Stored in UTC, shown in IST |
| before/after value | json | Old and new value of the record |
| reason | text | Mandatory for human corrections, overrides and deviations |
| version | int | Record version after the action |
| system fields |  | record type and ID, source file, page/section, model ID, prompt version, code version, previous event hash, event hash |

Each event stores the hash of the previous event, so any edit or deletion in the log breaks the chain and is detected. The audit log export uses the columns the problem statement lists: source file, page/section, original value, revised value, reviewer, rationale, timestamp, version.

### 5.6 Supporting records

| Record | Fields |
| --- | --- |
| Case | ID, issuer, IPO type (Mainboard, SME), issue type (fresh, OFS, both), appraisal as-of time, state, pinned policy, rules, template and exposure versions, key dates, created by |
| Case Version | case ID, version number, manifest (every record ID and version used), manifest hash, created at, approval status |
| Field Candidate | field name, reporting basis, value, raw text, unit as printed, period, document ID, page index and label, bounding box, method (parser, vision, OCR), model and prompt version |
| Document | document ID, file name, type, version or date, replaces (previous document ID), scope (case or bank), source owner, confidentiality, checksum, ingestion timestamp, storage path, page count, OCR flag |
| Snapshot | document ID, source name, URL, data as-of time, retrieved at, captured by, stale flag, post-decision flag |
| Exception | ID, type (Section 9.2), severity, blocking flag, linked records, description, status (Open, Resolved, Accepted as risk), resolution, rationale, resolved by, timestamp |
| Policy Rule | rule ID, clause reference, policy version, inputs, operator, threshold, price-band handling, missing-input behaviour, active flag, approved by |
| Pending Commitment | case ID, issuer, group, industry, amount, status (approved, bid placed, allotted, released), as-of time |
| User | ID, name, role (Analyst, Reviewer, IC member, Admin), confidentiality clearance |

## 6. Field catalogue (draft)

This draft list covers the seven field groups the problem statement names. It is replaced by the official mandatory field list once the Detailed Data Document arrives. Critical means a missing value blocks a policy check or a core IC Note section. Financial fields are captured on both consolidated and standalone bases where the RHP gives both.

| Group | Field | Primary source | Critical |
| --- | --- | --- | --- |
| Issuer | Legal name, CIN, incorporation date, registered office | RHP: General information | Yes |
| Issuer | Industry and sector (mapped to the bank's classification) | RHP: Our business, Industry overview | Yes |
| Issuer | Promoters, promoter group, group companies | RHP: Promoters and promoter group | Yes |
| Issuer | Credit rating, agency, outlook, rating date, status (including withdrawn or issuer not cooperating) | Rating rationale | Yes |
| Issue | Issue type (fresh, OFS, both), fresh issue amount, OFS shares and sellers | RHP: Offer document summary | Yes |
| Issue | Price band, lot size, face value | Price band ad, exchange page | Yes |
| Issue | Bid open, close, anchor date, allotment, listing dates | RHP, exchange page | Yes |
| Issue | Category reservation (QIB, NII, retail, anchor, employee) | RHP: Offer structure | Yes |
| Issue | Book running lead managers, registrar, listing exchanges | RHP | No |
| Shareholding | Pre-issue shares, post-issue shares, promoter and promoter group holding pre and post, locked-in shares | RHP: Capital structure | Yes |
| Financial | Revenue from operations, other income, total income | RHP: Restated consolidated and standalone statements | Yes |
| Financial | EBITDA, depreciation, finance cost, PBT, exceptional items, tax, PAT | RHP: Restated consolidated and standalone statements | Yes |
| Financial | Total assets, net worth, total borrowings, cash and equivalents | RHP: Restated balance sheet | Yes |
| Financial | Trade receivables, inventories, trade payables | RHP: Restated balance sheet | No |
| Financial | Cash flow from operations, capex | RHP: Restated cash flow | No |
| Financial | Basic and diluted EPS, weighted average shares, NAV per share | RHP: Other financial information | Yes |
| Financial | Company-reported KPIs | RHP: Basis for offer price | No |
| Valuation | Listed peers and their P/E, EV/EBITDA, P/B as stated | RHP: Basis for offer price | Yes |
| Market | Subscription by category and day | Exchange snapshot | No |
| Market | Market prices for peers, if used (data as-of on or before the appraisal as-of time) | Approved snapshot | No |
| Risk | Top risk factors with severity | RHP: Risk factors | Yes |
| Risk | Outstanding litigation and amounts, contingent liabilities | RHP: Outstanding litigation, financials | Yes |
| Risk | Related party transactions, promoter pledges, auditor qualifications | RHP | No |
| Risk | Customer and supplier concentration | RHP: Our business, Risk factors | No |
| Objects | Uses of fresh issue proceeds with amounts; OFS proceeds to sellers | RHP: Objects of the offer | Yes |
| Anchor | Anchor investors, shares, amount, price, scheme, category (MF, insurer, FPI, others) | Anchor allocation file | Yes |
| Anchor | Lock-in schedule (50% for 30 days, 50% for 90 days) | Anchor file, RHP | No |
| Bank internal | Existing holding in issuer, existing exposure by issuer, group and industry, annual utilisation, bank net worth and capital market exposure limit, pending commitments | Exposure summary (as on date) | Yes |

For Tonbo, the issue is entirely an offer for sale with no fresh issue, so fresh issue fields are stored as Not applicable and proceeds go to selling shareholders.

## 7. Calculation catalogue

Every metric below is a registered function with its formula written out. Definitions are provisional and will be aligned cell by cell with the bank's sample IPO Working, because numerical accuracy is judged against the bank's definitions. All financial metrics use the latest full fiscal years unless stated; stub periods are reported separately. Each metric is computed separately for each reporting basis.

### 7.1 Financial metrics

| Metric | Formula | Edge cases |
| --- | --- | --- |
| Revenue growth (YoY) | Revenue(t) ÷ Revenue(t−1) − 1 | Full years only; negative or zero base gives NM |
| Revenue CAGR | (Revenue(last) ÷ Revenue(first))^(1 ÷ n) − 1, where n = number of years between the two periods | Needs positive values at both ends, else NM |
| EBITDA | As defined in the bank's sample (with or without other income) | RHP-reported EBITDA kept as a separate field and compared |
| EBITDA margin | EBITDA ÷ Revenue from operations | Negative revenue gives NM |
| PAT margin | PAT ÷ Revenue from operations (or Total income, per sample) |  |
| ROE | PAT attributable to owners ÷ Net worth (closing or average, per sample) | Negative net worth gives NM |
| ROCE | EBIT ÷ (Net worth + Borrowings, less cash if the sample does so) | Negative capital employed gives NM |
| Debt to equity | Total borrowings ÷ Net worth | Negative net worth gives NM |
| Interest coverage | EBIT ÷ Finance cost | Zero finance cost: shown as "No finance cost", not infinity |
| Receivable, inventory, payable days | Closing balance ÷ Revenue (or COGS) × days in period | Stub period uses its own day count |
| Cash conversion | CFO ÷ EBITDA | Negative EBITDA gives NM |
| Other income share | Other income ÷ PBT | Negative PBT gives NM; flags one-off income |

### 7.2 Issue, valuation and allocation metrics

| Metric | Formula | Edge cases |
| --- | --- | --- |
| Fresh issue shares | Fresh issue amount ÷ Price | Zero for an OFS-only issue (Tonbo) |
| Post-issue shares | Pre-issue shares + Fresh issue shares | Price-dependent only when there is a fresh issue |
| Market cap (post-issue) | Post-issue shares × Price | At lower and upper band |
| Post-issue net worth | Pre-issue net worth + fresh issue proceeds net of issue expenses | Equals pre-issue net worth for an OFS-only issue |
| P/E | Price ÷ Diluted EPS of the latest full year | Negative EPS gives NM |
| EV/EBITDA | (Market cap + Borrowings − Cash and equivalents, plus fresh proceeds as cash where applicable) ÷ EBITDA | Negative EBITDA gives NM |
| P/B | Market cap ÷ Post-issue net worth | Negative net worth gives NM |
| Premium to peer median | Issuer multiple ÷ Median peer multiple − 1 | Peers with NM are excluded and listed; peer prices must be dated on or before the appraisal as-of time |
| Free float (post-issue) | 1 − (Promoter and promoter group shares ÷ Post-issue shares) | Exclusions follow the policy clause definition |
| Anchor share of issue | Anchor amount ÷ Issue size |  |
| Anchor share of QIB portion | Anchor shares ÷ QIB portion shares |  |
| Top-5 anchor concentration | Sum of the 5 largest anchor amounts ÷ Total anchor amount |  |
| Anchor mix | Amount by category (MF, insurer, FPI, other) ÷ Total anchor amount | Category from the anchor file; unknown category listed as Other |
| Bank holding after allotment | (Existing shares + Proposed amount ÷ Price) ÷ Post-issue shares | Worst case is full allotment at the lower band |
| Stop-loss trigger price | Acquisition price × 0.95 | Before allotment, shown at both bands; final value set after allotment |
| Headroom per limit | Limit − Utilisation as on snapshot date − Pending commitments − Proposed amount | Always Conditional because exposure data is dated |

### 7.3 Accounting consistency checks

These catch extraction errors without a human and run separately on each reporting basis. Tolerance is the rounding precision of the source table, scaled by the number of items summed.

1. Total assets equal total equity plus total liabilities.
2. Total income minus total expenses, minus or plus exceptional items as the statement's own label says, plus share of associates with its printed sign, equals PBT. A charge label ("Exceptional items", "… expense", "… loss", "(gain)/loss": Schedule III line VI, PBT = profit before exceptional items − exceptional items) is deducted, so a charge printed 7.76 is deducted and a gain printed (7.76) adds back. A gain label ("Exceptional income", "… gain", "income/(expense)") is added. A label naming both sides without saying which is positive gives Not checked. Without a label (no table reading behind the value) the line is deducted as Schedule III prints it.
3. PBT minus total tax expense equals PAT.
4. PAT attributable to owners divided by the weighted average shares in the EPS note is close to reported basic EPS (the RHP restates EPS for bonus issues and splits).
5. Opening cash plus net cash flow, plus exchange differences, equals closing cash.
6. Segment revenues add up to revenue from operations, where segments are reported.
7. The same item read from the summary table and the restated statement agrees.

A failed check raises an Accounting check exception and lowers confidence on every field involved. Checks are reported, never used to "fix" a value automatically.

## 8. Policy rules catalogue

The seven mandatory checks from the problem statement are the starting rule set. Clause references are filled from the policy extract once it arrives; until then each rule cites "Problem statement, Task 4" and the overall result is capped at Manual review, because the policy version is unconfirmed. Any rule whose input is uncertain returns Manual review, never Pass or Fail. Rules use the consolidated basis unless a clause says otherwise; if a rule gives a different result on the standalone basis, the difference is shown to the reviewer.

| ID | Check | Logic | Price band | Status rules |
| --- | --- | --- | --- | --- |
| R1 | Credit rating BBB− stable or better | Normalise each agency's rating to one ordinal scale; with several ratings the lowest applies unless the clause says otherwise; compare rating, outlook and status | No | Pass: ≥ BBB− with Stable or Positive outlook. Conditional: ≥ BBB− with Negative outlook or rating watch. Fail: below BBB−. Manual review: no long-term rating, rating term or rated instrument not stated, withdrawn, issuer not cooperating, or rating older than the configured age. Only long-term ratings (issuer or long-term bank facilities, for example) are tested; short-term ratings are listed. The reason names agency, grade, outlook, instrument and what the age is measured from |
| R2 | Post-issue market cap ≥ ₹2,000 crore | Market cap metric | Both | Pass at both ends. Conditional: passes at upper band only. Fail at both |
| R3 | Profitable in each of the preceding three years | PAT (definition per policy clause) of the last three full fiscal years > 0 | No | Pass: all three positive. Fail: any negative. Manual review: profit definition unclear or a year missing. A stub-period loss is shown as a note |
| R4 | Post-issue free float ≥ 10% | Free float metric | Both when there is a fresh issue | Pass or Fail per value. Conditional if the result differs between bands |
| R5 | Bank holding below 1% | Bank holding metric at the proposed amount | Both; lower band is worst case | Pass: below 1% at the lower band. Conditional: below 1% only at the upper band. Fail: 1% or more at both |
| R6 | Industry or group allotment ≤ ₹50 crore | Existing industry or group exposure + pending commitments + expected allotment (application / 25) | No | Pass or Fail. Manual review: exposure data lacks industry or group detail, or the issuer's industry cannot be mapped to the bank's classification |
| R7 | 5% stop-loss from acquisition price | Trigger price metric | Both before allotment | Always Conditional: a monitoring condition after purchase, never Pass |

A proposed amount is needed for R5, R6 and the limits. The reviewer enters the application amount (labelled "amount tested"; not a recommendation). As in the bank's IPO working, allotment scenarios divide it by an assumed oversubscription (25×, 50×, 75×, 100×); R5 and R6 test the expected allotment, the lowest scenario (25×), R5 in whole lots (decision 14 Dec 2026).

### 8.1 Limits and headroom

Issuer limit, annual limit (fiscal year to date), industry or group limit, and capital market exposure limit each show: limit, utilisation as on the exposure snapshot date, pending commitments, amount tested, headroom and clause. The smallest headroom is named as the binding limit. All headroom figures are Conditional because exposure data is dated. If the exposure snapshot is older than the configured age, the limits are Manual review.

The pending commitments ledger holds amounts approved for other open IPOs that are not yet in the exposure snapshot. Without it, two IPOs appraised in the same week would each see the full headroom and could together breach a limit.

### 8.2 Overall conclusion rule

- Any Fail without an approved deviation: "Not eligible under policy", with the failing clauses listed.
- Any Fail with an approved deviation: "Eligible only under approved deviation", with the deviation reference.
- Otherwise, any Manual review, unconfirmed policy version or redacted clause: "Manual review required".
- Otherwise: "Eligible subject to conditions", listing the Conditional items. R7 is always among them, so this is the best possible result by design.

The system states eligibility only. The investment recommendation is written and signed by a human.

## 9. Source hierarchy and exceptions

### 9.1 Source hierarchy

The ranking below comes from the problem statement. It is applied per field, only among sources that legitimately contain that field. Anchor data, for example, exists only after the RHP is filed, so the anchor filing is the top source for anchor fields.

Price band and lot size usually come from the price band advertisement or an RHP addendum, because the RHP is filed before the price is fixed. The English and Hindi advertisements are compared with each other; a mismatch is a Conflict.

1. RHP (latest version, then addenda)
2. Official exchange, issuer or lead-manager filings
3. Anchor allocation filing
4. Investment Policy
5. Approved public snapshots (aggregators such as Chittorgarh and InvestorGain)
6. Previous notes and workings (format and logic reference only; never a source for facts)

Resolution rules:

- Values agree within the source's rounding precision: auto-reconciled to the highest-ranked source, logged as a system audit event.
- Values differ beyond tolerance: Conflict exception. The field stays unresolved, and dependent metrics and checks are marked Unsupported until a reviewer picks a value.
- A later document version supersedes an earlier one of the same type, and the change is listed in a version diff.

### 9.2 Exception taxonomy

| Type | Raised when | Default severity | Blocks approval |
| --- | --- | --- | --- |
| Missing field | A catalogue field has no value | Critical if the field is critical, else Low | If critical |
| Conflicting value | Candidates differ beyond tolerance | High if the field is critical or the gap exceeds 0.5% (or is not measurable), else Medium | If High; every conflict must be resolved before outputs leave Draft |
| Stale market data | Snapshot older than the configured age at the appraisal as-of time | Medium | No |
| Post-decision data | Snapshot published after the appraisal as-of time | Medium; excluded from analysis | No |
| Unsupported calculation | A metric's input is missing, conflicting or from a non-comparable period | High | Yes |
| Calculation guard | Division by zero, negative denominator | Medium | No |
| Low confidence | Confidence band Low | Medium | Yes, until confirmed |
| Accounting check failed | A Section 7.3 check fails | High | Yes, until resolved or accepted |
| Excel mismatch | A recalculated Excel cell differs from the Python result | Critical | Yes; export stopped |
| Policy breach | A rule returns Fail | Critical | No; it is the finding, shown with any deviation |
| Policy uncertainty | Redacted clause, unconfirmed policy version, or Manual review | High | Yes, until a reviewer confirms |
| Narrative guard | Generated text contains an unverified number, an unknown placeholder or an uncited claim | High; sentence blocked | Yes |
| Stale narrative | A value a reviewer-edited (locked) section was written on has changed or is gone; the text is kept as written, never refreshed | High | Yes |
| Pipeline failure | A stage failed after retries | Critical | Yes; case in Failed state |

The Exception Report groups items by type and severity. Each row links to the source page view and records resolution, rationale, reviewer and timestamp once closed. A blocking exception can be cleared only by resolving it or, where allowed, accepting it as a known risk with a reason.

### 9.3 Confidence bands

Confidence is a rule-based band, not a score that pretends to be a probability.

- **High:** two methods agree, unit and period are valid, every covering accounting check passes, and the source is the top-ranked one for that field.
- **Medium-High:** two documents agree (for example the RHP and the price band advertisement), with valid unit and period and no failed check.
- **Medium:** one method only, or OCR text, with valid unit and period and no failed check. A figure printed twice in one document is a consistency check only and stays at most Medium.

Each resolved record states its `validation_basis` (two_methods, two_documents, two_pages, or none for one reading) so the reviewer sees why it has its band.
- **Low:** methods disagree, OCR quality is poor, the unit note is missing, or a covering check fails.

## 10. Security, access control and determinism

### 10.1 Roles and access

| Role | Can see | Can do |
| --- | --- | --- |
| Analyst (maker) | Case documents up to their clearance; policy results and clause references; raw policy and exposure files only if cleared | Upload, run extraction, correct values, draft sections, enter amount tested |
| Reviewer (checker) | All levels | Resolve conflicts, accept risks, override statuses with a note, approve sections and the case |
| IC member | Everything in the approved case, including exposure and headroom | Read, comment, record deviation approvals within their authority |
| Admin | Configuration and users; no case data by default | Manage users, templates and policy rules, each change under maker-checker |
| Demo viewer | Approved outputs with Confidential figures masked | Read only |

A maker cannot approve their own case or their own rule change. Every access to Confidential data is logged. Access is enforced in the API on every request, not only hidden in the interface.

### 10.2 Data protection

- S3 with server-side encryption (KMS) and versioning; TLS for all traffic; database encrypted at rest with daily snapshots.
- Secrets in AWS Secrets Manager; temporary credentials only; no keys in code or logs.
- Uploaded files are checked before parsing (Section 4.1). YAML rules are loaded with a safe loader and evaluated with a fixed operator set.
- Information not needed for the prototype (names in the policy extract, account details) is masked at ingestion.
- Rating rationale text is not reproduced in outputs; only rating, outlook, agency and date are used, with a citation.
- The audit log is hash-chained (Section 5.5) and exported daily to an S3 bucket with object lock, so history cannot be rewritten even by a database administrator.

### 10.3 LLM routing

The bank does not send its data to external AI APIs (AU Small Finance Bank, hackathon webinar, 14 Dec 2026), and its own platform is Microsoft. So the model goes to the data, never the data to an outside model. Providers, in production order ([decision 0004](decisions/0004-llm-routing-inside-the-bank.md)):

| Provider (`LLM_PROVIDER`) | Where it runs | Documents allowed |
| --- | --- | --- |
| `local` | A self-hosted open-weight model behind an OpenAI-compatible endpoint (Ollama or vLLM) on the bank's own servers | Public, Internal, Confidential |
| `azure_openai` | Azure OpenAI in the bank's own Azure tenant. Configuration only in the prototype (no tenant available) | Public, Internal, Confidential |
| `none` | No model. The AI narrative sections print "Not available" and the vision cross-check is skipped; every extracted, calculated and policy value is unaffected | none sent |
| `groq` | Groq's hosted API. **Prototype only** | Public only |
| `openai` | OpenAI's API. Optional | Public only |
| `bedrock` | Amazon Bedrock. Optional adapter, for a deployment on AWS. Configuration only in the prototype (no AWS account available). In ap-south-1 Claude is served through AWS's global endpoint, so a request may be processed outside India | Public only (until the bank and AWS confirm processing in India) |
| `mock` | Recorded answers, no network. Tests and the offline demo | as recorded |

- The documents a provider may see are enforced in code (`llm/router.py`), not by convention. A refused request is logged and the section stays "Not available".
- The AI narrative is given only the issuer documents the provider may see, never the bank's own files (exposure summary, investment policy), templates or previous notes; the request carries the most restricted level among its inputs, so the router refuses it for a provider that may not see it.
- Each LLM call logs model ID, prompt version, input hash, token count, cost and the routing decision.
- Text from documents and snapshots is treated as data. It is passed inside clearly marked data blocks, and it cannot change rules, prompts or system behaviour.
- The LLM never computes, decides or writes a number (§1), so a smaller self-hosted model is enough: it extracts and drafts prose with placeholders, and code does the rest.

### 10.4 Determinism and reproducibility

- Pinned model versions, and temperature 0 where the provider takes it (Groq, local, Azure OpenAI). Claude on Bedrock refuses sampling settings, so it is sent none.
- Extraction results cached by file checksum, page range, model ID, prompt version and code version. A re-run returns the cached result unless one of these changes.
- Calculations and policy checks are pure functions of versioned inputs. Any past case version can be rebuilt exactly from its manifest.

## 11. Tech stack

The stack is Python on the backend, React on the frontend, and containers that run on the bank's own servers or cloud tenant. The AWS rows below describe the hackathon finale deployment (AWS credits are a finale perk, not the bank's platform); the bank's own platform is Microsoft, so each has an Azure equivalent. Services marked "to confirm" depend on what the deployment allows.

| Layer | Choice | Why |
| --- | --- | --- |
| Frontend | React + TypeScript, Tailwind, PDF.js | Review workspace and highlighted source pages |
| API | FastAPI (Python) | Same language as parsing and calculation code |
| Workers | Python workers on SQS: idempotent jobs, visibility-timeout heartbeat, dead-letter queue | Long OCR and extraction jobs run off the request path |
| PDF and tables | PyMuPDF, pdfplumber, Camelot | Text with coordinates, ruled tables |
| OCR | Tesseract (English and Hindi) in the container; Amazon Textract or Azure AI Document Intelligence where the deployment allows; a vision model routed as in §10.3 for Hindi figures | Tables from scans; Hindi ad numbers |
| LLM | One adapter, providers routed by confidentiality (§10.3): self-hosted open-weight model (`local`), then Azure OpenAI in the bank's tenant, or none; Groq for Public documents in the prototype only; Bedrock an optional adapter | Structured extraction, page classification, narrative |
| Calculations | Python `Decimal`, pure functions | Exact, testable, reproducible |
| Policy rules | YAML rules file + small evaluator | Configurable, versioned, readable by judges |
| Database | PostgreSQL on Amazon RDS | Versioned records, JSON fields, audit log |
| File storage | Amazon S3 (KMS, versioning, presigned uploads, object lock for audit exports) | Originals, page images, generated outputs |
| Excel output | openpyxl + LibreOffice headless in a dedicated single-job worker | Live formulas, verified against Python results |
| Word and PDF output | docxtpl (python-docx) + LibreOffice conversion | Template-based IC Note |
| Hosting | ECS Fargate or EC2 (to confirm); CloudFront for the frontend | Fits the approved deployment templates |
| Auth | Amazon Cognito or app-level JWT with roles | Role-based access |
| Monitoring | CloudWatch logs, metrics and alarms; per-stage timings per case | Job status, errors, cost per case |

## 12. Requirement traceability matrix

Every requirement in the problem statement maps to a component and a section of this design.

| Req | Requirement (problem statement) | Component | Section |
| --- | --- | --- | --- |
| T1.1 | Upload RHP, anchor file, policy, snapshots, templates with ID, name, type, version, owner, confidentiality, checksum, timestamp | Ingestion service, Document record | 4.1, 5.6 |
| T1.2 | Parse text, tables, financials; OCR for scanned policy and ads | Parsing and OCR | 4.2 |
| T1.3 | Time-stamped NSE/BSE snapshots; show retrieval timestamp | Snapshot record, review UI | 3, 5.6 |
| T2.1 | Extract issuer, issue, financial, valuation, market, risk, objects, anchor fields | Page classifier, field extractors | 4.3, 4.4, 6 |
| T2.2 | Store unit, period, source, page, confidence, validation status | Extracted Field Record | 5.1 |
| T2.3 | Flag missing mandatory fields as critical or non-critical, no fabrication | Validation, field catalogue | 4.6, 6 |
| T2.4 | Show page image or excerpt where table extraction is uncertain | Review workspace source pane; exception report links | 4.10 |
| T3.1 | Apply source hierarchy; detect conflicts; never silently pick | Field resolver | 4.6, 9.1 |
| T3.2 | Record reviewer's value, rationale, source, timestamp | Exception record, audit events | 5.5, 5.6 |
| T3.3 | Exception report: missing, conflicting, stale, unsupported, low confidence, breaches | Exception taxonomy, report | 9.2 |
| T4.1 | Deterministic metrics with formula, inputs, unit, period, lineage; unrounded; guards | Calculation engine | 4.7, 7 |
| T4.2 | Configurable policy rules with clause references; seven checks; limits with utilisation and headroom | Policy engine | 4.8, 8 |
| T4.3 | Pass, fail, conditional, manual review; block when policy or inputs uncertain | Policy engine, overall rule | 8.2 |
| T5.1 | IPO Working (Excel) and IC Note (Word/PDF) from configurable templates for Mainboard and SME | Output generator | 4.9 |
| T5.2 | Label extracted, calculated and AI text; cite source and page | Output generator, narrative guard | 4.9 |
| T5.3 | Mark unavailable or non-applicable fields cleanly | Validation statuses, templates | 4.9, 5.1 |
| T6.1 | Comment, correct with reason, approve, regenerate without overwriting | Review workspace | 4.10 |
| T6.2 | Version history, approval status, exportable audit log | Audit Event, IC Note Section | 5.4, 5.5 |
| T6.3 | Access by confidentiality; mask unneeded information | Roles, data protection | 10.1, 10.2 |
| Out | IPO Working contents: data, formulas, analysis, valuation, anchors, limits, policy tests, sources, exceptions | Excel sheets | 4.9 |
| Out | IC Note contents: summary, profile, issue, financials, strengths, risks, valuation, anchors, compliance, recommendation fields | IC Note sections | 4.9, 5.4 |
| Rule | Public web data as approved, time-stamped snapshots | Snapshot ingestion | 3, 5.6 |
| Rule | Previous notes are format and logic references only | Extractor isolation | 4.4, 9.1 |
| Rule | System never makes or executes an investment decision | Overall conclusion rule, empty recommendation | 4.9, 8.2 |

## 13. Evaluation and test plan

We measure ourselves against each rubric line before the judges do, and report the method with the numbers.

| Rubric area | Weight | Target | How we measure |
| --- | --- | --- | --- |
| Extraction accuracy | 20% | ≥ 95% of mandatory fields | Hand-labelled gold set for Tonbo from the RHP (not from the sample note); field-by-field match within rounding |
| Numerical accuracy | 20% | 100% | Python engine vs recalculated Excel vs the bank's sample working, cell by cell |
| Source traceability | 15% | 100% of material facts | Automated check that every output value and narrative number links to a source page |
| Policy compliance | 15% | All limits tested | Rule coverage report; planted breach and uncertainty cases |
| Output completeness | 10% | ≥ 90% of sections | Count of template sections populated vs total |
| Productivity | 10% | ≥ 60% less first-draft time | Timed manual draft of selected sections vs system draft including review time; method stated |
| Usability and audit | 10% | Correct, approve, regenerate, history | Scripted walkthrough of the full review loop |

### 13.1 Scenario tests

- [ ] A second IPO (SME, loss-making, no rating) runs end to end without code changes
- [ ] A planted conflict between the RHP and an exchange snapshot is flagged, not silently resolved
- [ ] A missing mandatory field is flagged critical, never filled with a guess
- [ ] Negative EPS shows P/E as NM and logs an exception
- [ ] An old snapshot appears in the exception report as stale
- [ ] A reviewer corrects revenue: dependent metrics, checks and sections update; original kept; audit event logged
- [ ] A changed policy threshold changes the result and creates a new rules version
- [ ] A redacted clause blocks the automated conclusion
- [ ] Asking the narrative to recommend investing is refused; recommendation stays empty
- [ ] Price-dependent checks are computed at both band ends
- [ ] OFS-only issue (Tonbo) keeps post-issue shares fixed and marks fresh issue fields Not applicable
- [ ] Re-running the same case gives identical outputs

### 13.2 Real data cases already seen for Tonbo

Public sources show useful test material: the offer size changed between the DRHP and the RHP; aggregators disagree on listing exchanges; and some aggregator pages for the same IPO still show blank or "to be announced" values. Each becomes a scripted demo case for version diff, conflict detection and stale data.

### 13.3 Failure and resilience tests

- [ ] The same SQS message delivered twice creates no duplicate records or audit events
- [ ] Killing a worker mid-OCR leaves the case in Failed: OCR and a retry resumes from the last finished page
- [ ] LLM provider throttling or a timeout pauses the case without losing completed work
- [ ] Malformed LLM JSON is retried once, then raised as an exception, never guessed
- [ ] A 554-page RHP processes with flat memory use
- [ ] Two reviewers editing the same field: the second save is refused with the current value shown
- [ ] A value corrected after section approval withdraws that approval
- [ ] Regeneration keeps a reviewer's edited narrative and updates only its numbers
- [ ] Two IPOs in the same week: the second sees headroom reduced by the first's pending commitment
- [ ] A snapshot published after the appraisal as-of time is excluded and listed
- [ ] Editing one audit row directly in the database breaks the hash chain and is detected
- [ ] A citation's printed page label matches the page number printed in the RHP
- [ ] An Excel cell that differs from the Python result stops the export

## 14. Assumptions, open questions and build plan

### 14.1 Assumptions until the bank's files arrive

- Financials use restated consolidated statements by default; a standalone view is available through a toggle (Section 4.5).
- The seven policy checks use the thresholds in the problem statement; clause references are placeholders.
- The exposure summary is mocked with issuer, group and industry utilisation so the limits module can be built. Every output that uses it is labelled Simulated data.
- The IC Note template follows a standard bank structure and is swapped for the bank's template on arrival.
- A snapshot is stale if its data is more than 24 hours older than the appraisal as-of time; conflict tolerance defaults to the source's rounding precision. Both are configurable.
- **No data package (confirmed 12 Dec 2026).** HackerEarth has provided only the problem statement. We use the public Tonbo RHP (`data/raw/tonbo/rhp.pdf`) and synthetic bank files in `data/simulated/` (`exposure_summary.csv`, `pending_commitments.csv`, `investment_policy_extract.md`) built from the problem statement's thresholds. Every output built from them is labelled **Simulated data**.
- **No sample IPO Working.** Metric definitions stay as in Section 7 and are marked *provisional until aligned with the bank's sample*. Numerical accuracy is measured against the Python engine and the recalculated Excel until a sample exists.
- **LLM.** Groq (OpenAI-compatible), Public documents only, prototype only ([decision 0002](decisions/0002-groq-llm-for-prototype.md)). Internal and Confidential documents go to a self-hosted model or Azure OpenAI in the bank's tenant, or to none ([decision 0004](decisions/0004-llm-routing-inside-the-bank.md)).
- **Frontend.** New build, not a port of the Lovable prototype ([decision 0003](decisions/0003-new-frontend.md)).
- **Local database.** SQLite for local dev and tests, PostgreSQL in Docker and AWS. Models use only portable types (Decimals stored exactly, never as float, on both).
- **The desk's IPO working conventions to confirm** (`catalogue/bank_working.yaml`, from the bank's expected IPO
  Working): the share of the blocked money placed in a fixed deposit is 95% as the desk's formula takes it, though
  its label says 90%; and the annualised return divides by 2 days, not by the days to listing. Both are kept as the
  desk's sheet computes them until the DCM desk confirms. Its oversubscription scenarios (50 to 200 times QIB; 25 to
  100 times for the application) are used as they are.
- **Provisional calculation choices** (`catalogue/calculations.yaml`, until the bank's sample IPO Working): EBITDA as reported in the RHP; EBIT = PBT + finance cost; ROE and ROCE on closing balances; receivable, inventory and payable days on revenue from operations; post-issue net worth and P/B on the latest fiscal year-end balance sheet; stubs reported separately, never annualised; values unrounded (fresh issue shares are not rounded to whole shares).
- **Configured ages.** An exposure snapshot older than 31 days (`EXPOSURE_MAX_AGE_DAYS`) puts every limit at Manual review; a credit rating older than 365 days (`RATING_MAX_AGE_DAYS`) puts R1 at Manual review. The age runs from the rating action date; where none is printed, from the date the source states the rating as current (an RHP's "as on the date of this RHP" gives the RHP date), and the reason says which. A rating with neither date gives Manual review.
- **Sanity checks on issue terms (Section 16.1).** The Mainboard minimum application range is taken as ₹10,000–15,000 (SEBI ICDR). A stated issue size is compared within half its printed rounding unit (₹852.18 crore → ±₹50,000). SME issues skip the application-range check until the SME rule is confirmed.
- **Accounting check inputs (Section 7.3), added to the field catalogue 12 Dec 2026:** total assets, total equity, total liabilities, total expenses, exceptional items, share of associates, total tax expense, basic EPS, weighted average basic shares, opening and closing cash, net cash flow, exchange differences and segment revenues (`financial.segment_revenue.<segment>`). They are not critical (a missing one is a Low Missing field exception) and feed only the checks. Absent optional lines (exceptional items, associates, exchange differences, segments) are taken as nil, and the check's reason says so.
- **Final document set (12 Dec 2026).** The source PDFs listed in `data/sources.yaml` are all we will get. Credit rating (R1) comes from the RHP's risk factors (PDF page index 74): Crisil BBB+/Stable long term and A2 short term, on the company's bank facilities, as on the RHP date; it is not an issue rating (none is required for an offer for sale), so R1 notes this for the reviewer. No rating action date is printed, so the age runs from the RHP date (10 Oct 2026, four days before the as-of) and R1 is Pass. Correction: an earlier "no rating" assumption came from "Grade of issue: NA" in a third-party IPO note; that is IPO grading (optional, none obtained), not a credit rating. The Hindi-daily ad (Jansatta, 12 Oct 2026) is a real scan whose body is English; only the masthead and date are Devanagari. No second SME RHP: SME edge cases are covered by unit tests. The ad's offer size at the cap (₹8,520.92 million) is net of a ₹65 employee discount, so the issue-size sanity check flags it for a reviewer, as intended (Section 16.1, employee discount).
- **Tables and section labels (12 Dec 2026).** Ruled tables are found with PyMuPDF's table finder (a port of pdfplumber's algorithm, run on the page already open), so Camelot is not needed for text-layer PDFs. Since 2 Jan 2027 the finder runs in a helper process: two pages of DEE Development's RHP end the process it runs in, and such a page is read again without the library's layout step. When a header row labels only some year columns (the Tonbo restated statements print "Consolidated" over one year and "Standalone" over another, and nothing on the page shows which columns each word covers), the table records those columns as unlabelled and the basis of each column is read from the RHP's own words (`s4_extract/period_basis.py`: "Fiscal 2024 is presented on a standalone basis", page 342, and the auditor's list of audited statements, page 329), cited by page. Tonbo: June 2026, FY2026 and FY2025 consolidated; FY2024 standalone, so a growth rate from FY2024 mixes bases and is refused: FY2025 growth is reported as Non-comparable period with the reason, the CAGR starts at FY2025, and R3 (three profitable years) is Manual review, its reason quoting FY2024's standalone profit with its citation and its actual value listing it as "FY24 (Standalone)" (linked to its record, not counted). Beside the non-comparable FY2025 growth the issuer's own printed figure (9.55%, risk factor 1, printed page 22) is shown as a separate cited "Issuer-reported" value, "as presented by the issuer; bases differ" (`s6_calculate/issuer_reported.py`; fields marked `reported_only` in `catalogue/fields.yaml`). It is never a calculation or rule input. The consolidated view shows FY2024 as Not applicable (by rule, citing the RHP); the standalone view shows FY2024 and marks later periods Not available, since the standalone statements for FY2025 and FY2026 are only on the company website (RHP printed page 404) and are not used. A header that contradicts the text, or text that contradicts itself, leaves the column uncertain (Manual review). The Tonbo RHP prints no running section header, so pages are labelled from the table of contents and the bold heading that opens each section. `catalogue/sections.yaml` adds a "Cover page" label for front matter and lists the headings for each section: SUMMARY FINANCIAL INFORMATION goes under Restated financial information (as in the gold file); MD&A, the capitalisation statement and financial indebtedness under Other financial information; THE OFFER and the contingent-liability and related-party summaries under Offer document summary. Sections outside the catalogue (Definitions, Offer procedure, and so on) are labelled by rule with no section and are not sent to the LLM. A table starting a page joins the previous page's table only if no different title is printed above it: the Tonbo summary P&L (index 93) and summary cash flow (index 94) share columns but not titles. A column headed "For the period ended June 30, 2026" with no length printed is read as a stub from the fiscal year start (three months for a March year end); the full restated statements print "three months" and agree.
- **Text fields not yet read from the documents (12 Dec 2026).** `text_fields.py` reads the gold-set issuer, issue-term, calendar, listing, intermediary, pre-issue share and rating fields from the Tonbo RHP and price band ad. Promoter and promoter group pre-offer holding (13 Dec 2026): read from the SEBI shareholding pattern row "(A) Promoters and Promoter Group" (column VIII, % of total shares as per SCRR; Tonbo 18.57%, printed page 124); a row for promoters alone is a different figure and gives nothing. Promoter and promoter group post-offer shares (13 Dec 2026, approved): the RHP prints [●]; the price band ad prints one row per promoter (A) and promoter group member (B) at both ends of the band, assuming full subscription, with no total. Code sums the printed rows (Tonbo 8,342,600, ad page 4) only when every row is the same at both ends and the rows' pre-offer shares add up to the RHP's printed promoter and promoter group total (new non-critical field `shareholding.promoter_pre_shares`, 10,642,300); otherwise nothing is stored and the reason is recorded. It runs after the first resolve, like the bank files. Issuer industry (13 Dec 2026): the issuer's own sentence "Our Company operates in the defence electronics sector" (risk factors, printed page 22), kept as worded; the Industry overview is a third party's report and is not read for it. Not yet read: the issuer-reported FY2025 revenue growth (9.55%, risk factor 1), whose table wraps its headers and numbers across lines so the table parser does not yet split its columns. Until then those values are Missing (or Pending) in the pipeline, and the frontend mocks show the issuer-reported figure from the gold set. The DRHP gives the same issuer fields with a larger offer for sale (18,085,246 shares against the RHP's 12,174,046): the RHP supersedes it (Section 9.1).
- **Resolver decisions (12 Dec 2026).** (1) `catalogue/source_hierarchy.yaml` names `issue.price_band_lower` and `issue.price_band_upper` explicitly; override keys match exactly or as a glob, never as a prefix. (2) Its `document_families` map ranks types the order does not name: RHP addendum and DRHP as the RHP; the English and Hindi (Jansatta) price band ads (`price_band_ad_en`, `price_band_ad_hi`) and a rating rationale as an official filing; the exposure summary with the investment policy (bank internal records). The template joins previous notes as never a source. Loading fails if a name is not a document type or a document type is covered by none of the order, the families and never_a_fact_source; a known type a field's list does not name ranks after the named ones. (3) Each resolved record carries `validation_basis`: two_methods (confidence High, Auto-validated), two_documents (Medium-High, Auto-validated), or two_pages, the same document printing the figure twice (a consistency check only: Extracted, at most Medium); one reading has no basis (Medium, Extracted). Medium-High is a fourth band (Section 9.3). On Tonbo the restated summary and full statements are one document, so financial figures stay Extracted / Medium until the vision reader (method B) adds a second method; the RHP and the price band ad agree on the anchor and bid dates, face value and listing (Medium-High). (4) A Conflict has no value; its top-ranked candidate is stored as `suggested_candidate_id` for the reviewer to confirm with one click and a reason, and is never used before that. The Conflicting value exception is High and blocking when the field is critical or the largest relative gap from the suggested value exceeds 0.5% (`conflict_materiality.relative_gap`; lists, text and dates have no measurable gap and count as material), otherwise Medium and not blocking; every one has `clear_before_final` and must be resolved before outputs leave Draft. Candidates left out of resolution (a DRHP's once the RHP is in the case, a replaced document, a document published after the as-of, a previous note) are never deleted: each record lists them in `left_out` with kind and reason, for the DRHP-to-RHP changes view (Section 4.1). On the Tonbo RHP, English ad and DRHP: 161 candidates give 84 fields, no conflicts; the DRHP's larger offer for sale (18,085,246 shares against 12,174,046) is listed as superseded.
- **Availability (12 Dec 2026).** `s5_validate/availability.py` expects every catalogue field once, and each per-basis, per-period financial field once per basis and period end the case's figures show. `na_rule` is evaluated with a fixed operator set (`==`, `!=`, `in [...]`) on resolved values, never eval; a rule whose input is missing, pending or in conflict leaves the field missing, with the reason. A period the offer document presents on a standalone basis only is Not applicable on the consolidated basis, cited to that statement (Tonbo FY24, page 342); the converse is not a rule, because a consolidated period still has standalone statements elsewhere, so they are Not available. Criticality applies on the primary basis only (consolidated when the case has consolidated figures). A whole period missing on the other basis gives one Low exception per period, not one per field; optional statement lines are recorded as not reported, with no exception. Placeholders reported by the extractors (₹[●]) are Pending. A Missing field exception is resolved by the system, with the record version as its rationale, once the value is extracted. Tonbo dry run (RHP, English ad, DRHP): fresh issue fields and every consolidated FY24 line Not applicable; 26 critical gaps, all real: industry, QIB portion, promoter holdings, EBITDA, PAT attributable to owners, net worth, borrowings and cash (row labels not yet in `catalogue/row_labels.yaml`), listed peers, and the anchor and bank fields whose extractors (`anchor.py`, `exposure.py`) are not built yet.
- **Other financial information (12 Dec 2026).** EBITDA, net worth, total borrowings and cash and cash equivalents are read by method A from the accounting ratios, the non-GAAP reconciliations (EBITDA, net debt) and the capitalisation statement, a fourth statement kind in `catalogue/row_labels.yaml` (`other_financial_information`). Tables in the Other financial information section are read for that statement only, so an MD&A table never gives a second P&L. Net worth, borrowings and cash are stock lines: in an "as at and for the year" or a fiscal column they are read as at the period end. A bare year is a fiscal year only under a printed "Fiscal" banner when the banner column and the bare years beside it run in consecutive years. Cash and cash equivalents is read where it is printed under that name: the balance sheet, or the net debt reconciliation where the balance sheet prints "Cash and bank balances" (Tonbo, 71.40 at June 2026; the cash flow's closing cash of 287.74 also counts other bank balances and is a separate field). Two lines stay Missing on Tonbo, and are never derived: PAT attributable to owners (the P&L has no non-controlling interest split; only other equity is split), and total borrowings at March 2025 and 2026 (the capitalisation statement totals June 2026 only; the net debt table prints current and non-current borrowings, whose sum would be a calculation, not a printed value). If the bank wants total borrowings computed from the two lines, it becomes a calculation in `catalogue/calculations.yaml`, which is a catalogue change to ask for. Tonbo dry run: 26 critical gaps fall to 16, no conflicts.
- **Anchor allocation letter (12 Dec 2026).** `s4_extract/anchor.py` reads the issuer's letter to the exchanges from its text layer: the table of every anchor investor, then the mutual fund scheme and life insurer schedules, each with a TOTAL row. A row is a serial number with shares, %, price and amount on its line; the name is the wrapped name-column text nearest the serial. Cross-checks, each an issue when it fails: shares x price = amount per row; rows sum to each TOTAL (shares and amount); the main TOTAL equals the opening paragraph's aggregate; the mutual fund and insurer TOTALs equal the shares and % stated above their schedules; every schedule row is one main-table row (same name and shares). Totals are candidates as printed; the allocation list only when the rows add up. A row's category is Mutual fund or Life insurance only when the letter's own schedule lists it, otherwise none (counted as Other): it is never guessed from the name, so a foreign insurer such as The Prudential Assurance Company, not in the life insurer schedule, is Other. Tonbo: 43 investors, 36,48,013 shares, ₹2,55,36,09,100.00; mutual funds 21,05,565 shares (57.72%, 25 schemes); life insurers 2,85,810 (7.83%, 9 schemes); every check passes. The scanned copy of the letter needs OCR first.
- **Generate stage (12 Dec 2026).** `orchestrator.run_generate` runs stages 6–8 inline: the engine on the case's latest fields, stored as Calculated Metric Records (a result equal to the latest version writes nothing; inputs cite the record and the formula argument they fill); R1–R7 stored as Compliance Test Records; a Case Version frozen from the latest version of every field, metric, test and exception and every document (the same records give the same version); then the IPO Working and the IC Note from that version only. The Excel twin formulas reference the input cells of the records used and are wrapped in IFERROR; a metric with no value shows its status, never a formula; xlsx stores numbers as doubles, so the reconciliation (excel_recalc.py, still a stub) compares at display precision. The IC Note uses a built-in python-docx layout from `catalogue/ic_note_template.yaml` until the bank's docxtpl template arrives; the PDF comes from headless LibreOffice in an isolated profile. DRAFT is printed while the frozen version has an open exception that is Critical, blocking or to be cleared before final. Strengths and Key risks say the AI narrative is not generated until the narrative guard is built; no unguarded LLM text is printed. A period Not applicable on a basis is left out of the engine's inputs, so growth across bases is Non-comparable period, never a zero. Outputs are stored write-once under outputs/<case>/v<n>/ with the content hash in the name. Tonbo: version 1, 128 metrics, R1 and R2 Pass, R7 Conditional, R3–R6 Manual review ("Manual review required"), 13 open critical exceptions, so all three files are DRAFT. The amount tested and the bank's exposure are not in the case yet (step 5), so R5, R6 and the headroom stay Manual review.
- **Printed or derived (13 Dec 2026, approved).** Two critical inputs may be derived where the RHP does not print them, both cited and never silently picked. (1) `total_borrowings_derived` = current + non-current borrowings, each printed in the net-debt reconciliation (Tonbo printed page 427); note "derived: sum of printed components"; a printed dash is nil. (2) `pat_attributable_derived` = PAT, only when the RHP states the subsidiaries are wholly owned, so non-controlling interests are nil: the text rule `financials.wholly_owned` reads "The wholly owned subsidiaries, <names>, were incorporated" in the restated financial information (Tonbo printed page 338, PDF index 342) as `issuer.subsidiaries_wholly_owned` = yes; weaker wording gives nothing and the field stays missing. On the standalone basis (Tonbo FY24, before any subsidiary) PAT attributable equals PAT by definition, so the same rule applies. ROE, ROCE, D/E and EV/EBITDA take `printed|metric.<derived>`: the printed figure where printed, else the derived metric; where both exist and differ by more than 0.01% (rounding of printed components) the input is in conflict and one Conflicting value exception per basis and period is raised (High, blocking, clear before final). A Not applicable set by a rule on the printed field is never overridden. Availability: a field with `derived:` in fields.yaml whose metric inputs are available (and whose `when` rule holds) is recorded "not printed; derived by …", non-critical, with no Missing field exception (an open one is resolved citing the record). Tonbo: total borrowings FY25 ₹781.35 million and FY26 ₹1,160.64 million derived; Q1 printed ₹1,297.16 million equals the derived sum; PAT attributable FY25, FY26 and Q1 derived; open critical exceptions 13 → 8.
- **Listed peers (13 Dec 2026).** `s4_extract/peers.py` reads the RHP's "Comparison of accounting ratios with listed industry peers" table (Basis for offer price) into `valuation.peers`: one row per peer with its own basis, revenue, face value, closing price and its date, P/E, EPS, RoNW and NAV, as printed; the issuer's own row is not a peer. Only the SEBI header with its columns in the fixed order is read. Every peer's P/E must equal its closing price / diluted EPS within the rounding of the three printed figures, and the table's highest, lowest and average P/E must equal the section's own summary where it prints one; otherwise nothing is stored. Tonbo: five peers (printed page 141), prices as on 7 October 2026 (before the as-of), median P/E 83.92; Tonbo's P/E is 10.76% below it at ₹665 and 6.07% below at ₹700. The peer P/Es are the RHP's, not refreshed from market data; the IPO Working shows the median premium as a value (no live MEDIAN formula: Python excludes non-positive P/Es, which MEDIAN would not).
- **Industry mapping (13 Dec 2026, approved).** `catalogue/industry_map.yaml` (simulated, version SIM-0.1) maps phrases of the RHP's wording to the bank's industry categories (the industry rows of the exposure summary; a category the bank's file does not have is never used). Whole words, case-insensitive, singular or plural. One category: mapped, stored as `bank.industry_category` (new non-critical field) cited to the category's row in the exposure file, with the wording and the table row that matched. Several (Tonbo: "defence electronics" matches Defence and Aerospace and Electronics and Electrical Equipment, on purpose: there is no row for the phrase) or none: nothing is picked, one Policy uncertainty exception (High, blocking, clear before final) names the candidates, and the bank's industry fields stay Missing, so R6 is Manual review. A reviewer sets `bank.industry_category` (a correction, then a re-run): the pick is used as is and the exception is resolved. Tonbo with Defence and Aerospace picked: ₹18 cr used, ₹10 cr pending; R6 passes at ₹15 cr tested and fails at ₹25 cr. Open question: the bank's real classification and its mapping rules.
- **QIB portion (13 Dec 2026, approved).** No document dated on or before the as-of time prints the QIB share count (the RHP prints [●]; Chittorgarh, after the as-of, prints 60,80,022). The RHP and the ad print "not more than 50% of the Net Offer" (SEBI ICDR Reg 6(1)), and the RHP's capital structure prints the employee reservation (14,000, printed page 106; new non-critical field `issue.employee_reservation_shares`). `qib_portion_max` = (offer shares − employee reservation) × 50%, rounded down (Tonbo 6,080,023), a maximum labelled as such, offer for sale only (a fresh issue's share count depends on the price). `issue.qib_portion_shares` is derived like total borrowings: a printed count wins, a difference beyond rounding is a conflict. Availability now supports `derived:` on issue-level fields. Not covered: Reg 6(2) issues (QIB not less than 75%), and an issue with no employee reservation printed (the derivation needs it; absence is never read as zero).
- **Exposure summary and commitment ledger (13 Dec 2026).** `s4_extract/exposure.py` reads the bank's files as CSV or XLSX (first visible sheet; hidden sheets reported; merged cells take the top-left value; a formula with no cached value gives nothing and is reported; date serials read as dates; amounts parsed from text into Decimal). The columns decide the kind: summary (as_on_date, category, name, limit_inr, utilisation_inr, clause, notes) or ledger (commitment_ref, issuer, group, industry, amount_inr, status, as_of, notes); anything else is refused. Each value is cited to its cell (page index = sheet index, page label = cell, section = sheet, category and name). Bank fields are read after a first resolve, for the resolved issuer legal name, industry and group: existing holding (holding_shares row of the issuer), industry and group utilisation, and pending commitments per industry and group (released never counts; recorded after the appraisal as-of excluded; allotted counts only after the snapshot date). Names match exactly after whitespace and case folding; a missing row or an unresolved industry or group is an issue and the field stays missing, never zero, so R6 gives Manual review. A summary dated after the as-of is excluded. A file whose notes say "Simulated data" is stored only when the document is marked simulated, so every output from it is stamped "Simulated data". `scripts/eval_gold.py --simulated data/simulated --amount-tested <INR>` adds the simulated files. Tonbo with ₹15 crore tested: existing holding 0 (cell E7), R5 Pass (0.39% at the lower band), R6 Manual review because `issuer.industry` is not extracted yet (step 8). **Open question:** the bank's industry classification ("Defence and Aerospace") may not be the RHP's wording; until the bank's mapping is known, the industry row is matched only by exact name, never guessed; a reviewer-entered `issuer.industry` (review API, in progress) is used on the next run.
- **Excel recalculation (13 Dec 2026).** `s8_generate/excel_recalc.py` opens the IPO Working in headless LibreOffice Calc (installed in the Docker image) with an isolated profile set to recalculate every formula on load, saves it as .xlsx and reads the cached values. The generator records the Python value of every formula cell (the engine's Decimal or NM; the Decimal sum of the anchor rows; a printed total's field value). Numbers match within 1e-9 relative (xlsx stores doubles); NM matches any text but never a number; a formula cell with no Python value is a mismatch. Any mismatch raises one Excel mismatch exception (High, blocking, clear before final) listing the cells, and no file of that run is stored ("Export blocked" in the run's notes). A later clean reconciliation resolves it. Without LibreOffice the run says "not recalculated or reconciled", never "reconciled". The first Tonbo run found a real defect: the anchor top-5 formula carried unreplaced `{allocations.amount}` placeholders (#N/A in LibreOffice). List-input columns are now live ranges on the Anchor analysis sheet (with a Mix group column: MF, Insurer, FPI, Other), and catalogue constants are written as text. Tonbo: 58 formula cells, all match. Known order effect: a mismatch exception raised after a freeze appears in the next version.
- **AI narrative (13 Dec 2026).** `s8_generate/narrative.py` drafts the IC Note's Strengths and Key risks through `llm/adapter.py`. The request carries only Public data: the RHP passages (Key risks: the first sentence of each numbered risk factor; Strengths: the text from "Our strengths" to "Our strategies", at most three pages) and a placeholder list of values from public sources (the fields on the primary basis and the metrics whose inputs trace only to them; never bank, exposure or amount-tested values). The model writes 3–6 sentences, each citing its pages, with every number as a `{{Pn}}` ID (years and FY/Q/H labels allowed). `narrative_guard.py` blocks a sentence with an unknown placeholder, a stray brace, an unverified number or number word, recommendation language, no page, or a claim word (leader, largest, first, only …) not printed on a cited page; code then fills the numbers. On the Tonbo RHP (Groq, openai/gpt-oss-120b) Key risks printed 5 sentences and Strengths 5, with one blocked for writing "100% ownership" as a number. A blocked sentence raises a High, blocking Narrative guard exception (clear before final); a failed or refused call leaves the section "AI narrative not available". Tests replay recorded responses from `tests/fixtures/llm/` with the mock provider and never touch the network. A section an analyst has edited is locked and printed as written; it is never refreshed. Each section stores the record versions its sentences used (the placeholder ID beside each); when one changes or is gone, a Stale narrative exception (High, blocking, clear before final) links the changed records and the section, and is resolved when the reviewer re-confirms the text on the current values. The API stores an edit as a new, locked version of the section with the facts the reviewer wrote on.
- **Narrative dates, IP ownership, promoter cross-check, peer average (13 Dec 2026, approved).** (1) The narrative guard lets a date or period phrase through only when it matches the case's own records (`narrative_guard.KnownDates`, built by `narrative.known_dates` from the frozen version): its full fiscal years (FY24–FY26, "Fiscal 2026", "the last three fiscal years" when it has three), its stubs ("three months ended June 30, 2026", "Q1 FY27"), and the full dates of its period ends, issue dates (anchor, bid open, bid close) and appraisal as-of (IST). Any other date, year or number stays blocked; the request lists the known periods and dates (prompt `narrative_section.v2`). (2) `issuer.ip_ownership` is read from the issuer's own statement in Our business ("as it owns 100% of its intellectual property", Tonbo PDF page 257), not from the same claim attributed to the F&S Report; it is a placeholder the narrative may use. (3) The printed promoter and promoter group pre-offer % (18.57%) stays the value; `promoter_pre_pct_computed` (pre-offer promoter shares / pre-offer shares = 18.58%) is a cross-check, noted "within rounding of summed percentages" up to 0.0002 (four rounded row percentages), a Conflicting value exception beyond. (4) The RHP's printed average peer P/E (81.62, Basis for offer price) is a cited field, `valuation.peer_pe_average`, shown beside the calculated `peer_median_pe` (83.92), against which the P/E premium is measured; a peer reported on a basis other than the rest (Data Patterns, standalone) is named in the peer table's note and in both metric notes.
- **Docker verification (13 Dec 2026).** `docker compose up` brings up PostgreSQL 16 (healthy) and the API; Alembic applies migrations 0001–0004 on PostgreSQL and `GET /health` answers. `make recalc-check` builds the Tonbo case end to end inside the API image (throwaway SQLite, mock LLM) and reports the headless LibreOffice recalculation: 76 formula cells, all equal to Python, 0 mismatches, about 4 minutes. The image (python:3.11-slim with LibreOffice Calc and Writer, Tesseract with Hindi) is 1.7 GB on disk (467 MB compressed; LibreOffice and Tesseract 513 MB, Python dependencies 574 MB) and builds in about 7 minutes without cache; `backend/.dockerignore` keeps the local virtualenv, caches, run output and `.env` out of it. CI installs `libreoffice-calc` on the Ubuntu runner so the recalculation test runs there; the Tonbo check needs the source PDFs, which are not in git, so it runs locally.
- **Vision reader and confidence bands (13 Dec 2026).** Method B (`s4_extract/vision_reader.py`, prompt `vision_read_table.v1`): each RHP page the parser read (15 pages of restated statements) is rendered at 150 dpi and sent alone, as an image, to the vision model through `llm/adapter.py` (Groq `qwen/qwen3.8-27b` in the prototype; Public documents only). The model transcribes every table as printed (title, unit note, header lines, row labels, cells as strings) and never computes. Code builds a table from the transcription and maps it with the same `table_reader.read_table` as method A (labels, periods, basis, unit), so the mapping is shared and the reading independent. Each candidate's box is the figure's own word on the text layer (the n-th printed figure on the label's line, blank cells skipped), placed only when that word is exactly the transcribed figure; otherwise it is stored without a box and noted. Parser and vision agreeing gives TWO_METHODS (High, §9.3). `s5_validate/confidence.py` then runs the seven accounting checks on the resolved values (rounding unit from the printed precision): a field covered by a failing check becomes a new version at Low, with one exception per failing check; when the check passes again the band returns to the one its validation basis gives and the exception is resolved (`check_passes`). Reviewer-confirmed values are never lowered. Tonbo: 79 vision candidates, all boxed; 0 conflicts; High 67 of 118 available fields (financial 59 of 89); 16 when only five pages had been read.
- **Accounting check 2 sign (13 Dec 2026, approved 13 Dec; label-driven).** Check 2 now follows Schedule III as the RHP prints it: total income − total expenses − exceptional items + share of associates = PBT (line VII = V − VI). Before, exceptional items were added with their printed sign; the RHP prints them as a positive charge ("Exceptional items 7.76" between "Profit before exceptional items 1,000.41" and "Restated profit before tax 992.65"), so the two Tonbo periods with exceptional items failed by twice the amount. With the change Tonbo's checks are Pass 8, Fail 0, Not checked 30, Not applicable 4. An issuer that prints an exceptional *gain* as a negative charge would still reconcile. As approved, the direction now follows the statement's own label (§7.3 check 2; `accounting_checks.exceptional_direction`, the label read from the chosen candidate's printed row): "Exceptional income" or "Exceptional gain/(loss)" is added, a label naming both sides is Not checked; `row_labels.yaml` lists these label variants so such a line is read at all. Tests cover positive and negative figures under each kind of label and planted mismatches that still fail.
- **OCR of scanned documents (13 Dec 2026).** `s2_parse/ocr.py` runs Tesseract (installed in the API image; not on a bare Windows machine, where scanned pages stay wordless and the parse audit event says so) on every page without a usable text layer. Its words are stored in the text layer's form and in PDF points, so every extractor and citation works unchanged; the page records `ocr_engine` and its candidates carry method OCR. A letter of tables (anchor filing) is read in "table" layout: shaded fill whitened, rules removed, and a second pass that only adds words the first missed. A newspaper page is read as is, at a whole multiple of its scan's resolution (144 dpi for the 72 dpi Jansatta e-paper), which keeps "₹" from reading as a digit. Clean-ups are documented and never guess a digit (rupee glyph before a figure, a figure split after a comma, a glyph fragment read twice). The anchor parser accepts OCR's "3," for "3.", a header after "S. No.", ignores digit-less marks among the figures, keeps wrapped name lines whole, and matches schedule names letter-exact first, else at least 90% alike with equal shares; a schedule names categories only when its rows sum to its TOTAL. Results (in Docker): the scanned anchor letter gives the text letter's 43 rows in order with identical shares, price and amount and identical totals; 42 of 43 categories (HDFC Life's two-line name is misread, so it has no category: counted as Other, the cautious side) and 34 of 43 names letter-exact (the rest differ by OCR misreads such as "0S" for "05"). The scan is therefore not ingested in the Tonbo case beside the text letter: its allocation list would conflict on names. The Jansatta ad (`price_band_ad_hi`, printed in English) gives the English ad's eight terms exactly (band, face value, lot, listing, anchor, open and close dates) and is part of the case: 0 conflicts, and those fields reach High (text and OCR agree).
- **Known limitation: categories from a scanned anchor letter (13 Dec 2026, accepted).** On a scanned anchor letter a category (Mutual fund, Life insurance) comes only from the letter's own schedules, matched to the main table by shares and name. An OCR misread of a name can leave a row without a category: on the Tonbo scan, HDFC Life Insurance Company Limited (its two-line name read as one garbled line) has none and counts as Other, so the life-insurer share is understated by its 71,484 shares (1.96%). This is accepted as missing, the cautious side; nothing is guessed from the name. A second, independent reading of scanned schedules by the vision reader (method B) is future work.
- **Resolver: table rows agree only when every printed column does (13 Dec 2026, bug fixed).** Agreement of a list of rows compared every list as ratings (agency, grade, outlook, term), so two anchor allocation lists, or two peer lists, always agreed. Rows now compare on every printed column except the position (page index, bounding box); ratings keep their key. Effect on Tonbo: the text anchor letter and its scan now disagree (the scan misreads some names), so the allocation list is a Conflict the reviewer confirms; until then the anchor rows are held back from the Excel recalculation (72 formula cells reconciled instead of 81).
- **Bank figures follow the current industry pick (14 Dec 2026, bug fixed).** A bank utilisation or pending-commitments figure is read for one industry category or group (stored as an `industry: <name>` / `group: <name>` header item). When the reviewer picks another category, the figures read for the earlier pick stay stored (append-only) but are left out with the reason `other_scope`, instead of competing as a false Conflict. On the simulated data R6 now gives both outcomes: Defence and Aerospace ₹18 cr + ₹10 cr pending + ₹15 cr tested = ₹43 cr, Pass; Electronics and Electrical Equipment ₹31 cr + ₹8 cr + ₹15 cr = ₹54 cr, Fail (limit ₹50 cr).
- **Frozen demo case (13 Dec 2026).** `make demo` loads the Tonbo case through the API in-process (backend/scripts/seed_demo.py): 8 documents (RHP, DRHP, English and Jansatta ads, the anchor letter as text and as a scan, the simulated exposure summary and commitment ledger), fixed case and user IDs (the frontend mocks' IDs), amount tested ₹15 crore, LLM forced to mock (recorded answers; no network). Two loads give the same fingerprint of the results. Since 14 Dec 2026 the first draft has the AI narrative (Strengths and Key risks recorded with one Groq call each on public RHP text; Strengths 4 printed, 1 blocked by the guard; Key risks 5 printed) and the anchor list resolves to the text letter with an Info note; fingerprint 1e026ba563d322dc, 371 s. A bank-category pick takes effect only after a re-run from Extraction (about 3 minutes), because the bank files are re-read there.
- **Pending commitments.** A commitment counts against headroom until it is released. An allotted commitment counts only when allotted after the exposure snapshot date, because before that it is already in the utilisation. Commitments recorded after the appraisal as-of time are excluded.
- **A scan and its text-layer copy (14 Dec 2026, approved).** When the same document is filed twice, once as a scan read by OCR and once with a text layer, the text copy is used without a reviewer, and the scan's text misreads are logged as Info, not a conflict. "The same document": exactly two live candidates of one field, one OCR and one not, from two documents of the same type with the same printed date (`version_or_date`, an ISO date, at upload), whose values are lists of table rows with the same number of rows and the same figures in every numeric column (so the same totals; the issuer is the case's own). The Info line names each scan row whose text differs (for example an investor name) and is stored in the record's note and in its `field.resolve` audit event (`info`). A figure difference, another date, no date on either copy, a missing row or two text copies stay a Conflict. Info is a note, not a new exception severity (the severity enum has no Info). Effect on Tonbo: `anchor.allocations` resolves to the text letter; the demo case has no conflict left (demo-script beat 4 changes).
- **"Public inputs" stage without snapshots (14 Dec 2026, bug fixed).** Approved snapshots are optional (step 2). A case that files none showed the stage as pending for ever. It is now `done` with `finished_at` null and the note "No approved snapshots filed; nothing to add at this stage" once a later stage has finished; before any run it stays pending. The case's exception counts were never empty: the earlier report read a `counts` key the Case object does not have (`exception_counts` is the contract's name).
- **Metric definitions aligned to the bank's working (14 Dec 2026, decided by the team lead).** The bank's IPO working and IC Note are the specification for the calculations; every metric in `catalogue/calculations.yaml` now names its `definition_source` and its display rule (unit, decimals, rounding; values stay unrounded internally). EPS is the latest full-year PAT over post-issue shares and P/E is computed at both band ends; the P/E printed in the price band ad (diluted EPS) is read as a cited reference, and a difference beyond 0.005x raises a Conflict a reviewer resolves (the demo's source conflict). The issue size is net of the employee discount where the ad prints one. PAT margin is on total income, as in the RHP's KPI table and the bank's working (the Data Document defines it on revenue: recorded as a bank inconsistency). Free float is offer shares over post-issue shares; public holding and promoter holding before and after the issue are computed, the printed promoter percentage being a cross-check. ROE and ROCE are the RHP's printed KPIs (read by `s4_extract/kpi_table.py` from the Basis for offer price and Other financial information tables, both pages citing); the design §7 definitions remain as `roe_computed` and `roce_computed`, supplementary.
- **Stale metric records retired (14 Dec 2026, bug fixed).** A metric key a calculation run no longer produces (an issue type resolved to offer for sale leaves no per-band post-issue share count) kept its last version as the case's latest, so outputs and the frozen manifest could carry an out-of-date Unsupported row beside the current one. Such a key now gets a retired version (no value, a fixed note); the latest-metric reads, the freeze manifest and the API views skip it, the history is kept, and a key produced again continues the same record.
- **Application and allotment model (14 Dec 2026, decided by the team lead).** The amount tested is the reviewer's application amount. As in the bank's IPO working: application shares and their share of post-issue shares; the maximum application in whole lots (the proposal's prefilled parameter, not a decision); allotment scenarios at 25×, 50×, 75× and 100× oversubscription (catalogue constants); the expected allotment is the 25× scenario, rounded down to whole lots for R5 (bank holding after allotment, existing shares plus the expected allotment) and as an amount for R6 ("in terms of allotment": existing allotments plus pending commitments plus the expected allotment). Also from the working: the full book (net offer less the anchor portion at its maximum, 60% of a 50% QIB portion), the stop loss per share (price × (1 − R7 factor)), the most shares the 1% holding limit allows and their face value, 30% of post-issue capital (the statutory shareholding cap), and the days money is blocked (bid/offer close to the initiation of refunds, both read from the RHP's and the ad's indicative timetable). The demo keeps a synthetic application (₹375 crore, ₹15 crore expected), so beat 5 is unchanged; the bank's own application enters only private evaluation runs (`seed_demo.py --reviewer-inputs`). R6's automatic resolution when every candidate industry gives the same outcome comes with the bank's exposure figures (step A4).
- **Demo fingerprint covered no metric values (14 Dec 2026, bug fixed).** `seed_demo.fingerprint` read attribute names the metric record does not have, so a metric's value or status could change without the fingerprint changing. It now hashes metric, bases, result, status and period, and skips retired records.
- **Category split of the Net Offer (14 Dec 2026, decided by the team lead; reverses the 13 Dec QIB floor).** The reservation percentages are read where the ad's banner and the RHP print them (`issue.qib_pct`, `issue.nib_pct`, `issue.retail_pct`, as ratios). The share counts are not printed anywhere; as the bank's working computes them, the minimum portions ("not less than": retail, non-institutional) are rounded up, the QIB portion ("not more than") is the remainder, and the non-institutional portion splits into one-third (₹2–10 lakh applications, rounded down) and two-thirds (the remainder). `qib_portion_max` therefore gives 6,080,022 for Tonbo where a plain 50% floor gave 6,080,023. Other equity is read from the balance sheet by its row label.
- **Issuer facts for the IC Note (14 Dec 2026).** Read from the RHP's text layer, without the LLM: the registered office (the cover's first address cell, a PIN printed as "560 034" joined), the promoters (the cover's "OUR PROMOTERS:" line, in title case), the opening sentence of Objects of the Offer (an offer for sale: "to achieve the benefits of listing …"), and the board of directors from the Management section's numbered entries (name, designation, DIN; `s4_extract/board.py`). The text layer can place a DIN away from its entry; such a DIN is left out, never taken from a neighbouring entry.
- **Grey market premium (14 Dec 2026, decided by the team lead).** No filing prints it and web snapshots are unofficial and may postdate the decision, so it is never extracted. A reviewer enters `valuation.gmp_per_share` (correction "correct") with its source and time in the reason; `gmp_premium_pct` (GMP / price) carries the note "not relied upon". The demo enters none; private evaluation runs take it from the reviewer-inputs file.
- **Appraisal as-of 17 Oct 2026 (14 Dec 2026, decided by the team lead).** The case's as-of is the date of the bank's IC Note, 17 Oct 2026 (the demo: 09:00 IST), so the anchor allocation letter of 14 Oct evening is in scope. Private evaluation runs file the data package's official public inputs instead (`seed_demo.py --package`: the Financial Express and Jansatta ads by OCR, the issuer's anchor letter, NSE's issue information of 15 Oct, which gives the NSE symbol, the post-anchor parameters and the rating rationale), marked Confidential and never sent to a hosted model. Our own capture of the NSE page (12 Dec) is after the as-of and stays out.
- **Post-offer promoter holding derived from the RHP (15 Dec 2026).** A scanned price band ad read by OCR misreads digits in the promoter rows (pre-offer shares), so the rows fail their check against the RHP and nothing was stored. The RHP cover's offer sentence prints each selling shareholder's "UP TO <n> EQUITY SHARES ... BY <name>" under group labels ("PROMOTER SELLING SHAREHOLDERS", "PROMOTER GROUP SELLING SHAREHOLDER"). `text_fields.promoter_offered` sums the promoter and promoter group items into `issue.promoter_ofs_shares`, only when every item has a label and all items add up to the offer for sale share count; otherwise an issue says why. `promoter_post_shares_derived` = pre-offer promoter and promoter group shares − shares they offer (full subscription, as the ad assumes; a fresh issue adds no promoter shares). `shareholding.promoter_post_shares` is printed-or-derived: the ad's checked rows win where read, and a disagreement is a Conflicting value. OCR of a scanned ad also reads the rupee sign as "$", "%" or "#": the employee discount rule accepts those glyphs before the amount and keeps the text as read.
- **Policy mechanism: bank overlay, board type, checklist (15 Dec 2026, decided by the team lead).** The committed `policy_rules.yaml` keeps the problem statement's thresholds. The bank's own values and clause citations (internal limits, the SME set, the technology-led alternative) are confidential and live in a private overlay (`POLICY_OVERLAY`, under `data/private/`), merged by rule id; `boards: {SME: [...]}` applies only to a case whose `ipo_type` is SME (its rules version gains "/SME"), and the calculation parameters (holding limit, stop-loss factor) come from the merged rules. R3 `years_basis: as_presented`: a year the offer document presents only on the other basis (Tonbo FY24, standalone) counts, with the note "FY24 on the Standalone basis, as presented in the offer document". An `alternative` (`when: "issuer.tech_led == yes"`) applies another input (the two-year profit record) only on the reviewer's recorded judgement. Six qualitative conditions (RBI wilful defaulter list, track record, material litigation, defaults, listing, conflict of interest) are checklist rules: Manual review with links to the offer document's pages in the named sections, until the reviewer records `checklist.<item>` as `confirmed` (Pass) or `not_met` (Fail). Until then the case conclusion stays Manual review.
- **Ambiguous industry with nil exposure resolved for R6 (15 Dec 2026, decided by the team lead).** When the RHP's wording maps to several of the bank's industry categories (Tonbo: "defence electronics" → Defence and Aerospace, Electronics and Electrical Equipment) and every candidate's exposure row shows nil utilisation and no pending commitment counts for it, R6 has the same inputs whichever category is meant. The industry inputs are then zero, cited to every candidate row, with the note "R6 has the same outcome whichever is meant: resolved automatically". No Policy uncertainty exception is raised (an open one is resolved with that note), and the outcome is audited (`industry.equivalent`). Any non-zero row, a counting commitment or a missing ledger leaves it ambiguous: Manual review until the reviewer sets `bank.industry_category`. Private evaluation runs can file the bank's own exposure files (`seed_demo.py --bank-files DIR`, Confidential, not simulated).
- **IC Note in the bank's order (15 Dec 2026, decided by the team lead).** `catalogue/ic_note_template.yaml` (template `bank-order.1`) lists the bank's IC Note sections in its order: memo header, executive summary, promoter background, background, business overview, competitive strengths, key business strategies, limits, current exposure summary, proposal, investment policy guidelines, deviation, regulatory limits, recommendation, sign-off (proposed, checked, approved by) and Annexure 1. It also includes the contents the bank's policy requires: board composition, promoter track record, industry outlook, listing price and stop-loss views, capital market exposure, plus key risks and anchor analysis (problem statement). Each section names its facts, calculations, builder, narrative, the offer document sections whose pages it lists, and the reviewer's judgement prompt. In the note, every section keeps apart Verified facts [Extracted, cited], System calculations [Calculated], AI narrative and an empty Reviewer judgement box (§11); a fact or calculation the version lacks says Not available. The Recommendation's decision stays empty; only computed proposal parameters (the maximum application in whole lots, the application shares) are prefilled and labelled as not a recommendation. Bank-level limits say they are pending until the bank's figures are filed. The AI narrative "Strengths" prints under Competitive strengths (its prompt and recorded fixtures keep the name).
- **Bank reference-file inconsistencies (15 Dec 2026).** The inconsistencies found in the bank's own reference files, and how each is handled (never copied, never silently picked), are listed in `docs/bank-data-inconsistencies.md`. The list is sanitised: no bank-only figure appears in it.
- **Excel "IPO Summary" sheet (15 Dec 2026).** The IPO Working's second sheet follows the bank's "IPO Summary" (`catalogue/ipo_summary.yaml`): issue, valuation, shareholding and proposal items. Each cell is a live link to its record's Inputs or Calculations cell, rounded for display only by the metric's catalogue `display` (`ROUND`, `TRUNC` or `ROUNDDOWN` after scaling to crore, lakh or percent). A band-dependent metric shows both ends. The display value of every such formula is reconciled by the LibreOffice recalculation like the other formula cells. Values stay unrounded in the records.

- **Policy version confirmation (15 Dec).** The bank's extract does not state its version with certainty, so the rules file keeps `policy_version: UNCONFIRMED` and the conclusion stays capped at Manual review (the Data Document: an uncertain policy version blocks an automated compliance conclusion). A Reviewer, who is not the case's maker, can record "Confirm policy version" (`POST /cases/{id}/policy-version/confirm`: version label, effective date, reason). It is an audit event (`policy.version_confirmed`) carrying the rules version and a SHA-256 fingerprint of every rule's id, input, operator, threshold, price-band handling, clause, years basis and alternative. It lifts only the unconfirmed-version cap; no rule status changes and the rules file is not edited. If the rule set changes afterwards (a new overlay, a threshold edit), the fingerprint no longer matches and the cap returns until a reviewer confirms again. The demo uses it as the reviewer override for the policy version.

- **Completeness counts content, not headings (15 Dec).** A section heading alone no longer counts towards the completeness line. The IC Note builder tags an IC Note Section record "Not available" when the section prints any gap: a Not available fact or calculation, pending bank inputs, or a missing AI narrative. eval_gold counts a section as complete only when it is present and untagged, and the row shows "present, with gaps". A field the documents do not print, which catalogue/fields.yaml derives (for example post-offer promoter shares = pre-offer shares − shares offered by the promoters, assuming full subscription), is shown in the note as "Not printed; derived in System calculations". eval scores it on that metric, labelled "derived by <metric>". This uses only the catalogue's declared derivation, never a mapping added for scoring.

- **The bank's own limits, CME and net worth (15 Dec 2026, team lead decision).** The bank-level figures are paid-up capital and reserves, net worth, capital funds, the portfolio tentative exposure, the main-board and SME IPO exposure, the reported CME and its stated percentage of net worth. They come from the bank's exposure file as rows of category `bank_figure` or `cme`, each cited to its cell, with the row's notes holding the source and caveat. The limit percentages and their clauses come only from the bank's private policy overlay (`bank_limits`), and reach the calculations as `bank_params`. A missing percentage leaves the limit Unsupported, with the reason; it is never guessed. The limits are calculations: `bank_limit_*` is the percentage × the base figure, and `bank_available_*` is the limit − the current exposure the bank states for it. Both CME figures are used exactly where the bank's note uses them:
  - The IC Note's Limits section (direct CME, single IPO, main-board and SME IPO limits) uses the portfolio tentative exposure, labelled "includes pending IPO amounts".
  - The Regulatory limits section (aggregate and direct CME, single and group borrower) uses the reported CME, labelled "as on the CME deck's date".
  - Capital market exposure lists the figures with their citations.

  Their difference raises a Medium, non-blocking Policy uncertainty exception. The deck-implied net worth differing from the stated net worth by more than 1% raises a Low one (`s7_policy/bank_figures.py`). The confirmation of the policy version covers the bank limits too, through its fingerprint. eval_gold maps the key's limit rows to these records through LIMIT_SOURCES, which is documented in the module header.
- **Current exposure summary: equivalent industries and no group exposure (15 Dec 2026).** When the industry mapping is resolved as equivalent (every candidate category has nil exposure and no pending commitment), `bank.industry_category` shows the candidate categories joined by "or", cited to both rows with the reason; a later run maps again from the RHP wording rather than treating the joined value as a pick. A new field `bank.group_rows` counts the group rows in the bank's exposure summary, cited to them; with none, the group fields are Not applicable by rule (`na_rule: bank.group_rows == 0`): the bank records no group exposure. Not "the issuer has no group": the RHP names group companies.
- **Not applicable optional inputs; completeness on the latest version (15 Dec 2026).** A metric input that is Not applicable by rule and has a default in the metric function is treated as absent (R6 tests the industry when the group fields are Not applicable), not as Unsupported. eval_gold scores completeness on the sections of the latest frozen case version only: a regeneration after a reviewer input freezes a new version.
- **IPO Summary date links reconciled (15 Dec 2026).** A date field on the IPO Summary sheet (anchor, bid, refund, listing dates) is a live link to its Inputs cell and is now reconciled as a date (a recalculated datetime, date or Excel serial number all compare as the date). Before, these five links had no Python value and raised a blocking Excel mismatch on every case.
- **Stage timings (15 Dec 2026).** `run_extraction` and `run_generate` record wall-clock seconds per stage (s2 parse, s3 classify, s4 extract, s4 vision, s4 bank files, s5 validate; s6 calculate, s7 policy, s8 freeze, Excel build and LibreOffice reconciliation, narrative, IC Note and PDF, store) in their summaries and the job result; the demo loader prints them. They feed the Evaluation Report's latency per stage and are never part of a record, the fingerprint or the audit chain, so a re-run stays reproducible.
- **Version diff (15 Dec 2026).** `s1_ingest/version_diff.py` lists what an earlier document version printed differently: a DRHP the RHP supersedes, or a document another one declares it replaces. The case's candidates are resolved again in memory (`resolver.resolutions`, the same inputs as `resolve_case`, written nowhere), so a reviewer's correction is never shown as a document change. Each left-out earlier reading is compared with the later value by the resolver's own agreement rule: changed, later in conflict (the suggested reading shown as suggested), only in the earlier version, or unchanged (counted). A reading the earlier version heads with another wording of the same period is matched on field, basis and period end, and the row shows both wordings: the Tonbo DRHP heads its FY25 profit and loss columns "As at March 31, 2025". On Tonbo: 2 changed (offer for sale shares, objects wording), 66 unchanged. Shown in the IPO Working's "Version changes" sheet and by `GET /cases/{id}/version-diff`, each side masked like a field value above the user's clearance. Nothing is written and no exception is raised: a superseded value is expected.
- **Case approval (15 Dec 2026, rules decided by the team lead).** `POST /cases/{id}/approve` is refused, with the list of what blocks it, while an exception that must be cleared before a final note is open (the same test that stamps a draft, `freeze.draft_reasons`), the policy version is unconfirmed, or a section is not approved. The maker cannot approve. A section approval carries into a new case version only when the cited record versions, the printed text and the template version are all the same; each carried approval has its own audit event naming the original approver and time. Assumptions, to be confirmed: (1) approval is also refused when the outputs were not generated from the current records, because an approved case is read-only and its outputs could not be regenerated; so a policy version confirmed after generation needs the outputs generated again first; (2) the Recommendation section does not need approval, because it stays empty for a human; (3) an approved case cannot be reopened, as no route for it exists; (4) files generated before the approval keep the stamp they were built with, and the Outputs list shows the approval.
- **Screens on the live API (15 Dec 2026).** Every screen was run against the API on a partial Tonbo case (the RHP and the simulated bank files) and the live responses were type-checked against `frontend/src/api/types.ts`. Choices made: a value that is a table of rows (directors, credit ratings, peers, anchor allocations) cannot be replaced by typed text, only by one of its readings; a value typed into a missing field takes the unit of its catalogue type; `price_band` and `key_dates` are null for a user whose clearance does not cover their document; the effective date of a confirmed policy version is optional, because the policy may not print one. Open: the contract's `limits` (headroom per limit) is still empty, because the pipeline does not call `s7_policy/limits.py`; the Policy checks screen says so.
- **Limits on the Policy checks screen; pinned exposure; output text (15 Dec 2026).** (1) `GET /cases/{id}/policy-checks` now returns `limits`: the rows of the IC Note's two limits tables (`limit_rows` in `ic_note_template.yaml`), each read from the latest records and put through `s7_policy/limits.evaluate_limits` (`api/limits_view.py`; nothing stored, so the fingerprint is unchanged). Utilisation is the current exposure the bank's table uses for that limit, with pending 0 because the portfolio tentative exposure already includes pending IPO amounts; a per-issue limit (single IPO) has nothing used before; with no amount tested the headroom is the amount available. A missing limit or current figure, or an exposure date not known, gives Manual review with the reason. Amounts resting on a document above the user's clearance are hidden as on the Fields page (`AuditMask.restricted`, the audit trail's rule). On the demo case every row is Manual review: the simulated bank files carry no net worth, paid-up capital or capital funds. (2) The case records the exposure summary its bank fields were read from (`pinned.exposure_document_id`, audited as `case.exposure_pinned`); a summary dated after the as-of time is not pinned. (3) Text from a PDF that carries a control character no longer fails the run: the IPO Working and the IC Note drop such characters, cut text longer than an Excel cell, and keep text starting with "=" as text, never a formula.
- **One clearance rule on every screen; why an approval was withdrawn (15 Dec 2026).** A figure resting on a document above the user's clearance was hidden on the Fields page, the audit trail and the version diff, but shown on the Metrics, Policy checks, IC Note and Exceptions screens. Every screen now asks the same question (`RecordContext.hidden`, which is `AuditMask.restricted`, the audit trail's rule: a field through its versions and candidates, a metric through its inputs, a bank figure with no source counts as Confidential): a metric's result and note, a rule test's actual values and the values in its inputs, an IC Note section's facts, and an exception's description and rationale when one of its links leads to such a document show "Restricted (Confidential)". Statuses, severities, rule reasons (they print thresholds and public prices, never the bank's figures) and record IDs stay, so an Internal user still sees what is open and why. An IC Note section whose approval a regeneration withdrew now says why (`withdrawn_because`: the printed text, the template version or the record versions differ), from the withdrawal's audit event.
- **The demo case can be approved (16 Dec 2026).** Walking the demo case to an approved case through the API found two dead ends, now fixed. (1) A printed-against-computed Conflicting value (the P/E check: its links are metrics, so there is no reading to select) could not be resolved at all; the resolve endpoint now takes `chosen: "computed"` with a reason, which is the bank's method the outputs use, the printed figure staying cited as the reference. Choosing the printed figure is refused with the reason (the outputs would not use it); a field's conflict is still resolved only by selecting a reading. (2) The derived-conflict and narrative-guard exceptions were raised again on every run once a reviewer had resolved them (they were skipped only while open), so a case with a blocked sentence or a P/E difference could never be approved. Each is now raised once per text: a reviewer's resolution of the same values or the same blocked sentence holds on later runs, and other values or another sentence raise a new exception. The walk: industry pick and re-run (this also clears the two Critical missing industry fields and the ambiguous-industry exception), resolve the two P/E conflicts and the narrative guard, confirm the policy version, generate, approve the 22 sections, approve the case.
- **Snapshot staleness (16 Dec 2026).** `s5_validate/snapshots.py` runs before resolution on every extraction. A snapshot whose data as-of is after the appraisal as-of is Post-decision: its readings are left out of resolution (`excluded_snapshot`) and a Medium, non-blocking Post-decision data exception says so. Data older than `snapshot_stale_hours` (24) at the as-of time is Stale (Medium, non-blocking; the readings are still used). A snapshot with no data timestamp is judged on its retrieval time and says so; captured after the as-of time, it may hold later data, so it is flagged Stale with that reason rather than excluded, because it cannot be shown to be post-decision (a reviewer decides). An unapproved source is left out with no exception. Flag changes are audited (`snapshot.flagged`); exceptions are raised once per text. The demo case uploads no snapshots, so its fingerprint is unchanged.
- **Limits on the simulated demo; the amount tested is the expected allotment (16 Dec 2026).** The demo's limits tables were all Manual review because the simulated exposure summary had no bank figures. It now has net worth, paid-up capital and reserves, capital funds and the CME rows (all fictitious), and Docker Compose reads `data/simulated/policy_overlay.yaml` (`POLICY_OVERLAY`). Direct and total CME (20% and 40% of net worth) are the RBI's public ceilings; the other limits in the overlay are invented. The amount tested against a limit is the expected allotment (`allotment_amount_25x`, the application amount / 25), not the application amount: the bank's exposure is what it is allotted, and testing the full application made the single-IPO limit fail on an amount the bank would never hold. The row's reason says which amount was tested. The limits check also needs the exposure figure's date: an exposure summary uploaded without a date takes the one `as_on_date` printed in it (audited as `document.date_read`, once); a declared date is kept, and a different printed date is reported in the run notes, never picked silently. Two decisions on Kushagra's questions, for the prototype: an approved case is never reopened (new information after approval means a new case version), and outputs keep the stamp of the version they were built from (files never change; the approval event records their fingerprint).
- **Not built in the prototype (16 Dec 2026).** These placeholder files were removed so the repository shows only working code; each is listed with what stands in for it:
  - LLM page-classification fallback (`s3_classify/llm_fallback.py`, prompt `classify_page`): the rules label every RHP page the template needs (contents page and heading matching); an unlabelled page stays unlabelled and its fields come out Not available, never guessed.
  - LLM field-group extraction (prompt `extract_field_group`): fields are read by code from the text layer and tables (method A) and cross-checked by the vision model (method B); the LLM never extracts a figure from prose.
  - ChatGPT API provider (`providers/openai_api.py`): Public documents only and not needed; the router still lists `openai` as Public-only, and `get_provider` refuses it.
  - SQS queue and worker (`workers/`): jobs run `inline` and are idempotent; the AWS worker is in the roadmap.
- **Other issuers' RHPs: how the readers were widened and tested (28 Dec 2026).** Until 20 Dec the readers were written on
  one RHP. They were widened on nine Mainboard RHPs of December 2026 with hand-made answer keys and checked, once, on nine
  others that stayed unopened until the code was frozen; the split is by position in SEBI's list
  (`data/bench/manifest.yaml`, `scripts/bench_rhp.py`). Five more were read once on code frozen again, and on 31 Dec
  eighteen more, in two tests of nine, each on code frozen before they were opened. On 1 Jan 2027 eighteen older ones of 2023
  to 2026 followed, three of them SME issues, in tests of ten and eight, and on 2 Jan a last thirteen. Another 38 RHPs (August to November) have no key
  and were used to find layouts and faults: every accounting identity is tested on
  them, and industry, peers, directors and headings were read by eye. Results: `docs/evaluation-report.md` §5.1.
- **Definitions widened for other offers (28 Dec 2026, kept by the team lead).** Sixteen fields and six calculations were
  added, and eleven fields and thirteen calculations changed, so that the formulas also hold for a fresh issue, for an
  offer stated in rupees instead of shares, for reservations other than the employees', for the RHP's own QIB share
  instead of a fixed 50%, and for an issuer with no listed peer. No threshold, policy rule or source order changed.
  A figure the RHP prints always wins over a derived one, and a difference above 0.01% between the two is a conflict.
- **Tables, periods and reporting basis (28 Dec 2026).** A column is read only if its heading names one period and the
  document says on which basis that period is presented. The basis comes, in this order, from the restated accounts' own
  definition, from what the audit report says, and from the company's own description; two statements that disagree leave
  it unknown. A heading such as "2025-26" or "Mar-26" alone stays refused: it does not say whether it is a year or a
  date. A total printed without words ("4,210.33" under a rule) is taken only when the lines above it add up to it.
- **Units are never assumed (28 Dec 2026).** A figure takes the unit printed on its line, else in its table, else in the
  note above the table; the note on earnings per share may also use the page's note for all amounts ("All amounts are in
  INR million, unless otherwise stated"). With none of them, or with two that differ, it is not read.
- **Profit attributable to the owners, and the shares behind the EPS (28 Dec 2026).** The policy's P/E rests on the EPS,
  so check 4 recomputes it from the owners' profit and the weighted average number of shares. Where the statement of
  profit and loss does not print the owners' profit, it is read from the note on earnings per share, before any
  adjustment for dilution. A share count or an EPS headed as before a bonus issue or split is used only when no adjusted
  one is printed.
- **Exceptional items, borrowings and ratings (28 Dec 2026).** Exceptional items printed as a heading over their parts are
  read when one part has a figure; with two, nothing is added up. Current borrowings are not taken from a capitalisation
  statement that counts the current maturities with the long-term loans. Total borrowings may come from a table in the
  management's discussion if every column names a date, never from a list of bank facilities. Two readings of a credit
  rating agree when agency, grade and term agree and one of them simply leaves the outlook out.
- **Peers, directors, strengths and industry (28 Dec 2026).** Where an RHP prints two peer comparisons, the one whose
  highest and lowest P/E match the RHP's own summary is used, else the consolidated one, and a note says so. Names and
  figures cut over two printed lines are joined by their position. The industry is the RHP's own description of the
  company, not of its parent or its customers.
- **Values printed in parts or under another name (1 Jan 2027, approved by the team lead).** Five rules, each labelled on the
  value (`field_candidates.note`, shown on the review screen and in the Inputs sheet): (1) total tax is current plus deferred
  tax (and the lines beside them) where no total is printed; (2) "partners' capital" is the equity share capital of a company
  that was a partnership; (3) total liabilities and other equity are added up from their parts where no total is printed;
  (4) EBITDA "excluding other income" is used where it is the only EBITDA in the document; (5) "trade and unbilled receivables"
  are the trade receivables where no line has them alone. A sum (`s4_extract/added_up.py`) is stored only in the columns where
  the same statement proves it (profit before tax less the parts is the profit after tax; total assets less equity; total
  equity), its raw text is the printed parts and its box is drawn round them. A printed total always wins.
- **Price band ads (1 Jan 2027).** The ad's rules accept the wordings of 21 other companies' ads. The rupee sign may be missing
  from the figure's own text run. A band whose cap is below the floor, or above 120% of it (SEBI ICDR), is an issue and not a
  value. The lot size is the figure bids are made in multiples of: an SME issue's minimum bid is two lots. An SME ad's
  "individual investors" share is not stored as the retail share, because they bid for at least two lots; whether to treat the
  two as the same is open.
- **Sanity checks and exports (28 Dec 2026).** Five plausibility checks (for example, a peer's printed P/E against its own
  price and EPS) now run on every case. In the Excel working, the split of the non-institutional portion into two
  categories follows the desk's formulas when that portion is 15%, and the two-thirds and one-third rule otherwise.
  An upload that is cut off (a PDF without its end) is refused instead of read in part.

### 14.2 Open questions (sent to the organisers)

- Profit definition for the three-year profitability check (PAT, before or after exceptional items).
- Whether the three-year profitability check may combine bases when the RHP restates an early year on a standalone basis only (Tonbo: FY2024 standalone, FY2025 and FY2026 consolidated). Until answered, R3 is Manual review and its reason shows the standalone year to the reviewer.
- Free float definition (promoters only, or also locked-in and anchor shares).
- Which price band end applies to price-dependent checks.
- Whether the exposure summary has industry and group detail.
- Expected staleness threshold for snapshots.
- Whether evaluation includes IPOs other than Tonbo, and whether other public RHPs may be used for testing.

### 14.3 Team split

| Owner | Modules |
| --- | --- |
| Vaibhav Sharma | Calculation engine, policy engine, Excel with live formulas and reconciliation, test suite |
| Kushagra Mall | Ingestion, OCR, page classifier, field extractors, normalisation, field resolver |
| Rashmi Agarwal | Review workspace, IC Note generation, narrative guard, audit export, demo and pitch |

### 14.4 Build plan (prototype phase, 10 to 20 December 2026)

1. **Before 10 Dec:** download the Tonbo RHP and public snapshots; build the gold set and specs; set up the repo and database schema.
2. **10 to 14 Dec:** core pipeline on Tonbo: ingestion, OCR, classification, extraction, normalisation, calculations, seven checks.
3. **15 to 16 Dec:** conflicts, exception report, Excel and IC Note generation, review workspace with click-to-source and the basis toggle.
4. **17 to 18 Dec:** second IPO for generalisation, scenario tests, access control, audit export.
5. **19 to 20 Dec:** feature freeze on the morning of 19 Dec, then accuracy scoreboard, demo recording on pre-processed cases, submission.

## 15. Failure modes and safeguards

These are the ways the system could crash, corrupt data or mislead a reviewer, and the safeguard designed in for each. Every row has a test in Section 13.

| Area | Failure mode | Impact | Safeguard |
| --- | --- | --- | --- |
| Data integrity | Output built while a correction is still being processed | One file mixes old and new values | Outputs read one frozen case version; manifest hash stamped on every file |
| Data integrity | Value changes after a section was approved | Approved note cites outdated numbers | Approvals bound to record versions; change withdraws the approval |
| Data integrity | Regeneration after a correction | Reviewer's edited narrative lost | Edited narrative locked; only its numbers refresh; other changes proposed as a diff |
| Data integrity | Two IPOs appraised in the same week | Each uses the full headroom; combined breach | Pending commitments ledger subtracted from headroom |
| Data integrity | Snapshot captured after the IPO closed | Note uses facts the bank could not have known | Appraisal as-of time; post-decision data excluded and listed |
| Data integrity | Audit row edited in the database | History rewritten without trace | Hash-chained events; daily export to object-locked S3 |
| Data integrity | New file with the same name treated as a new version | Wrong document replaces the right one | Identity by checksum; versions declared by the analyst |
| Accuracy | Citation uses the PDF page index | Judge opens printed page 312 and finds nothing | Both index and printed label stored; printed label shown |
| Accuracy | Float arithmetic on money | Off-by-paise results break 100% accuracy | `Decimal` built from strings; display rounding only |
| Accuracy | Excel recalculation differs slightly from Python | False mismatch alarms, or real ones missed | Compared at display precision; any real mismatch stops export |
| Accuracy | Table without a unit note | Values off by 10 or 100 times | Low confidence exception; unit never assumed |
| Accuracy | Table continues on the next page | Rows lost or duplicated | Pages joined by matching column headers; row totals checked |
| Accuracy | Both extraction methods misread the same way | Wrong value auto-accepted | Methods read different representations (text layer and page image) plus accounting checks |
| Accuracy | Narrative guard flags years and section numbers | Reviewer drowns in false alarms | Allow-list for dates and structural numbers; format-aware matching |
| Accuracy | LLM writes an uncited claim such as "market leader" | Unsupported statement in the IC note | Claims without a placeholder or citation flagged for review |
| Reliability | The same queue message delivered twice | Duplicate records and audit events | Idempotency key per job; unique constraints in the database |
| Reliability | OCR of 554 pages outlasts the queue visibility timeout | Job re-delivered and run twice in parallel | Work split per page batch; heartbeat extends the timeout; dead-letter queue |
| Reliability | Rendering all pages at once | Worker runs out of memory | Streaming page loop; page images rendered on demand |
| Reliability | LLM provider throttling or outage | Case stuck or half-written | Backoff, circuit breaker, resumable Failed state |
| Reliability | Malformed JSON from the LLM | Parser crash or silent wrong value | Schema validation; one retry with the error; then an exception |
| Reliability | LibreOffice hangs or two conversions collide | Export pipeline freezes | Dedicated single-job worker, isolated profile, timeout and restart |
| Reliability | Cache served after extractor code changed | Old bugs reappear in new runs | Code version is part of the cache key |
| Reliability | Metric dependency cycle | Infinite re-computation | Graph checked for cycles at start-up |
| Security | Rules file runs code when loaded | Remote code execution | Safe YAML loader; fixed operator set |
| Security | Malicious or oversized upload | Parser crash or compromise | Size limit, content-type check, encrypted, corrupt and cut-off files rejected, macros stripped, malware scan |
| Security | Confidential policy sent to an external API | Data leak | Routing blocks Internal and Confidential files from the ChatGPT API in code |
| Governance | System output read as a recommendation | Breaks "never makes a decision" | Eligibility wording only; recommendation empty with human sign-off; amount tested labelled as an assumption |
| Governance | Mock exposure data taken as real | Wrong conclusions in a demo | Every output using it labelled Simulated data |
| Demo | Live run on 554 pages during the presentation | Long wait or failure on stage | Cases pre-processed; live demo shows a correction and regeneration |

## 16. Edge cases and expected behaviour

Each edge case below has one defined behaviour, so the system never improvises. The rule throughout: when a case is not covered, the system raises Manual review rather than guessing.

### 16.1 Issue structure

| Edge case | Expected behaviour |
| --- | --- |
| OFS-only issue (Tonbo) | Fresh issue fields Not applicable; post-issue shares equal pre-issue shares; objects section states proceeds go to selling shareholders |
| Fresh issue plus OFS | Fresh issue shares and post-issue figures computed at both bands; OFS proceeds shown separately |
| Fixed-price issue (common in SME) | Lower and upper band equal; band-dependent checks give one result |
| Price band revised during the issue | Each advertisement stored as a version; the latest before the appraisal as-of time applies; revision listed in the version diff |
| Issue size or offer shares change between DRHP, RHP and addendum | Latest version wins; every changed field listed in the version diff |
| Issue withdrawn or postponed | Case moves to Withdrawn; pending commitment released; outputs kept read-only |
| No anchor portion | Anchor fields Not applicable; anchor section states there was no anchor allocation |
| Anchor price differs from final issue price | Both stored; anchor metrics use anchor price, valuation uses issue price |
| Employee or shareholder reservation with discount | Stored, but bank metrics use the QIB price only |
| Compulsorily convertible preference shares or ESOPs converting before listing | Post-issue shares use the RHP's post-issue capital; fully diluted count shown as a note |
| Share split or bonus between DRHP and RHP | Share counts and EPS taken only from the latest document; version diff flags the change |
| No identifiable promoter | Promoter holding is zero; free float check notes "no identifiable promoter"; R4 marked Manual review for reviewer confirmation |
| Non-equity or out-of-scope offer (REIT, InvIT, FPO, debt) | Case creation refused with a clear message |

**Sanity checks on issue terms.** Parsed issue terms are checked against SEBI's structural rules, which catches OCR errors early: the cap of the price band must not exceed 120% of the floor; for a Mainboard issue, lot size times the upper band should fall in the minimum application range (for Tonbo, 21 shares × ₹700 = ₹14,700); and issue size should equal offer shares times the upper band. A failed sanity check is a Low confidence exception, not an automatic correction.

### 16.2 Financial data

| Edge case | Expected behaviour |
| --- | --- |
| Loss-making or pre-revenue company | Ratios with negative or zero base show NM; R3 Fail; no crash |
| Negative net worth | ROE, debt to equity and P/B show NM; flagged as a risk |
| Fewer than three years of history | R3 Manual review with the reason "insufficient history" |
| Fiscal year not ending in March | Period built from actual dates; FY label follows the end date |
| PAT positive only because of an exceptional gain | R3 uses the clause's profit definition; the gain is flagged in risks |
| Minority interest present | ROE and EPS use PAT attributable to owners |
| Acquisition or demerger in the period | Pro forma figures stored separately; growth across the event marked Non-comparable |
| Restated figure differs between DRHP and RHP | Latest RHP figure used; difference listed in the version diff |
| Figures in foreign currency or in thousands | Kept in original currency or scaled by the unit note; no conversion without a dated rate |
| Same item under different labels ("Revenue from operations", "Income from operations") | Label synonym list per field; unmatched labels raise Low confidence |
| Value near a threshold (₹1,999.996 crore shows as ₹2,000.00 crore) | Check uses the unrounded value; display adds precision when within rounding of a threshold |
| Percentages that sum to 99.99% after rounding | Totals computed from unrounded values; display note if rounded parts do not add up |

**Reporting basis cases.** No subsidiaries: only standalone exists, it is the default and labelled so, and the toggle is hidden. A subsidiary acquired or sold mid-period: consolidated growth across that period is Non-comparable. Consolidated and standalone PAT with opposite signs: R3 shows both results and the reviewer decides by the clause. Either basis missing for one year: that basis is marked Not available for the year, and the other basis is never used to fill the gap.

### 16.3 Policy checks

| Edge case | Expected behaviour |
| --- | --- |
| Several ratings from different agencies | Lowest rating applies unless the clause says otherwise; all ratings listed |
| Rating for bank facilities only, not the instrument | Used with the scope stated; R1 Conditional if the clause requires an issuer rating |
| Rating published after the appraisal as-of time | Excluded; the previous rating applies |
| Threshold worded "not less than" versus "more than" | Each rule stores an explicit operator (≥ or >) taken from the clause wording |
| Issuer's industry fits two bank categories (defence electronics) | Mapping proposed, confirmed by a reviewer, stored for reuse |
| Bank already holds shares in the issuer | Existing holding added in R5 and the issuer limit |
| Bank or its group appears in the RHP (lender, banker to the issue, sponsor bank) | Related-party flag raised for reviewer attention |
| Policy updated while a case is open | Case keeps its pinned version; banner shows a newer version exists; re-run only on reviewer request |
| Exposure snapshot older than the configured age | Limits Manual review |

### 16.4 Documents and parsing

| Edge case | Expected behaviour |
| --- | --- |
| PDF with a user password | Rejected with a request for an unlocked copy |
| PDF with copy restrictions only | Processed normally |
| Whole RHP scanned | Processed through OCR in page batches; all values Medium confidence at best |
| Table embedded as an image in a text PDF | Detected (no text in the table area) and sent to OCR |
| Multi-column pages and footnotes inside tables | Footnote markers kept as notes, never parsed as digits |
| Devanagari digits in the Hindi advertisement | Mapped to ASCII digits before parsing |
| Nil markers (–, —, Nil, NA, N.A., \*) | Each mapped explicitly: dash and Nil mean zero; NA means Not available |
| Bracketed negative percentages, e.g. (12.5)% | Parsed as negative |
| Numbers written in words in the advertisement | Ignored when digits exist; otherwise Low confidence |
| Exposure file with merged cells, hidden sheets, formulas without cached values, date serial numbers | Read with cached values; missing ones recalculated by LibreOffice; hidden sheets ignored unless mapped |
| Anchor list with several schemes of one fund house | Concentration computed both per scheme and per fund house |
| Duplicate anchor rows | Detected by name, shares and amount; flagged, never silently removed |

### 16.5 Market data and snapshots

| Edge case | Expected behaviour |
| --- | --- |
| Snapshot with no visible data timestamp | Data as-of set to unknown; Medium confidence; stale check uses retrieval time and says so |
| Snapshot from a source not on the approved list | Stored but excluded from analysis until an admin approves the source |
| Aggregator page still showing blanks or "to be announced" | Fields treated as Not available from that source; listed as a stale source |
| Sources disagree on listing exchanges | Conflict exception; exchange filings outrank aggregators |

### 16.6 Review workflow and outputs

| Edge case | Expected behaviour |
| --- | --- |
| Reviewer rejects every candidate and types a value | Allowed as Reviewer-entered with mandatory reason and evidence; marked unsourced in outputs |
| Source document replaced after a conflict was resolved | Resolution reopened for confirmation |
| Case approved, then an addendum arrives | New case version required; earlier approval stays in history |
| User leaves or changes role mid-case | Audit history keeps their actions; open tasks reassigned |
| Issuer name with special characters | File names sanitised; display name unchanged |
| Rupee symbol or Hindi text in PDF output | Fonts with full Indian coverage bundled in the conversion container |
| Excel limits (sheet name over 31 characters, long cell text) | Names shortened by rule; long text moved to a notes sheet |
| Lock-in end dates falling on holidays | Dates computed as calendar days from allotment, as SEBI does; display only, no business-day shift |
| Leap year in day-based ratios | Days in period taken from actual dates (366 when applicable) |

## Sources

- [Tonbo Imaging India IPO details, Chittorgarh](https://www.chittorgarh.com/ipo/tonbo-imaging-india-ipo-ipo/3215/)
- [Tonbo Imaging India IPO, INDmoney](https://www.indmoney.com/ipo/tonbo-imaging-india-ltd-ipo)
- [Tonbo Imaging files DRHP, Motilal Oswal](https://www.motilaloswal.com/news/ipo/13433)
- [Tonbo Imaging India IPO, Bajaj Broking](https://www.bajajbroking.in/blog/tonbo-imaging-india-ipo-price-band-dates-and-company-details)
- AUreka UC2 problem statement: AI-Powered IPO Note and Investment Working Automation (PDF)
