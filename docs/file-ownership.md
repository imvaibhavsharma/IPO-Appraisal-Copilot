# File ownership and status

Every stub file has a contract header (purpose, inputs, outputs, tests). To take a file: put your name in Owner, set Status to `in progress`, and open a branch named `feat/<file-name>`. Mark `done` only when its tests pass.

Status values: `stub` · `draft` (config to confirm) · `starter` (wired to the mocks, design and actions to do) · `in progress` · `done`. `slice` marks files needed for the Dec 15 vertical slice.

| # | File | Area | Purpose | Owner | Status | Slice |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | `backend/app/main.py` | API | FastAPI application entry point | Vaibhav | done |  |
| 2 | `backend/app/config.py` | Core | Typed settings read from environment variables (.env in local dev) | Vaibhav | done |  |
| 3 | `backend/app/api/deps.py` + `errors.py` + `serializers.py` + `backend/tests/test_api_foundations.py` | API | Request dependencies: DB session, demo user (X-Demo-User), role checks, maker-checker, clearance + Confidential access log, optimistic lock, case guards; contract error envelope; rows to contract shapes | Kushagra | done |  |
| 4 | `backend/app/api/cases.py` | API | Case endpoints: create case, set appraisal as-of time, read state, list versions; stage status in `case_view.py` (14 Dec, Vaibhav: "Public inputs" done with a note when no snapshots are filed and a later stage has finished) | Kushagra | done (contract tests in Step 5) | ✓ |
| 5 | `backend/app/api/documents.py` | API | Document endpoints: presigned upload URL, register upload, list documents, page image | Kushagra | done (contract tests in Step 5) | ✓ |
| 6 | `backend/app/api/fields.py` | API | Field endpoints: list resolved fields with candidates, switch reporting basis, correct a value | Kushagra | done (contract tests in Step 5) | ✓ |
| 7 | `backend/app/api/exceptions.py` | API | Exception endpoints: list grouped by type/severity, resolve, accept as risk | Kushagra | done (contract tests in Step 5) |  |
| 8 | `backend/app/api/review.py` | API | Review endpoints: approve/reject IC Note sections, approve case (maker-checker) | Kushagra | done |  |
| 9 | `backend/app/api/outputs.py` | API | Output endpoints: generate from frozen case version, download Excel/IC Note/reports | Kushagra | done (contract tests in Step 5) |  |
| 10 | `backend/app/api/audit.py` | API | Audit endpoints: event list per record, verify hash chain, export audit log CSV | Kushagra | done (contract tests in Step 5) |  |
| 158 | `backend/app/api/audit_masking.py` | API | Figures from documents above the user's clearance masked in the audit list and export; stored events and the hash chain unchanged | Kushagra | done |  |
| 163 | `backend/app/api/limits_view.py` | API | Limits and headroom on the Policy checks screen: the IC Note's limits tables evaluated by `s7_policy/limits.py`, amounts hidden above the user's clearance | Vaibhav | done |  |
| 11 | `backend/app/core/db.py` | Core | SQLAlchemy engine and session factory | Vaibhav | done | ✓ |
| 12 | `backend/app/core/storage.py` | Core | File storage abstraction: local folder in dev, S3 (KMS, versioning) in AWS | Vaibhav | done | ✓ |
| 13 | `backend/app/core/hashing.py` | Core | SHA-256 helpers for document identity and case-version manifest hashes | Vaibhav | done |  |
| 14 | `backend/app/core/audit_chain.py` | Core | Hash chain for append-only audit events | Vaibhav | done |  |
| 15 | `backend/app/core/decimal_ctx.py` | Core | Fixed Decimal context and safe conversion | Vaibhav | done |  |
| 16 | `backend/app/core/errors.py` | Core | Domain exception classes (pipeline failures, guard violations) | Vaibhav | done |  |
| 17 | `backend/app/models/base.py` | Data model | SQLAlchemy declarative base and shared columns (id, version, created_at) | Vaibhav | done | ✓ |
| 18 | `backend/app/models/case.py` | Data model | Case: issuer, IPO type, issue type, appraisal as-of time, state, pinned versions | Vaibhav | done | ✓ |
| 19 | `backend/app/models/case_version.py` | Data model | Case Version: frozen manifest of record IDs + versions and its hash | Vaibhav | done | ✓ |
| 20 | `backend/app/models/document.py` | Data model | Document: checksum identity, type, scope (case/bank), confidentiality, replaces-link | Vaibhav | done | ✓ |
| 21 | `backend/app/models/page.py` | Data model | Page: PDF index, printed label, section, text-layer/OCR flag, word boxes reference | Vaibhav | done | ✓ |
| 22 | `backend/app/models/field_candidate.py` | Data model | Field Candidate: one value per source/method with page and bounding box | Vaibhav | done | ✓ |
| 23 | `backend/app/models/extracted_field.py` | Data model | Extracted Field Record (required record): resolved value, availability, validation status, basis | Vaibhav | done | ✓ |
| 24 | `backend/app/models/calculated_metric.py` | Data model | Calculated Metric Record (required record): result or NM, formula, inputs, price basis | Vaibhav | done | ✓ |
| 25 | `backend/app/models/compliance_test.py` | Data model | Compliance Test Record (required record): rule, clause, threshold, actual per band, status | Vaibhav | done | ✓ |
| 26 | `backend/app/models/ic_note_section.py` | Data model | IC Note Section (required record): facts, narrative, sources, reviewer status, lock flag | Vaibhav | done | ✓ |
| 27 | `backend/app/models/audit_event.py` | Data model | Audit Event (required record): actor, action, before/after, reason, prev hash, hash | Vaibhav | done | ✓ |
| 28 | `backend/app/models/exception.py` | Data model | Exception: type, severity, blocking, linked records, status, resolution | Vaibhav | done | ✓ |
| 29 | `backend/app/models/snapshot.py` | Data model | Snapshot: source, URL, data as-of, retrieved at, stale and post-decision flags | Vaibhav | done | ✓ |
| 30 | `backend/app/models/policy_rule.py` | Data model | Policy Rule: versioned rule rows loaded from catalogue/policy_rules.yaml | Vaibhav | done | ✓ |
| 31 | `backend/app/models/pending_commitment.py` | Data model | Pending Commitment: amounts approved for other open IPOs | Vaibhav | done | ✓ |
| 32 | `backend/app/models/user.py` | Data model | User: role (Analyst, Reviewer, IC member, Admin) and confidentiality clearance | Vaibhav | done | ✓ |
| 33 | `backend/app/schemas/records.py` + `backend/tests/test_records_schema.py` + `backend/scripts/export_records.py` | Data model | The five required records with the problem statement's field names (checked against the PDF), built from one frozen case version; JSON export, Decimal as strings | Vaibhav | done |  |
| 34 | `backend/app/schemas/llm_io.py` + `backend/tests/test_llm_io.py` | Extraction | The JSON each prompt must return (narrative, vision table); strict-mode check; one schema per prompt file | Vaibhav | done |  |
| 35 | `backend/app/pipeline/states.py` | Pipeline | Case state machine: Draft → Ingesting → Extracting → Analysing → In review → Approved → Archived, plus named Failed states | Vaibhav | done |  |
| 36 | `backend/app/pipeline/orchestrator.py` | Pipeline | Runs stages in order and re-runs only downstream stages after a correction | Vaibhav | done (stages 2–8 inline: run_extraction, run_generate; a correction re-runs stages 6–7 through `api/writes.rerun_downstream`; the queue is row 84) | ✓ |
| 37 | `backend/app/pipeline/s1_ingest/service.py` | 1 Ingest | Registers uploaded files: checksum, metadata, scope, confidentiality (bank document types never Public); links duplicates | Vaibhav | done | ✓ |
| 38 | `backend/app/pipeline/s1_ingest/file_safety.py` | 1 Ingest | Content-type sniffing, size limit, encrypted/corrupt PDF rejection | Vaibhav | done |  |
| 39 | `backend/app/pipeline/s2_parse/text_layer.py` | 2 Parse/OCR | Streams pages through PyMuPDF; keeps words with coordinates; normalises rotation | Vaibhav | done | ✓ |
| 40 | `backend/app/pipeline/s2_parse/page_labels.py` | 2 Parse/OCR | Maps PDF page index to the printed page label | Vaibhav | done | ✓ |
| 41 | `backend/app/pipeline/s2_parse/ocr.py` + `backend/tests/test_ocr.py` | 2 Parse/OCR | OCR for scanned pages with Tesseract (API image): words in PDF points like the text layer's; table layout (shaded fill whitened, rules removed, second pass for missed words); whole-factor upscale of an image page; documented clean-ups; scanned anchor letter matches the text letter row by row; Jansatta ad equals the English ad | Vaibhav | done | ✓ |
| 42 | `backend/app/pipeline/s2_parse/tables.py` | 2 Parse/OCR | Table extraction (PyMuPDF table finder, pdfplumber's algorithm); header paths per cell; joins multi-page tables | Vaibhav | done | ✓ |
| 43 | `backend/app/pipeline/s3_classify/rules.py` | 3 Classify | Labels RHP/DRHP pages from the table of contents and section headings (SEBI ICDR headings) | Vaibhav | done | ✓ |
| 44 | ~~`backend/app/pipeline/s3_classify/llm_fallback.py`~~ | 3 Classify | Removed: not built in the prototype (design §14.1, 16 Dec 2026) |  | removed |  |
| 45 | `backend/app/pipeline/s4_extract/table_reader.py` | 4 Extract | Method A: maps parsed table cells to catalogue fields by statement (incl. other financial information: accounting ratios, non-GAAP reconciliations, capitalisation), row label and column period/basis; Fiscal banners; refusals as issues; stores cited candidates once | Vaibhav | done | ✓ |
| 46 | `backend/app/pipeline/s4_extract/vision_reader.py` + `backend/tests/test_vision_reader.py` | 4 Extract | Method B: the vision model transcribes the page image's tables; code maps them with table_reader (shared mapping, independent reading); box from the text layer only when the figure matches | Vaibhav | done | ✓ |
| 47 | `backend/app/pipeline/s4_extract/text_fields.py` + `backend/tests/test_text_fields.py` | 4 Extract | Extracts non-table fields (issuer, issue terms, dates, rating) from the text layer as cited candidates; prose groups (industry, risks, objects) left to the LLM extractor | Vaibhav | done | ✓ |
| 48 | `backend/app/pipeline/s4_extract/anchor.py` + `backend/tests/test_anchor.py` | 4 Extract | Parses the anchor allocation letter (text layer) into per-investor rows, totals and the MF and insurer schedules; cross-checks rows, totals, stated subtotals and schedule membership; category only from the letter's own schedules when they sum to their TOTAL; reads OCR'd letters too | Vaibhav | done | ✓ |
| 49 | `backend/app/pipeline/s5_validate/normalise.py` | 5 Validate | Parses numbers straight to Decimal; units (₹ lakh/crore/million), brackets, dashes, periods, basis | Vaibhav | done | ✓ |
| 50 | `backend/app/pipeline/s5_validate/resolver.py` | 5 Validate | Resolves each field from candidates via source hierarchy; raises Conflict beyond tolerance; table rows (anchor allocations, peers) agree only when every printed column does; a bank figure read for another industry or group than the current one is left out (`other_scope`); a scan and its text-layer copy of the same document (same type, date and figures) resolve to the text copy, OCR text differences logged as Info | Vaibhav | done | ✓ |
| 51 | `backend/app/pipeline/s5_validate/accounting_checks.py` | 5 Validate | Seven accounting consistency checks per reporting basis (check 2 deducts exceptional items as Schedule III prints them: sign-off pending) | Vaibhav | done | ✓ |
| 52 | `backend/app/pipeline/s5_validate/availability.py` + `backend/tests/test_availability.py` | 5 Validate | Marks missing fields critical/non-critical and applies rule-based Not applicable | Vaibhav | done | ✓ |
| 53 | `backend/app/pipeline/s5_validate/confidence.py` + `backend/tests/test_confidence.py` | 5 Validate | Runs the accounting checks on resolved values; lowers covered fields to Low with one exception per failing check; restores and resolves when it passes; never lowers reviewer-confirmed values | Vaibhav | done | ✓ |
| 54 | `backend/app/pipeline/s5_validate/snapshots.py` | 5 Validate | Flags stale and post-decision snapshots against the appraisal as-of time; post-decision and unapproved ones left out of resolution | Vaibhav | done |  |
| 55 | `backend/app/pipeline/s6_calculate/registry.py` | 6 Calculate | Metric registry: formula text, Excel formula, inputs, unit, period rule per metric | Vaibhav | done | ✓ |
| 56 | `backend/app/pipeline/s6_calculate/graph.py` | 6 Calculate | Metric dependency graph; cycle check at start-up; downstream recompute set | Vaibhav | done |  |
| 57 | `backend/app/pipeline/s6_calculate/financial.py` | 6 Calculate | Financial metrics: growth, CAGR, margins, ROE, ROCE, D/E, coverage, days, cash conversion | Vaibhav | done | ✓ |
| 58 | `backend/app/pipeline/s6_calculate/issue_valuation.py` | 6 Calculate | Issue and valuation metrics at both price-band ends: shares, market cap, P/E, EV/EBITDA, P/B, free float | Vaibhav | done | ✓ |
| 59 | `backend/app/pipeline/s6_calculate/anchor_metrics.py` | 6 Calculate | Anchor share of issue/QIB, top-5 concentration, mix by category | Vaibhav | done |  |
| 60 | `backend/app/pipeline/s6_calculate/bank_metrics.py` | 6 Calculate | Bank holding after allotment, stop-loss trigger, headroom per limit | Vaibhav | done |  |
| 61 | `backend/app/pipeline/s7_policy/loader.py` | 7 Policy | Safe-loads catalogue/policy_rules.yaml into versioned rule objects; merges the bank's private overlay and the case's board type (Mainboard, SME) | Vaibhav | done | ✓ |
| 62 | `backend/app/pipeline/s7_policy/evaluator.py` | 7 Policy | Evaluates R1–R7 and the checklist rules with a fixed operator set and band handling; uncertain input → Manual review; checklist items take the reviewer's recorded judgement | Vaibhav | done | ✓ |
| 63 | `backend/app/pipeline/s7_policy/rating_scale.py` | 7 Policy | Normalises agency ratings and outlooks to one ordinal scale | Vaibhav | done | ✓ |
| 64 | `backend/app/pipeline/s7_policy/limits.py` | 7 Policy | Issuer, annual, industry/group and CME limits with headroom and binding limit | Vaibhav | done | ✓ |
| 65 | `backend/app/pipeline/s7_policy/conclusion.py` | 7 Policy | Overall eligibility statement from rule statuses and deviations | Vaibhav | done | ✓ |
| 66 | `backend/app/pipeline/s8_generate/freeze.py` | 8 Generate | Freezes the case into a Case Version (manifest + hash) before any output is built; same records give the same version; Draft reasons | Vaibhav | done | ✓ |
| 67 | `backend/app/pipeline/s8_generate/excel_working.py` | 8 Generate | Builds the IPO Working with openpyxl: Inputs+sources, live formulas, policy, anchors, exceptions, sources sheets | Vaibhav | done | ✓ |
| 68 | `backend/app/pipeline/s8_generate/excel_recalc.py` + `backend/tests/test_excel_recalc.py` | 8 Generate | Recalculates the workbook in headless LibreOffice and reconciles every formula cell with Python; a mismatch raises Excel mismatch and blocks export | Vaibhav | done |  |
| 69 | `backend/app/pipeline/s8_generate/ic_note.py` | 8 Generate | Builds the IC Note in the DCM desk's own layout (catalogue/ic_note_template.yaml, bank-layout.1), then Annexure 2 with the policy's required contents; keeps verified facts, calculations, AI narrative and reviewer judgement apart; PDF via LibreOffice; IC Note Section records | Vaibhav | done | ✓ |
| 70 | `backend/app/pipeline/s8_generate/narrative_guard.py` | 8 Generate | LLM writes with placeholders; code fills numbers; post-check rejects unverified numbers and uncited claims; dates and period phrases only from the case's own records (KnownDates) | Vaibhav | done |  |
| 71 | `backend/app/pipeline/s8_generate/exception_report.py` | 8 Generate | Exception Report grouped by type and severity with source links | Kushagra | done |  |
| 72 | `backend/app/pipeline/s8_generate/audit_export.py` | 8 Generate | Audit log export with the problem statement's columns (CSV and the Audit Trail workbook), readable reviewer adjustments, hash chain result; the one definition of a case's events | Kushagra | done |  |
| 73 | `backend/app/pipeline/s8_generate/stamping.py` | 8 Generate | Stamps outputs with case ID, version, manifest hash, template version, time; Draft watermark; Simulated data label | Vaibhav | done | ✓ |
| 161 | `backend/app/pipeline/s8_generate/approval.py` | 8 Generate | What still blocks a case's approval (the list the screen shows); section approvals carried into a new case version only when the cited record versions, the printed text and the template version are unchanged, otherwise "Changes since approval" | Kushagra | done |  |
| 74 | `backend/app/llm/adapter.py` | LLM | Single interface for every LLM call (text and vision) | Vaibhav | done | ✓ |
| 75 | `backend/app/llm/router.py` | LLM | Routing by confidentiality (decision 0004): `local` and `azure_openai` see every level; Groq (prototype only) and the ChatGPT API Public only; `none` calls no model | Vaibhav | done |  |
| 76 | `backend/app/llm/cache.py` | LLM | Result cache keyed by checksum, page range, model ID, prompt version and code version | Vaibhav | done |  |
| 77 | `backend/app/llm/providers/mock.py` | LLM | Deterministic mock provider returning fixtures from tests/fixtures/llm/ | Vaibhav | done | ✓ |
| 78 | `backend/app/llm/providers/bedrock.py` + `backend/tests/test_bedrock.py` | LLM | Claude on Amazon Bedrock, an optional adapter for a deployment on AWS: configuration only, tested against a fake client, never called for real (decision 0004) | Kushagra | done |  |
| 79 | ~~`backend/app/llm/providers/openai_api.py`~~ | LLM | Removed: not built in the prototype (design §14.1, 16 Dec 2026) |  | removed |  |
| 80 | ~~`backend/app/llm/prompts/classify_page.v1.md`~~ | LLM | Removed: not built in the prototype (design §14.1, 16 Dec 2026) |  | removed |  |
| 81 | ~~`backend/app/llm/prompts/extract_field_group.v1.md`~~ | LLM | Removed: not built in the prototype (design §14.1, 16 Dec 2026) |  | removed |  |
| 82 | `backend/app/llm/prompts/vision_read_table.v1.md` | LLM | Prompt: transcribe every table on a page image as printed (title, unit note, headers, rows); never compute or infer | Vaibhav | done | ✓ |
| 83 | `backend/app/llm/prompts/narrative_section.v1.md`, `narrative_section.v2.md` | LLM | Prompt: Write one IC Note section using only {{placeholder}} IDs for numbers; no recommendation. v2 (live): dates and periods only from the Known periods and dates block | Vaibhav | done |  |
| 84 | ~~`backend/app/workers/queue.py`~~ | Workers | Removed: not built in the prototype (design §14.1, 16 Dec 2026) |  | removed |  |
| 85 | ~~`backend/app/workers/worker.py`~~ | Workers | Removed: not built in the prototype (design §14.1, 16 Dec 2026) |  | removed |  |
| 86 | `backend/app/catalogue/policy_rules.yaml` | Catalogue | Config: policy rules | Vaibhav | draft | ✓ |
| 87 | `backend/app/catalogue/source_hierarchy.yaml` | Catalogue | Config: source hierarchy |  | draft |  |
| 88 | `backend/app/catalogue/fields.yaml` | Catalogue | Config: fields | Vaibhav | draft | ✓ |
| 89 | `backend/app/catalogue/calculations.yaml` | Catalogue | Config: calculations; every metric names its definition_source and display rule (aligned to the bank's working, 14 Dec 2026) | Vaibhav | done | ✓ |
| 90 | `backend/app/catalogue/sections.yaml` | Catalogue | Config: sections and the headings that start them | Vaibhav | done | ✓ |
| 144 | `backend/app/catalogue/row_labels.yaml` + `backend/tests/test_table_reader.py` | Catalogue | Config: which statement and printed row label carry each financial field (method A) | Vaibhav | done | ✓ |
| 145 | `backend/app/pipeline/s6_calculate/records.py` | 6 Calculate | Stores engine results as Calculated Metric Records (append-only, unchanged results not rewritten, inputs cited by record and argument, keys no longer produced retired); calculate_case | Vaibhav | done | ✓ |
| 157 | `backend/app/pipeline/s7_policy/bank_figures.py` + `backend/tests/test_bank_figures.py` | 7 Policy | Cross-checks of the bank's own figures: the two CME figures differ (Medium) and the net worth the CME deck implies differs from the stated one (Low); Policy uncertainty, non-blocking, raised once while open | Vaibhav | done | ✓ |
| 156 | `backend/app/pipeline/s7_policy/confirmation.py` | 7 Policy | Reviewer's audited confirmation of the policy version (label, effective date, reason); applies only to the rule-set fingerprint it was given on; lifts the unconfirmed-version cap | Vaibhav | done | ✓ |
| 146 | `backend/app/pipeline/s7_policy/records.py` | 7 Policy | Stores rule results as Compliance Test Records (append-only, reviewer notes and deviations carried); evaluate_case | Vaibhav | done | ✓ |
| 147 | `backend/tests/test_generate.py` + `backend/migrations/versions/0003_metric_note.py` | Tests | Generate stage: both files from one frozen version, live formulas on input cells, DRAFT while critical open, recommendation empty, rerun gives the same version | Vaibhav | done | ✓ |
| 148 | `backend/app/pipeline/s8_generate/narrative.py` | 8 Generate | Strengths and Key risks from the RHP's own pages: public-source placeholders only, guarded, cited; Narrative guard exception when a sentence is blocked; locked sections kept | Vaibhav | done | ✓ |
| 149 | `backend/tests/test_llm.py` + `backend/tests/fixtures/llm/narrative_section/` | Tests | Router refuses non-Public data for Groq/OpenAI, retry on invalid JSON, cache, mock replay and recording, Groq 429 backoff, no key in errors; recorded Groq fixtures | Vaibhav | done | ✓ |
| 150 | `backend/app/pipeline/s4_extract/industry_map.py` + `backend/app/catalogue/industry_map.yaml` | 4 Extract | Issuer industry (RHP wording) to the bank's industry category by an explicit table (simulated); ambiguous or unmapped gives a Policy uncertainty exception and R6 Manual review; a reviewer's pick is used as is | Vaibhav | done | ✓ |
| 151 | `backend/tests/test_industry_map.py` | Tests | Table names only the bank's categories; defence electronics ambiguous; whole-word matching; mapped category cited to its row; reviewer pick; one exception, resolved once the category is known | Vaibhav | done | ✓ |
| 152 | `backend/app/pipeline/s4_extract/peers.py` + `backend/tests/test_peers.py` | 4 Extract | Listed industry peers from the RHP's comparison table: fixed SEBI header only; P/E = price / diluted EPS within rounding; highest, lowest and average match the section's summary; otherwise nothing stored; printed average P/E as its own cited field; a standalone peer named in the note | Vaibhav | done | ✓ |
| 153 | `backend/scripts/recalc_check.py` + `backend/tests/test_recalc_check.py` + `make recalc-check` + `backend/.dockerignore` | Tools | Tonbo end to end in a throwaway SQLite database inside the API image; reports the LibreOffice recalculation: formula cells reconciled against Python and every mismatch; exit 1 on a mismatch or no LibreOffice | Vaibhav | done | ✓ |
| 91 | `backend/app/catalogue/ic_note_template.yaml` | Catalogue | Config: ic note template | Vaibhav | draft |  |
| 92 | `backend/tests/test_normalise.py` | Tests | Number/unit/period parsing cases from design §4.5 | Vaibhav | done |  |
| 93 | `backend/tests/test_resolver.py` | Tests | Source hierarchy and conflict cases from design §9.1 | Vaibhav | done |  |
| 94 | `backend/tests/test_accounting_checks.py` | Tests | Seven checks from design §7.3 | Vaibhav | done |  |
| 95 | `backend/tests/test_calculations.py` | Tests | Every metric in design §7 incl. NM guards and both price bands | Vaibhav | done |  |
| 96 | `backend/tests/test_policy.py` | Tests | R1–R7 status rules and conclusion rule from design §8 | Vaibhav | done |  |
| 97 | `backend/tests/test_narrative_guard.py` | Tests | Unverified number, unknown placeholder, uncited claim cases from design §4.9; known and unknown dates and period phrases | Vaibhav | done |  |
| 98 | `backend/tests/test_scenarios.py` | Tests | Scenario tests from design §13.1 | Kushagra | done |  |
| 99 | `backend/tests/test_resilience.py` | Tests | Failure and resilience tests from design §13.3 | Kushagra | done |  |
| 100 | `frontend/src/api/client.ts` | Frontend | Typed API client; the only module that talks to the backend. | Rashmi | done | ✓ |
| 101 | `frontend/src/pages/Overview.tsx` | Frontend | Case overview: stages, exception counts, conclusion banner. | Rashmi | starter |  |
| 102 | `frontend/src/pages/ReviewWorkspace.tsx` | Frontend | Three-pane review: record list, value detail with candidates, source page with highlight. | Rashmi | starter | ✓ |
| 103 | `frontend/src/pages/PolicyChecks.tsx` | Frontend | R1–R7 table with status per price band and limits/headroom. | Rashmi | starter |  |
| 104 | `frontend/src/pages/Exceptions.tsx` | Frontend | Exception report grouped by type/severity; resolve or accept with reason. | Rashmi | starter |  |
| 105 | `frontend/src/pages/IcNotePreview.tsx` | Frontend | IC Note sections with Extracted/Calculated/AI tags and section approval. | Rashmi | starter |  |
| 106 | `frontend/src/pages/AuditTrail.tsx` | Frontend | Audit events with hash-chain verification badge and export. | Rashmi | starter |  |
| 107 | `frontend/src/components/PdfViewer.tsx` | Frontend | PDF.js page viewer that draws the cited bounding box. | Rashmi | starter | ✓ |
| 108 | `frontend/src/components/BasisToggle.tsx` | Frontend | Consolidated / Standalone switch for every financial view. | Rashmi | done |  |
| 109 | `data/gold/tonbo_gold.yaml` | Data | Gold set: confirm every value against the RHP with page numbers | Vaibhav | done (22 values confirmed with citations) | ✓ |
| 110 | `data/simulated/ (4 files)` | Data | Synthetic exposure summary (with bank figures and CME rows), pending commitments, policy extract and the policy overlay of limits (labelled Simulated data) | Vaibhav | done | ✓ |
| 111 | `scripts/eval_gold.py` + `backend/tests/test_eval_gold.py` | Evaluation | Scores extraction against data/gold/*.yaml: field-level accuracy, coverage and citation coverage; `--expected` scores the five rubric lines (completeness: sections present and printing no gap; not-printed fields on their catalogue-declared derivation) | Vaibhav | done |  |
| 112 | `backend/scripts/seed_demo.py` + `backend/tests/test_seed_demo.py` + `make demo` | Evaluation | Loads the frozen Tonbo demo case through the API in-process: demo users and case with the frontend mocks' fixed IDs, eight documents (both anchor copies, the Jansatta scan, simulated bank files), one full run with the mock LLM replaying recorded answers; idempotent; prints a fingerprint of the results (reproducible) | Vaibhav | done | ✓ |
| 113 | `infra/aws-plan.md` | Infra | AWS plan sized to USD 100 + cost per IPO | Vaibhav | done |  |
| 171 | `infra/aws/` (guide, compose file, nginx, setup, seed and packaging scripts) | Infra | Single-server demo deployment on AWS: EC2 + S3 + CloudFront behind one shared password; step-by-step guide in `infra/aws/README.md` | Kushagra | in progress |  |
| 114 | `backend/app/pipeline/s1_ingest/version_diff.py` + `backend/tests/test_version_diff.py` | 1 Ingest | Field-level diff between declared document versions (DRHP → RHP → addendum, a replaced document); latest wins; compared by the resolver's rule, both sides cited; a different period wording matched on the period end; IPO Working "Version changes" sheet; `GET /cases/{id}/version-diff` (masked above clearance) | Vaibhav | done |  |
| 115 | `backend/app/pipeline/s5_validate/sanity_checks.py` | 5 Validate | SEBI structural checks on issue terms (band cap ≤ 120% floor, lot × price, issue size = shares × price) | Vaibhav | done | ✓ |
| 116 | `backend/app/pipeline/s4_extract/exposure.py` + `backend/tests/test_exposure.py` | 4 Extract | Parses the Capital Market Exposure summary (CSV/XLSX) and the commitment ledger into holding, industry/group utilisation and pending commitments, cited to cells, each industry/group figure tagged with the name it was read for; Simulated data enforced; equivalent industries shown with the reason; `bank.group_rows` (no group rows: group fields Not applicable by rule) | Vaibhav | done | ✓ |
| 117 | `backend/app/pipeline/s4_extract/policy_extract.py` | 4 Extract | Reads policy version, effective date and clause refs from the scanned policy; human confirms |  | stub |  |
| 118 | `backend/app/llm/providers/groq.py` | LLM | Groq provider (prototype only), Public documents only; 429 backoff; decision 0002; on the shared OpenAI-compatible client | Vaibhav | done | ✓ |
| 164 | `backend/app/llm/providers/openai_compat.py` | LLM | Shared OpenAI-compatible client (Groq, local, Azure OpenAI): temperature 0, strict json_schema, 429/5xx backoff, no key in errors | Vaibhav | done |  |
| 165 | `backend/app/llm/providers/local.py` | LLM | Self-hosted open-weight model (Ollama, vLLM): the production default, every confidentiality level (decision 0004) | Vaibhav | done |  |
| 166 | `backend/app/llm/providers/azure_openai.py` | LLM | Azure OpenAI in the bank's own tenant: configuration only, tested against a mocked transport (decision 0004) | Vaibhav | done |  |
| 167 | `backend/tests/test_llm_routing.py` | Tests | Routing matrix, `none` mode (full run, vision skipped), local and Azure providers without network, Confidential RHP never sent to Groq, bank files never in a narrative | Vaibhav | done |  |
| 119 | `backend/app/models/enums.py` | Data model | Every enumerated value, stored with the design's wording | Vaibhav | done | ✓ |
| 120 | `backend/alembic.ini` + `backend/migrations/env.py` | Data model | Alembic setup for SQLite and PostgreSQL | Vaibhav | done | ✓ |
| 121 | `backend/migrations/versions/0001_initial_schema.py` | Data model | First migration: all 16 tables | Vaibhav | done | ✓ |
| 122 | `backend/tests/test_models.py` | Tests | Required records, exact Decimals, append-only, optimistic lock, audit chain on rows | Vaibhav | done |  |
| 123 | `backend/tests/test_migrations.py` | Tests | Upgrade head equals the models; downgrade removes every table | Vaibhav | done |  |
| 124 | `backend/app/pipeline/s6_calculate/engine.py` | 6 Calculate | Runs every metric per basis, price band and period; NM, Unsupported and Conflict guards; MixedBasisError | Vaibhav | done | ✓ |
| 125 | `docs/api-contract.md` | Contract | Frontend ↔ backend API: every endpoint, request and response shape (design §5), errors, conventions | Vaibhav | done | ✓ |
| 126 | `backend/scripts/make_frontend_mocks.py` | Contract | Generates frontend/src/mocks from the gold set and simulated data by running the real engines | Vaibhav | done |  |
| 127 | `frontend/src/api/types.ts` | Frontend | TypeScript types, one-to-one with docs/api-contract.md | Rashmi | done | ✓ |
| 128 | `frontend/src/api/mockServer.ts` | Frontend | In-browser mock API for VITE_USE_MOCKS=true; writes apply to an in-memory copy | Rashmi | done |  |
| 129 | `frontend/src/api/hooks.ts` | Frontend | TanStack Query hooks and mutations over client.ts | Rashmi | done | ✓ |
| 130 | `frontend/src/mocks/*.json` (15 files) | Frontend | Illustrative Tonbo-shaped responses per endpoint; generated by #126, do not hand-edit | Rashmi | done |  |
| 131 | `frontend/src/App.tsx` + `main.tsx` | Frontend | App shell, navigation and routes: the case list at /, then /cases/:caseId/<screen> with an All cases link | Rashmi | starter |  |
| 168 | `frontend/src/pages/Cases.tsx` | Frontend | Case list (every case the user may read, newest first) and the New case form (Analyst only; appraisal as-of typed in India time) | Vaibhav | done |  |
| 169 | `frontend/src/components/AppShell.tsx` | Frontend | Site frame: top bar (product mark, signed-in user, switch user, sign out), footer, and the demo sign-in page with the four roles | Vaibhav | done |  |
| 170 | `backend/app/api/cases.py` (archive) + `backend/tests/test_case_archive.py` | API | Archive a case: Reviewer or Admin, with a reason, any state but a running one; read-only and kept, never deleted; Archive case button on the case banner, Show archived on the case list | Vaibhav | done |  |
| 132 | `frontend/src/components/StatusBadge.tsx` + `SimulatedBadge.tsx` | Frontend | Status chips; the Simulated data label | Rashmi | done |  |
| 133 | `frontend/src/components/ui/` | Frontend | shadcn/ui components (button, badge, card, table, tabs, textarea, dialog, separator, skeleton) | Rashmi | done |  |
| 134 | `frontend/` config (`package.json`, `vite.config.ts`, `tsconfig*.json`, `components.json`, `src/index.css`) | Frontend | Vite, TypeScript, Tailwind v4 design tokens, shadcn setup, /api proxy | Rashmi | done |  |
| 135 | `backend/tests/test_sanity_checks.py` | Tests | Band cap, Mainboard minimum application value, stated issue size; Fail → Low confidence exception, never corrected | Vaibhav | done | ✓ |
| 136 | `data/sources.yaml` | Data | Source PDF list: SHA-256, size, date, as-of status, sharing; PDFs live in the team Drive | Vaibhav | done | ✓ |
| 137 | `backend/scripts/check_sources.py` + `backend/tests/test_check_sources.py` | Data | Checks local data/raw against data/sources.yaml | Vaibhav | done |  |
| 138 | `backend/tests/test_storage.py` + `test_file_safety.py` + `test_ingest.py` | Tests | Storage contract (local and S3), file safety, ingest (checksum identity, versions, audit) | Vaibhav | done | ✓ |
| 159 | `backend/tests/test_exception_report.py` | Tests | Exception Report: grouping, linked records and source pages, frozen version and stamp, exceptions raised after the freeze, PDF | Kushagra | done |  |
| 160 | `backend/tests/test_audit_export.py` | Tests | Audit Trail export: equals the event list, problem statement's columns, tampered or deleted event shown as a broken chain | Kushagra | done |  |
| 162 | `backend/tests/test_case_approval.py` | Tests | Case approval: each blocker, maker-checker, role, stale version, locked afterwards; approvals carried or withdrawn with their audit events | Kushagra | done |  |
| 139 | `backend/tests/test_text_layer.py` + `test_page_labels.py` | Tests | Streaming, rotation, stored words, idempotent parse; printed labels incl. real RHP gold pages and the DRHP numbering jump | Vaibhav | done | ✓ |
| 140 | `backend/tests/test_tables.py` | Tests | Header paths, spanning and partial headers, row groups, missed column rule, continued tables joined, rotated pages, cache; real RHP statements | Vaibhav | done | ✓ |
| 141 | `backend/tests/test_classify_rules.py` | Tests | Contents parsing, heading matching, section mapping; real RHP matches gold and contents; DRHP | Vaibhav | done | ✓ |
| 142 | `backend/app/pipeline/s4_extract/period_basis.py` + `backend/tests/test_period_basis.py` | 4 Extract | Reporting basis per period from the RHP's own words; basis per table column with page evidence | Vaibhav | done | ✓ |
| 143 | `backend/app/pipeline/s6_calculate/issuer_reported.py` | 6 Calculate | Issuer's own printed figure beside a Non-comparable metric, labelled and cited; never a calculation input | Vaibhav | done | ✓ |
| 172 | `backend/app/pipeline/s8_generate/bank_sheets.py` + `backend/app/catalogue/bank_working.yaml` + `backend/tests/test_bank_sheets.py` | 8 Generate | The IPO Working's first two sheets, "IPO working" and "IPO Summary", cell for cell in the desk's layout: live links to cited records, the desk's formulas reconciled by LibreOffice, Pending until the reviewer enters the funding rates; `values()` gives the IC Note the same figures | Vaibhav | done | ✓ |
| 173 | `backend/app/pipeline/s8_generate/ic_note_bank.py` + `backend/tests/test_ic_note_bank.py` | 8 Generate | The IC Note's sections in the desk's layout: memo, executive summary, limits, current exposure, proposal, investment policy, regulatory limits, sign-off, Annexure 1; each table cited and tagged, gaps listed as Not available | Vaibhav | done | ✓ |
| 174 | `backend/app/pipeline/s4_extract/headings.py` + `backend/tests/test_headings.py` | 4 Extract | The RHP's competitive strengths and business strategies as its own bold headings (Our Business), cited; fewer than two is an issue, never a guess | Vaibhav | done | ✓ |
| 155 | `backend/app/pipeline/s4_extract/board.py` + `backend/tests/test_board.py` | 4 Extract | Board of directors from the Management section's numbered entries (name, designation, DIN), cited; numbering and DIN checks | Vaibhav | done | ✓ |
| 154 | `backend/app/pipeline/s4_extract/kpi_table.py` + `backend/tests/test_kpi_table.py` | 4 Extract | The RHP's printed KPIs (ROE, ROCE) from its KPI tables, per period and basis, cited by cell; units guard | Vaibhav | done | ✓ |
