# Disclosure: external models, services, data and libraries

IPO Appraisal Copilot, Team Cipher, AUreka Hackathon (UC2). Prototype as submitted on 20 Dec 2026.

This page lists everything outside our own code that the prototype uses, what it is used for, and what data reaches
it. Versions are the ones installed in the Docker image the demo runs in (`backend/Dockerfile`, Python 3.11.18) and
the ones resolved in `frontend/package-lock.json`.

## 1. AI models

The LLM extracts and drafts; it never computes, applies a threshold or decides (design §1). Every call goes through
one adapter (`backend/app/llm/adapter.py`). The router (`llm/router.py`) decides which documents each provider may
see ([decision 0004](decisions/0004-llm-routing-inside-the-bank.md)): the bank does not send its data to external AI
APIs, so Internal and Confidential documents go only to a model inside the bank (a self-hosted open-weight model, or
Azure OpenAI in the bank's own tenant), or to no model at all (`LLM_PROVIDER=none`). A hosted API such as Groq is
used in the prototype only, and only for Public documents.

| Model | Provider | Used for | Data sent | Status in the submission |
| --- | --- | --- | --- | --- |
| `openai/gpt-oss-120b` | Groq (hosted API) | Narrative drafts for Competitive strengths and Key risks (`narrative_section.v2`), with placeholders for every number | Passages of the **public** RHP only. No bank data, no Confidential document | Used to record the demo's answers on 15 Dec 2026; the demo replays them offline. Called live on the hosted AWS demo for a new case's Public documents |
| `qwen/qwen3.8-27b` | Groq (hosted API) | Reading table images the text layer cannot read (`vision_read_table.v1`), for example scanned anchor schedules | Page images of **public** documents only | Used to record the demo's answers; replayed offline. Called live on the hosted AWS demo for a new case's Public documents |
| `phi4-mini` (Microsoft, 3.8B parameters, MIT licence), open weights | `local`: Ollama on our own laptop, no network call | The same narrative drafts for a case whose RHP is filed as Confidential (the private evaluation run) | Passages of the RHP copy in the bank's package. Never the bank's own files (policy, exposure summary) | Used in the private evaluation run on 16 Dec 2026: no sentence printed (one blocked by the narrative guard, the other answers cut off at the length cap; Evaluation Report §5). Answers cached in that run's own storage, never committed |
| Any model deployed in the bank's tenant | Azure OpenAI (`azure_openai`) | The same tasks, in production | Every level, inside the bank's tenant | Configuration only: tested against a mocked connection, never called |
| Claude family on Amazon Bedrock | `bedrock` | Optional adapter for a deployment on AWS | Public documents only: in Mumbai AWS may process requests outside India | Configuration only: tested against a fake client, never called; not the default (decision 0004) |
| Mock provider | none (local) | Default in development, tests and the demo: replays recorded answers from `backend/tests/fixtures/llm/` | nothing leaves the machine | Default |

The recorded answers are 21 fixture files (6 from `gpt-oss-120b`, 15 from `qwen3.8-27b`). Each records the provider,
model, prompt ID and version. Temperature is 0. The prompts are in `backend/app/llm/prompts/` and are versioned
(`*.v1.md`, `*.v2.md`). An OpenAI provider exists as an option for Public documents only; it was not used.

What the models never do: write a number into the note (a sentence with a number that is not a placeholder is
blocked by the narrative guard and raises an exception), see a bank figure, choose between sources, or produce the
recommendation.

## 2. External services

| Service | Used for | Status |
| --- | --- | --- |
| Groq API (`api.groq.com`) | The two Groq models above, Public documents only | Prototype only. Used to record fixtures; not called by the demo |
| Ollama (local, `localhost:11434`) | Runs `phi4-mini` on our machine | No data leaves the machine |
| Azure OpenAI | Production option in the bank's own tenant | Configuration only, not called |
| AWS: Textract, S3, SQS, RDS (PostgreSQL), KMS; Bedrock optional | The hackathon finale deployment (see `infra/aws-plan.md`). AWS credits are a finale perk, not the bank's platform | Designed; the prototype runs locally and in Docker |

No other API is called. There is no live scraping: public web pages enter only as approved, time-stamped snapshots
uploaded by the analyst (problem statement §3).

## 3. Data

| Data | Source | How it is used |
| --- | --- | --- |
| Tonbo Imaging India Ltd RHP and DRHP | SEBI filings (public) | Extraction, with a citation to every page |
| Price band advertisements (English and Hindi) | Newspaper e-papers (public) | Extraction; the Hindi one is a scan read by OCR |
| Anchor allocation letters | The issuer's filings to the exchanges (public) | Anchor analysis |
| NSE, Chittorgarh and InvestorGain pages | Public web pages | Kept as snapshots for reference; not used for values in the demo case |
| Rating rationale | Crisil Ratings | Used only in the private evaluation run, "subject to licensing" as the package says |
| The bank's data package (policy extract, exposure summary, its copies of the public files) | AU Small Finance Bank, Confidential | Only in the private evaluation run, on our machines, never sent to a hosted model, never committed |
| Bank figures in the demo | `data/simulated/` (invented, labelled "Simulated data" on every output) | The demo's exposure, pending commitments, policy overlay and policy extract |

Previous IC notes and workings in the package are a format reference only and are never passed to an extractor.

## 4. Software

### Runtime tools in the Docker image

| Tool | Version | Used for | Licence |
| --- | --- | --- | --- |
| Python | 3.11.18 | Backend | PSF |
| LibreOffice (Calc, Writer), headless | 26.8.3.1 | Recalculating the Excel and converting the IC Note to PDF | MPL 2.0 |
| Tesseract OCR with English and Hindi data | 5.5.0 | Reading scanned pages | Apache 2.0 |
| PostgreSQL | 16 (image `postgres:16`) | Database | PostgreSQL |

### Backend libraries (direct dependencies, `backend/pyproject.toml`)

| Library | Version | Used for | Licence |
| --- | --- | --- | --- |
| FastAPI | 0.168.0 | API | MIT |
| Starlette | 1.10.0 | ASGI framework under FastAPI | BSD-3 |
| Uvicorn | 0.56.0 | ASGI server | BSD-3 |
| python-multipart | 0.0.34 | File uploads | Apache 2.0 |
| Pydantic | 2.14.4 | Request and LLM output schemas | MIT |
| pydantic-settings | 2.16.4 | Configuration | MIT |
| SQLAlchemy | 2.1.10 | Database models | MIT |
| psycopg (binary) | 3.3.10 | PostgreSQL driver | LGPL-3.0 |
| Alembic | 1.20.1 | Database migrations | MIT |
| PyYAML | 6.0.4 | Catalogue and policy rules (`safe_load` only) | MIT |
| PyMuPDF | 2.2 | PDF text, words with positions, page images | AGPL-3.0 (commercial licence available from Artifex) |
| pdfplumber (with pdfminer.six 20260107) | 0.11.11 | Table extraction | MIT |
| openpyxl | 3.1.5 | Writing the IPO Working and the Exception Report and Audit Trail workbooks | MIT |
| docxtpl (with python-docx 1.2.0, Jinja2 3.1.6) | 0.20.2 | Writing the IC Note | LGPL-2.1 (docxtpl), MIT, BSD-3 |
| boto3 | 1.44.23 | AWS clients (S3, SQS, Bedrock) for the production deployment | Apache 2.0 |
| httpx | 0.29.0 | Calls to OpenAI-compatible model servers (Groq, Ollama, Azure OpenAI) | BSD-3 |
| pytest, Ruff | 9.2.0, 0.17.7 | Tests and lint (development only) | MIT |

PyMuPDF is AGPL-3.0. That is fine for a hackathon prototype; a production deployment at the bank needs Artifex's
commercial licence or a switch of the text layer to pdfplumber, which the parser already uses for tables (roadmap).

### Frontend libraries (`frontend/package.json`)

| Library | Version | Used for | Licence |
| --- | --- | --- | --- |
| React, React DOM | 19.3.1 | User interface | MIT |
| React Router | 7.18.7 | Screens | MIT |
| TanStack Query | 5.108.7 | API calls and caching | MIT |
| react-pdf | 11.1.0 | Showing the cited page of a source PDF | MIT |
| Tailwind CSS (with @tailwindcss/vite) | 4.3.5 | Styling | MIT |
| Radix UI, class-variance-authority, clsx, tailwind-merge, tw-animate-css, cn | 1.8.4, 0.7.1, 2.1.1, 3.7.3, 1.4.0, 0.5.2 | Components (shadcn/ui pattern) | MIT |
| lucide-react | 1.90.0 | Icons | ISC |
| Inter, Space Grotesk (Fontsource) | 5.3.1 | Fonts | SIL OFL 1.1 |
| Vite, TypeScript, @vitejs/plugin-react | 8.4.2, 7.0.2, 6.3.1 | Build (development only) | MIT, Apache 2.0, MIT |

## 5. AI assistance in building the prototype

The team used AI coding assistants while writing the code and documents. Changes are covered by the automated tests
(the backend suite has over 800) and are committed by team members, who are responsible for them.
