<div align="center">

# IPO Appraisal Copilot

**Team Cipher · BIT Mesra**
AUreka Hackathon by AU Small Finance Bank · Use Case 2: AI-Powered IPO Note and Investment Working Automation

### Every number traceable. Every rule checked. Every decision human.

![Tests](https://img.shields.io/badge/tests-1719%20passed-2ea44f)
![Python](https://img.shields.io/badge/python-3.11-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-backend-009688?logo=fastapi&logoColor=white)
![React](https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=black)
![Docker](https://img.shields.io/badge/Docker-compose-2496ED?logo=docker&logoColor=white)

</div>

A bank's treasury desk has three bidding days to decide whether to apply for an IPO, and the evidence sits in a
554-page prospectus. IPO Appraisal Copilot reads the IPO documents, pulls out every figure with the page it came
from, computes the valuation, tests the bank's investment policy and drafts the IPO Working (Excel) and the IC Note
(Word and PDF). It never recommends and never decides: it prepares a cited first draft, the policy rules decide
each check, and a person reviews, corrects and approves everything.

## Contents

- [Results at a glance](#results-at-a-glance)
- [Demo](#demo)
- [Screenshots](#screenshots)
- [The problem](#the-problem)
- [How it works](#how-it-works)
- [Six safeguards](#six-safeguards)
- [Policy engine](#policy-engine)
- [The AI, boxed in](#the-ai-boxed-in)
- [Roles and access](#roles-and-access)
- [Audit and security](#audit-and-security)
- [The four outputs](#the-four-outputs)
- [Tech stack](#tech-stack)
- [Quick start](#quick-start)
- [Tests and evaluation](#tests-and-evaluation)
- [Repo structure](#repo-structure)
- [API overview](#api-overview)
- [Design decisions and assumptions](#design-decisions-and-assumptions)
- [Known limits and roadmap](#known-limits-and-roadmap)
- [Team](#team)
- [Data notice](#data-notice)

## Results at a glance

Measured on the reference case, **Tonbo Imaging India Ltd** (offer for sale, price band ₹665–700), using the
bank's own input package, scored against the bank's expected IPO Working and IC Note, with the code of 15 to 18 Dec
2026. Full method and every caveat: [`docs/evaluation-report.md`](docs/evaluation-report.md).

| Rubric line (weight) | Result | How it was measured |
| --- | --- | --- |
| Extraction accuracy (20%) | **49 / 49 (100%)** | Every field the bank's expected working states (issuer, offer, dates, anchor, shareholding, rating, directors, restated financials by basis and period), compared after converting to the key's unit and rounding |
| Numerical accuracy (20%) | **59 / 59 (100%)** | Every calculation in the bank's working (issue size, market cap and multiples at both band ends, EPS, growth, margins, returns, limits) compared with our Python engine |
| Source traceability (15%) | **108 / 108 (100%)** | Every correct value carries document, PDF page, printed page label, section and box; every calculation traces to its inputs |
| Policy compliance (15%) | **17 / 17 (100%)** | Rules R1–R7, the RBI defaulter check, the deviation status and 8 regulatory and internal limits: status and value compared with the bank's |
| Output completeness (10%) | **20 / 22 sections (91%)** | A section counts only if it is present and prints no gap. The 2 gaps are stated in the report (§2, §5) |
| Productivity (10%) | **296 s** for one full run, upload to outputs; **2.7 s** to regenerate after a reviewer input | The system's time is measured. The timed manual baseline is reported separately; no percentage saving is claimed |
| Usability and audit (10%) | Scripted walkthrough and **1,719 automated tests** | [`docs/demo-script.md`](docs/demo-script.md) and the API tests listed in the evaluation report §7 |

**Matched against the bank's expected files, cell by cell** (layout and values; evaluation report §2.1):

| Output | Equal | Why the rest differ |
| --- | --- | --- |
| IPO Working (the desk's "IPO working" and "IPO Summary" sheets) | **381 / 451 cells (84%)** | 52 cells show `#REF!` in the bank's own sheet (we hold the formula the label describes); values typed in the bank's sheet with no source in any input, and the cells built on them; stale or misspelt labels; policy cells worded from the rules or left at Manual review by design; anchor cells the bank leaves at zero; a date shown with a time |
| IC Note (every table cell) | **137 / 172 cells (80%)** | Corrections from the RHP where the sample has a slip, prose the desk writes itself (a reviewer box with the RHP pages instead), and number formats |
| Excel formulas | **453 / 453** | The workbook is recalculated in LibreOffice and every formula cell reconciled with Python |

**On other companies' RHPs** (2 Jan 2027, evaluation report §5.1): on 49 RHPs the readers had never seen (45 Mainboard, 4
SME), in five tests, the first run read **6,478 of 7,513 printed values correctly (86.2%)**, 44 wrongly (0.6%), and marked
the rest as conflicts or Not available. By test it ranged from 72% to 95.5%; in the last one eight of 13 companies scored
92% or more, three came out mostly empty and one RHP crashed the PDF library (the causes are fixed since, which no new blind
test has measured yet). That is after correcting slips in our own
answer keys: with the keys as first made it is 83.3%, and the report shows both. The code of 18 Dec read 14%. The
keys and the benchmark are in this repository ([`data/bench`](data/bench), [`scripts/bench_rhp.py`](scripts/bench_rhp.py)).
On nine price band ads it had never seen, the first run read **114 of 123 facts, none wrongly**, with every price band and
lot size right (1 Jan 2027, [`scripts/bench_ads.py`](scripts/bench_ads.py)).

A separate check on the public documents, against our own hand-labelled key of 31 values confirmed against the
RHP page by page ([`data/gold/tonbo_gold.yaml`](data/gold/tonbo_gold.yaml)): **30 / 31 correct**. The one missing
value is the issuer-reported revenue growth, which no reader extracts yet (the engine still computes growth from
the restated statements).

## Demo

- **Live demo:** https://13-201-238-73.sslip.io/ (username and password are in the submission form)
- **Demo video:** https://youtu.be/zeIrt2nMDVM

The demo case is Tonbo Imaging, built from the public documents. The bank's own figures in it (exposure, limits,
policy values) are simulated and labelled **Simulated data**; every IPO figure comes from the RHP, cited.

What to click (the five things the bank asked to see), as the **Demo Reviewer**:

1. **Table validation.** Review workspace → Financials → *Revenue from operations, FY26, Consolidated: ₹362.65
   crore, High*. Click it: the RHP opens at printed page 89 with the figure boxed. The readings panel shows the
   table parser and the vision reader agreeing.
2. **Valuation calculation.** Metrics → *P/E, FY26, Consolidated: 74.87 at ₹665, 78.81 at ₹700*. Open it to see
   the formula, its sourced inputs and the Excel cell that recomputes it.
3. **Policy-limit check.** Policy checks → R1–R7 at both ends of the price band, the limits and headroom tables,
   and R6 (industry exposure) held at Manual review because "defence electronics" maps to two of the bank's
   industry categories. The system does not choose.
4. **Source conflict.** Exceptions → *Conflicting value, High*: computed P/E 78.81 / 74.87 against the price band
   ad's printed 78.83 / 74.89, which is on diluted EPS. Two sources disagree beyond tolerance, so nothing is picked
   until a reviewer clicks **Use the computed value** with a reason.
5. **Reviewer override.** Policy checks → banner *policy version UNCONFIRMED* → **Confirm policy version** with a
   version label, effective date and reason. The analyst who made the case is refused; the confirmation goes into
   the audit trail.

Then open **Audit trail** (hash chain verified) and **Outputs** (the four files, stamped with the frozen version's
manifest hash). The full five-minute script, with what to say: [`docs/demo-script.md`](docs/demo-script.md).

## Screenshots

From the public demo (simulated bank figures, labelled on screen).

| Review workspace: value, readings and the RHP page | Policy checks at both band ends |
| --- | --- |
| ![Review workspace](docs/screenshots/review-workspace.png) | ![Policy checks](docs/screenshots/policy-checks.png) |
| **Exceptions for a person to decide** | **IC Note, section by section** |
| ![Exceptions](docs/screenshots/exceptions.png) | ![IC Note](docs/screenshots/ic-note.png) |
| **Audit trail with hash chain check** | **Outputs from one frozen version** |
| ![Audit trail](docs/screenshots/audit-trail.png) | ![Outputs](docs/screenshots/outputs.png) |

More: [case list](docs/screenshots/case-list.png) · [case overview](docs/screenshots/overview.png)

## The problem

- **A 554-page RHP** for one IPO, plus price band ads (some scanned, in English and Hindi), the anchor allocation
  filing, the bank's investment policy and its exposure summary.
- **7 policy rules** to test, some at both ends of the price band, against limits that change with the bank's
  current exposure.
- **3 working days of bidding** to do it in (Tonbo: 15 to 19 Oct 2026).
- Figures are **retyped by hand** from PDF into Excel and Word, so a typo can reach the Investment Committee.
- Sources **disagree** (the printed P/E against the computed one), and nobody records which was chosen or why.
- **No audit trail** of who changed what.

## How it works

The LLM extracts, code computes, rules decide, a human approves. Eight stages, then human review; a correction
re-runs only the stages after it.

```mermaid
flowchart LR
    A["1 Ingest<br/>checksums, versions"] --> B["2 Parse and OCR<br/>text layer, Tesseract eng+hin"]
    B --> C["3 Classify pages<br/>RHP sections"]
    C --> D["4 Extract<br/>two independent readings"]
    D --> E["5 Validate<br/>sources, conflicts, accounting checks"]
    E --> F["6 Calculate<br/>Decimal, both band ends"]
    F --> G["7 Policy<br/>YAML rules R1-R7 and limits"]
    G --> H["8 Generate<br/>Excel, IC Note, reports"]
    H --> R{"Human review"}
    R -- "correct a value, resolve a conflict" --> F
    R -- "approve every section, then the case" --> O["Frozen outputs<br/>stamped with the manifest hash"]
```

The life of one value, from the PDF page to the outputs:

```mermaid
sequenceDiagram
    participant P as RHP page
    participant X as Extract, stage 4
    participant V as Validate, stage 5
    participant R as Reviewer
    participant A as Audit chain
    participant O as Excel and IC Note
    P->>X: table parser reads the text layer
    P->>X: vision reader reads the page image
    X->>V: candidates, each with document, page, label and box
    V->>V: compare readings and sources, run accounting checks
    alt readings agree within tolerance
        V->>R: shown as Auto-validated, High
    else sources disagree
        V->>R: Conflict exception, nothing picked
    end
    R->>A: confirm or correct, with a reason (new version, old kept)
    A->>A: event hashed with the previous event's hash
    R->>O: outputs built from one frozen case version
```

<details>
<summary>What each stage does, with timings from the bank-package run</summary>

Wall-clock seconds for one full run (evaluation report §3):

| Stage | What runs | Seconds |
| --- | --- | ---: |
| 2 Parse | Text layer with word boxes and printed page labels; OCR (English and Hindi) of scanned pages | 165.5 |
| 3 Classify | Each page labelled with its RHP section by rules (table of contents, headings) | 1.4 |
| 4 Extract | Text fields, tables (restated financials, KPIs), anchor rows, peers, board, promoter rows | 116.5 |
| 4 Vision | Second reading of the same tables from the page image | 3.3 |
| 4 Bank files | Exposure summary and commitment ledger | 0.1 |
| 5 Validate | Source resolution and conflicts, accounting checks, confidence bands | 0.9 |
| 6 Calculate | 229 metric values, price-dependent ones at both band ends | 0.2 |
| 7 Policy | R1–R7, the checklist and the bank's limits | 0.1 |
| 8 Freeze | Case version and manifest hash | 0.3 |
| 8 Excel | IPO Working built, recalculated in LibreOffice, reconciled with Python | 2.3 |
| 8 IC Note | Word note from the frozen version, then PDF through LibreOffice | 1.5 |
| 8 Store | Write-once output storage | 0.1 |

Parsing and extraction take 97% of the time and run once per document; a correction never repeats them.

</details>

## Six safeguards

Each one is in the code and covered by tests.

| Safeguard | The risk it removes | Where |
| --- | --- | --- |
| **Click to source** | A number nobody can check. Every value carries document, PDF page index, printed page label, section and box, and the review screen opens the page with the box drawn | `api/serializers.py` (citation), `frontend/src` (react-pdf viewer) |
| **Two independent readings** | One reader's mistake becoming a fact. Tables are read by a parser on the text layer and by a vision reader on the page image; a value is High only when independent methods agree | `pipeline/s4_extract/`, `pipeline/s5_validate/` |
| **Accounting checks** | A misread line passing unnoticed. Seven checks: assets = equity + liabilities, income to PBT, PBT − tax = PAT, EPS, cash roll-forward, segment revenue, summary against statement. A failure is an exception, never a silent fix | `pipeline/s5_validate/accounting_checks.py` |
| **Both price bands** | A check that passes at one end and fails at the other. Every price-dependent metric and check runs at ₹665 and at ₹700 | `catalogue/calculations.yaml` (`price_basis`), `pipeline/s7_policy/` |
| **Consolidated vs standalone** | Mixing two sets of accounts in one ratio. Consolidated by default, standalone on a toggle; a metric whose inputs mix the two raises `MixedBasisError` | `pipeline/s6_calculate/engine.py` |
| **Narrative guard** | The AI inventing a number or a claim. The AI writes with placeholders; code fills the numbers from verified records; any sentence with an unplaced number, no page citation or an unsupported claim word is blocked and raised as an exception | `pipeline/s8_generate/narrative_guard.py` |

## Policy engine

The rules are data, not code: [`backend/app/catalogue/policy_rules.yaml`](backend/app/catalogue/policy_rules.yaml),
loaded with `yaml.safe_load` and evaluated with a fixed set of operators (never `eval`). Thresholds are those of the
problem statement, Task 4.

| Rule | Check | Tested at | When it is not a clean Pass |
| --- | --- | --- | --- |
| R1 | Credit rating BBB− with a Stable or Positive outlook, or better | Once | Manual review if no rating is found |
| R2 | Post-issue market cap ≥ ₹2,000 crore | Both band ends | Conditional if it passes at the upper end only |
| R3 | Profitable in each of the three preceding full fiscal years | Once | Manual review if a year or the profit definition is missing |
| R4 | Post-issue free float ≥ 10% | Both ends when there is a fresh issue | Conditional if the result differs between ends |
| R5 | Bank holding after allotment below 1% | Both ends; the lower end is the worst case | Conditional if below 1% only at the upper end |
| R6 | Industry or group allotment ≤ ₹50 crore | Once | Manual review when the industry or group cannot be settled |
| R7 | 5% stop-loss from acquisition price | Both ends, before allotment | Always Conditional: a monitoring condition after purchase, never a Pass |

- **What makes up 17 / 17:** R1–R7, the RBI defaulter check, the deviation status, and 8 regulatory and internal
  limits (limit, current exposure, pending commitments, amount tested, headroom).
- **Uncertainty gives Manual review,** never Pass or Fail. Qualitative conditions (track record, litigation,
  defaults, listing, conflict of interest, RBI defaulter list) stay at Manual review with their RHP evidence pages
  until a reviewer records them.
- **Versioned.** Each result carries the rule-set version. A rule edit creates a new version under maker-checker.
- **The policy version stays `UNCONFIRMED`** until a reviewer confirms it, because the bank's policy extract prints
  no version or effective date. Until then the best automated conclusion is capped. Even after it, the best
  automated conclusion is "Eligible subject to conditions"; the Recommendation section is always left to a person.

## The AI, boxed in

**What the AI does:**
- A second, independent reading of tables from the page image.
- Draft the *Competitive strengths* and *Key risks* sections from the RHP's own passages, writing `{{placeholder}}`
  IDs where numbers go.

**What it never does:** compute anything, apply a threshold, write a number into the note, pick between sources,
or recommend. Every call goes through one adapter, [`backend/app/llm/adapter.py`](backend/app/llm/adapter.py).

**Which documents each provider may see** ([`llm/router.py`](backend/app/llm/router.py), checked in code before any
network call; [decision 0004](docs/decisions/0004-llm-routing-inside-the-bank.md)):

| Provider (`LLM_PROVIDER`) | What it is | May see |
| --- | --- | --- |
| `mock` | Replays recorded answers; no network. Default for development, tests and the demo | n/a |
| `local` | A self-hosted open-weight model (Ollama or vLLM) inside the bank | Public, Internal, Confidential |
| `azure_openai` | Azure OpenAI in the bank's own tenant | Public, Internal, Confidential |
| `groq` | Hosted API, **prototype only** | Public only |
| `bedrock` | Optional adapter for AWS; may process requests outside India | Public only |
| `none` | No AI at all; the AI sections say Not available and the run goes on | nothing |

**Production order:** a self-hosted model inside the bank, then Azure OpenAI in the bank's tenant, then `none`.
Confidential documents go only to a model inside the bank, or to no AI.

**Every external model used** ([`docs/disclosure.md`](docs/disclosure.md)):

| Model | Provider | Used for | Data sent |
| --- | --- | --- | --- |
| `openai/gpt-oss-120b` | Groq | Strengths and Key risks drafts | Passages of the public RHP only |
| `qwen/qwen3.8-27b` | Groq | Reading table images | Page images of public documents only |
| `phi4-mini` (open weights) | Ollama on our own laptop, no network | The same drafts for the Confidential bank-package run | Nothing leaves the machine |

The demo replays recorded answers from `backend/tests/fixtures/llm/`. Azure OpenAI and Bedrock are configuration
only: tested against mocks, never called.

## Roles and access

| Role | What they do in the app |
| --- | --- |
| **Analyst** (maker) | Creates a case, uploads the documents, runs the analysis, enters the amount tested, corrects values and edits note sections, generates the outputs |
| **Reviewer** (checker) | Corrects values with a reason, resolves exceptions and conflicts, confirms the policy version, approves note sections, archives cases |
| **Reviewer** (second person) | Approves the case. The app refuses anyone who created the case (`ensure_not_maker`) |
| **IC Member** | Records an approved deviation against a failed rule, and can request changes to a section |
| **Admin** | Archives cases; sees no case data |

Each user also has a **clearance**: Public, Internal or Confidential. A figure from a document above the user's
clearance shows as **Restricted** on screen and in the audit export. Downloading the Excel and IC Note of a case
with a Confidential document needs Confidential clearance, and every access to Confidential data is logged as an
audit event.

## Audit and security

- **Hash-chained audit trail.** Every action by a person or the system is an event that carries the hash of the
  one before it. `GET /cases/{id}/audit-events/verify` re-checks the whole chain.
- **Nothing is overwritten.** A correction creates a new version; the original readings are kept. Cases are
  archived with a reason, never deleted.
- **Frozen versions.** Outputs come from one frozen case version, stamped with its manifest hash; the same inputs
  and rules always give the same hash.
- **Write-once storage.** Documents and outputs are stored by content hash, and storage refuses to overwrite a key
  with different bytes (local disk, or S3 in AWS).
- **Second-person approval.** Whoever made the case cannot approve it. Corrections, resolutions, policy
  confirmations, deviations and archiving each need a written reason.
- **Point in time.** Data published after the case's appraisal time is excluded.

## The four outputs

| Output | Format | What is in it |
| --- | --- | --- |
| **IPO Working** | Excel | Opens on the desk's own two sheets, "IPO working" and "IPO Summary", then the inputs, calculations, policy tests, exceptions and sources. Every metric is a live formula; the workbook is recalculated in LibreOffice and reconciled with Python before export |
| **IC Note** | Word and PDF | The desk's note layout, section by section; each section is approved one by one. The Recommendation is left empty for a person. The PDF is watermarked DRAFT until the case is approved |
| **Exception Report** | Excel and PDF | Every exception: type, severity, the value and its source, who resolved it and why |
| **Audit Trail** | Excel (and CSV from the screen) | Every event, with a plain-words "what happened" column, the stored before and after values, and the hashes |

## Tech stack

| Layer | Choice | Why |
| --- | --- | --- |
| API | Python 3.11, FastAPI, Pydantic | Typed contracts and strict validation of AI output |
| Data | SQLAlchemy 2, Alembic, PostgreSQL (SQLite for local runs and tests) | Portable types; the same results on both databases |
| PDF | PyMuPDF (text, word boxes, page images), pdfplumber (tables) | Every word keeps its position, so every value keeps its box |
| OCR | Tesseract, English and Hindi | Scanned price band ads, including the Hindi newspaper |
| Numbers | Python `Decimal`, parsed straight from strings | No floating-point error in money. 91 metric definitions; 229 metric values in a Tonbo run |
| Rules | YAML, `yaml.safe_load`, a fixed operator set | Rules a bank can read and version, with no code execution |
| Excel | openpyxl, then LibreOffice headless recalculation | Live formulas, reconciled with Python cell by cell |
| Word and PDF | python-docx, PDF through LibreOffice | The desk's own note layout |
| AI | One adapter; the providers in the table above | Swap the model without touching the pipeline |
| Frontend | React 19, TypeScript, Vite, Tailwind CSS, TanStack Query, react-pdf | A review screen with the source page beside every value |
| Deployment | Docker; AWS (EC2, S3) for the demo | The same image locally and in the cloud |

## Quick start

**Prerequisites:** Python 3.11, Node.js with npm, Docker (for OCR, PDF and Excel recalculation), git.

```bash
git clone https://github.com/imvaibhavsharma/IPO-Appraisal-Copilot
cd IPO-Appraisal-Copilot
cp .env.example .env
```

<details>
<summary>Every variable in <code>.env.example</code></summary>

| Variable | Meaning |
| --- | --- |
| `ENV` | Environment name shown by `/health` |
| `DATABASE_URL` | SQLite file by default; a PostgreSQL URL for Postgres |
| `STORAGE_BACKEND` | `local` (disk) or `s3` |
| `STORAGE_ROOT` | Folder for local storage |
| `S3_BUCKET`, `S3_KMS_KEY_ID` | Bucket and KMS key when storage is S3 |
| `MAX_UPLOAD_MB` | Largest upload accepted |
| `QUEUE_BACKEND` | `inline`: runs execute in the API process |
| `LLM_PROVIDER` | `mock` (default), `local`, `azure_openai`, `groq`, `bedrock`, `openai` or `none` |
| `LLM_MODEL_ID` | Optional model override |
| `GROQ_API_KEY` | Groq key, prototype only (Public documents only) |
| `LLM_TEXT_MODEL`, `LLM_VISION_MODEL` | Groq model IDs for drafting and for reading table images |
| `OPENAI_API_KEY` | Optional OpenAI key (Public documents only; not used) |
| `LOCAL_LLM_BASE_URL` | OpenAI-compatible endpoint of a self-hosted model (Ollama default) |
| `LOCAL_LLM_TEXT_MODEL`, `LOCAL_LLM_VISION_MODEL` | Model names on that server |
| `LOCAL_LLM_API_KEY` | Key for that server, if it needs one |
| `AZURE_OPENAI_ENDPOINT`, `AZURE_OPENAI_API_KEY`, `AZURE_OPENAI_API_VERSION` | Azure OpenAI in the bank's tenant |
| `AZURE_OPENAI_TEXT_DEPLOYMENT`, `AZURE_OPENAI_VISION_DEPLOYMENT` | Deployment names there |
| `BEDROCK_REGION`, `BEDROCK_TEXT_MODEL`, `BEDROCK_VISION_MODEL` | Optional Bedrock adapter (needs `pip install -e ".[bedrock]"`; credentials from the AWS chain) |
| `AWS_REGION` | Region for S3 |
| `SNAPSHOT_STALE_HOURS` | Age after which an exchange page snapshot is flagged as stale |
| `EXPOSURE_MAX_AGE_DAYS` | Age after which the bank's exposure summary is flagged |
| `RATING_MAX_AGE_DAYS` | Age after which a credit rating is flagged |

</details>

**1. Backend, no Docker** (SQLite, mock AI; no OCR or PDF conversion):

```bash
cd backend
python -m venv .venv
.venv\Scripts\activate            # macOS/Linux: source .venv/bin/activate
pip install -e ".[dev]"
uvicorn app.main:app --reload     # http://localhost:8000/health and http://localhost:8000/docs
```

With `make`: `make install`, then `make run`.

**2. With Docker** (PostgreSQL, Tesseract, LibreOffice):

```bash
docker compose up -d --build      # PostgreSQL + API on http://localhost:8000
make demo                         # loads the Tonbo demo case once (prints a fingerprint of the results)
```

Without `make`: `docker compose run --rm -v ./data:/data:ro api sh -c "alembic upgrade head && python scripts/seed_demo.py --data /data"`.
The Tonbo PDFs are not in git: put them in `data/raw/tonbo/` first (sources in [`data/sources.yaml`](data/sources.yaml)).
The load is reproducible: with the mock AI it prints the fingerprint `1928a73c7e116b93`.
`docker compose down -v` drops the database to start again.

**3. The review screens:**

```bash
cd frontend
npm ci
npm run dev                       # http://localhost:5173, calls the API on :8000 through the dev proxy
```

`VITE_USE_MOCKS=true npm run dev` serves mock data with no backend. Pick a role on the sign-in page.

**Running without any AI:** set `LLM_PROVIDER=none`. Everything except the two AI-written sections runs; those
say Not available and the run goes on. `LLM_PROVIDER=mock` (the default) replays recorded answers instead.

**Running with a local model (Ollama):** install Ollama, set `OLLAMA_CONTEXT_LENGTH=8192`, run `ollama pull phi4-mini`,
then in `.env`:

```bash
LLM_PROVIDER=local
LOCAL_LLM_BASE_URL=http://localhost:11434/v1
LOCAL_LLM_TEXT_MODEL=phi4-mini
```

On a laptop CPU a 3.8B model is slow (minutes per section) and its drafts may be blocked by the narrative guard; a
GPU server is the production path.

<details>
<summary>Troubleshooting (problems we actually hit)</summary>

| Symptom | Cause and fix |
| --- | --- |
| `npm run build` fails with `Can't resolve '@fontsource/ibm-plex-mono/400.css'` | New frontend dependencies after a pull. Run `npm ci` in `frontend/` |
| Scanned pages come out with no text | Tesseract is not installed on the machine. Run in Docker, which installs it with English and Hindi |
| No PDF of the IC Note, and the workbook is not reconciled | LibreOffice is not installed. Run in Docker |
| `UnicodeEncodeError` when a script prints on Windows | The console uses cp1252. Set `PYTHONIOENCODING=utf-8` |
| A reload stops with `StorageError: … already holds different bytes; storage is write-once` | Cached page files from an older build. Delete the `pages/` folder in storage, empty the database and load again |
| The PDF viewer says "Source file not available … Failed to fetch dynamically imported module …pdf.worker…" behind nginx | nginx served `.mjs` files with the wrong type. The fix is in [`infra/aws/nginx.conf`](infra/aws/nginx.conf); then clear the browser cache |
| A port is already in use | Another copy of the API (8000) or the dev server (5173) is running; stop it first |

</details>

## Tests and evaluation

```bash
cd backend
pytest -q                         # 1,719 passed, 2 skipped (about 6 minutes)
ruff check .                      # lint
```

The headline numbers come from the gold-set script, run against a loaded case:

```bash
python scripts/eval_gold.py --case-id 403f65ed-db4b-5a28-810b-fd1c5b974c0f   # public demo case, after make demo
```

It prints the scores as Markdown tables. Run A adds `--expected` with the bank's answer key, which stays with the
team because the package is Confidential. The results and the method are written up in
[`docs/evaluation-report.md`](docs/evaluation-report.md). `make recalc-check` runs the LibreOffice reconciliation
of the IPO Working on its own.

## Repo structure

```text
backend/            FastAPI service and the pipeline
  app/api/          HTTP endpoints, roles, clearance and masking
  app/catalogue/    Fields, metrics, policy rules, source order, note sections (YAML)
  app/core/         Database, write-once storage, hashing, audit chain, Decimal context
  app/llm/          The one AI adapter, the router, providers and versioned prompts
  app/models/       Database tables: the five required records and supporting ones
  app/pipeline/     Stages s1_ingest to s8_generate and the orchestrator
  app/schemas/      Pydantic schemas, including the strict AI output schemas
  migrations/       Alembic migrations
  scripts/          Demo loader, record export, LibreOffice reconciliation
  tests/            pytest suite and recorded AI answers
frontend/           React review screens (src/pages, src/components, src/api, src/mocks)
data/               gold/ (hand-labelled key), simulated/ (labelled bank files), sources.yaml; raw/ and private/ are not in git
docs/               Design, evaluation report, demo script, disclosure, roadmap, decisions, screenshots
infra/              AWS plan and the deployment files used for the demo (infra/aws)
scripts/            eval_gold.py: the accuracy evaluation
```

## API overview

All routes are under `/api/v1`; interactive docs at `http://localhost:8000/docs`. Full contract:
[`docs/api-contract.md`](docs/api-contract.md).

| Method and path | What it does |
| --- | --- |
| `GET /cases`, `POST /cases` | List cases; create one (Analyst) |
| `GET /cases/{id}` | Case detail: state, conclusion, stages, price band |
| `POST /cases/{id}/documents` | Upload a document with its type, owner and confidentiality |
| `POST /cases/{id}/run` | Run the pipeline from a chosen stage |
| `GET /cases/{id}/fields`, `GET …/fields/{rid}/candidates` | Values with citations; every reading behind one |
| `POST /cases/{id}/fields/{rid}/corrections` | Correct a value, with a reason (new version) |
| `GET /cases/{id}/metrics` | Calculated metrics at both band ends |
| `GET /cases/{id}/policy-checks` | R1–R7, the checklist and the limits |
| `POST /cases/{id}/policy-version/confirm` | Confirm the policy version (Reviewer, not the maker) |
| `POST /cases/{id}/policy-checks/{rule}/deviation` | Record an approved deviation (IC Member) |
| `GET /cases/{id}/exceptions`, `POST …/exceptions/{eid}/resolve` | Exceptions; resolve one with a reason |
| `GET /cases/{id}/ic-note`, `POST …/sections/{sid}/approve` | The note; approve a section |
| `POST /cases/{id}/approve` | Approve the case (second person) |
| `POST /cases/{id}/archive` | Archive with a reason |
| `GET /cases/{id}/outputs`, `POST /cases/{id}/outputs` | List or generate the four outputs |
| `GET /cases/{id}/audit-events`, `…/verify`, `…/export` | The audit trail, its chain check, CSV export |
| `GET /cases/{id}/version-diff` | What changed from the DRHP to the RHP |
| `GET /documents/{id}/pages/{n}/image` | A rendered page, for click to source |

## Design decisions and assumptions

- **EPS on post-issue shares.** P/E is price divided by EPS, where EPS is the latest full-year PAT over post-issue
  shares, the bank's method. The price band ad prints P/E on diluted EPS, so the two differ in the second decimal;
  the system raises that as a conflict instead of picking.
- **Free float.** (Offered shares) ÷ post-issue shares, excluding promoter holding and lock-in shares, as the
  bank's policy extract defines it: 21.25% for Tonbo (12,174,046 ÷ 57,282,100, from the RHP).
- **Rounding.** Full precision is kept in every calculation; rounding is display only. Share counts and allotments
  round down to whole shares and whole lots; amounts in crore, percentages and multiples round half up to 2 decimals,
  except where the bank's working truncates (`TRUNC` / `ROUNDDOWN`), which the workbook copies.
- **The bank's sample is the format, the policy is the rule.** The sample IPO Working and IC Note set the layout:
  sheets, rows, headings, tables. The values come from our cited records and the checks from the policy's wording.
- **Why we did not "fix" the engine to match the sample.** Where the sample has a broken link (`#REF!`), a value
  with no source, or a slip against the RHP, matching it would mean writing an unsourced number into a bank
  document. We keep the cited value and the difference is listed, so a reviewer can see each one.
- **Desk conventions to confirm** (design §14): the sample's label says 90% of the blocked funds go into a fixed
  deposit while its formula uses 95%, and the annualised return divides by 2 days. We copied the formulas as they
  are and flagged both for the desk.

## Known limits and roadmap

**Known limits, stated plainly:**

- **Not every RHP reads in full.** On unseen RHPs about 8% of the printed values are not read or need a reviewer, and 0.6%
  are read wrongly (evaluation report §5.1); a company with an unusual layout can be far worse. Only three SME RHPs were
  tried, and banks and lenders are not tested. The price band, lot size and printed P/E come from the price band ad, which
  has to be uploaded too.
- **Sign-in is a demo role picker,** not the bank's identity provider (Entra ID or Cognito). Roles, clearance and
  masking are enforced on every screen; only the identity source changes.
- **No job queue yet.** Runs execute inside the API process (`QUEUE_BACKEND=inline`); production needs a queue and
  a worker.
- **Two desk conventions to confirm:** the fixed-deposit share (95% in the formula, 90% in the label) and
  annualising over 2 days.
- **Productivity:** a full run takes 296 s; the timed manual baseline is reported separately and no percentage is
  claimed here.

**Roadmap** ([`docs/roadmap.md`](docs/roadmap.md)):

- **Phase 2, pilot inside the bank:** the bank's model server or Azure OpenAI tenant, a queue and worker, the bank's
  sign-in, run alongside the manual process with the DCM desk.
- **Phase 3, breadth:** SME issues and lenders, scanned price band ads of more companies, the bank's data feeds instead
  of files.
- **Phase 4, extend:** a pipeline radar from new filings, post-listing stop-loss and lock-in alerts.

## Team

| Member | Built |
| --- | --- |
| **Vaibhav Sharma** | Extraction, calculation and policy engine, outputs, tests |
| **Kushagra Mall** | API and exports, AWS deployment, Bedrock adapter |
| **Rashmi Agarwal** | Review workspace and frontend |

## Data notice

- **The bank's data package is confidential and is not in this repository.** It stays in `data/private/`, which is
  never committed. No figure from it appears here.
- **Public filings used:** the Tonbo Imaging RHP and DRHP, its English and Hindi price band advertisements and the
  anchor allocation letter, from SEBI and the stock exchanges (listed in [`data/sources.yaml`](data/sources.yaml));
  the APPL Containers RHP and price band ad, from the company's website; and other issuers' public RHPs from SEBI's
  website, for the tests on other companies (23 are listed in [`data/bench/manifest.yaml`](data/bench/manifest.yaml)).
- **Simulated data:** the bank figures in the demo (`data/simulated/`) are invented and labelled **Simulated data**
  in every output.
- **Models and services:** disclosed in [`docs/disclosure.md`](docs/disclosure.md).
- The system drafts for human review. It never recommends or decides on an investment.
