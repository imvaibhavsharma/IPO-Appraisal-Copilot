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

## Repo guide

- [`CLAUDE.md`](CLAUDE.md): project context and working rules
- [`docs/build-plan.md`](docs/build-plan.md): day-by-day plan to 20 Dec
- [`docs/file-ownership.md`](docs/file-ownership.md): every file, its owner and status
- [`docs/decisions/`](docs/decisions/): design decisions

## Team

Vaibhav Sharma (lead) · Kushagra Mall · Rashmi Agarwal

## Data notice

Only public documents are committed. Bank-provided files are never committed. Outputs built from
`data/simulated/` are labelled **Simulated data**.
