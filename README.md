# IPO Appraisal Copilot

**Team Cipher · AUreka Hackathon by AU Small Finance Bank · UC2: AI-Powered IPO Note and Investment Working Automation**

Turns IPO documents (RHP, anchor file, price band ads, investment policy, exposure summary) into a cited,
policy-checked first draft of the **IPO Working (Excel)**, **IC Note (Word/PDF)**, **Exception Report** and
**Audit Trail**. Every number links back to its page in the source. A human reviews and approves every output.
The system never makes an investment decision.

> LLM extracts · code computes · rules decide · human approves

## Pipeline

1 Ingest → 2 Parse/OCR → 3 Classify pages → 4 Extract (table parser + vision model) → 5 Validate →
6 Calculate (Decimal, both price bands) → 7 Policy (YAML rules R1–R7) → 8 Generate → human review.
A correction re-runs only the downstream stages. Full design: [`docs/design.md`](docs/design.md).

## Quick start

```bash
cp .env.example .env
make install
make test        # health, hashing and audit-chain tests pass on a fresh clone
make run         # http://localhost:8000/health
```

No `make` (Windows)? Run the same steps directly:

```bash
cd backend
python -m venv .venv
.venv\Scripts\activate            # macOS/Linux: source .venv/bin/activate
pip install -e ".[dev]"
pytest -q && ruff check .
uvicorn app.main:app --reload
```

## Demo and OCR run in Docker

The demo, OCR of scanned documents and the Excel recalculation need tools the API image installs:
**Tesseract** (English and Hindi) for scanned pages, and **LibreOffice** (headless) for the IPO Working's
formula recalculation and the IC Note's PDF. On a bare machine without them, scanned pages stay without text (the
parse records why) and outputs are not reconciled or converted to PDF. Run the demo in Docker:

```bash
cp .env.example .env
docker compose up -d --build     # PostgreSQL + API on http://localhost:8000
make demo                        # loads the frozen Tonbo demo case (about 8 minutes, once)
```

No `make` (Windows): `docker compose run --rm -v ./data:/data:ro api sh -c "alembic upgrade head && python scripts/seed_demo.py --data /data"`.
The Tonbo PDFs are not in git: put them in `data/raw/tonbo/` first (see `data/sources.yaml`). The load is
idempotent and reproducible (mock LLM replaying recorded answers; it prints a fingerprint of the results);
`docker compose down -v` drops the database to start again. The walkthrough is in
[`docs/demo-script.md`](docs/demo-script.md). `make recalc-check` runs the LibreOffice reconciliation alone.

The review screens:

```bash
cd frontend && npm install && npm run dev    # http://localhost:5173, calls the API through the dev proxy
```

With no `frontend/.env` the screens call the live API; `VITE_USE_MOCKS=true` serves mock data with no backend.
Docker Compose reads the simulated bank limits from `data/simulated/policy_overlay.yaml` (`POLICY_OVERLAY`).

## Repo guide

- [`CLAUDE.md`](CLAUDE.md): project context and working rules
- [`docs/build-plan.md`](docs/build-plan.md): day-by-day plan to 20 Dec
- [`docs/file-ownership.md`](docs/file-ownership.md): every file, its owner and status
- [`docs/technical-note.md`](docs/technical-note.md): what the system does and how it is built
- [`docs/evaluation-report.md`](docs/evaluation-report.md): scores against the rubric, latency, failure cases
- [`docs/disclosure.md`](docs/disclosure.md): models, services, libraries and AI assistance used
- [`docs/roadmap.md`](docs/roadmap.md) and [`infra/aws-plan.md`](infra/aws-plan.md): path to production, AWS plan and cost per IPO
- [`docs/decisions/`](docs/decisions/): design decisions

## Team

Vaibhav Sharma (lead) · Kushagra Mall · Rashmi Agarwal

## Data notice

Only public documents are committed. Bank-provided files are never committed. Outputs built from
`data/simulated/` are labelled **Simulated data**.
