.PHONY: install test lint run up migrate recalc-check
install:
	cd backend && pip install -e ".[dev]"
test:
	cd backend && pytest -q
lint:
	cd backend && ruff check .
migrate:
	cd backend && alembic upgrade head
run:
	cd backend && uvicorn app.main:app --reload
up:
	docker compose up --build
# LibreOffice recalculation of the Tonbo IPO Working, reconciled cell by cell with Python, inside the API image
# (which installs LibreOffice). data/ is mounted read-only; the PDFs come from the team's Drive (data/sources.yaml).
recalc-check:
	docker compose run --rm --no-deps -v "$(CURDIR)/data:/data:ro" api python scripts/recalc_check.py --data /data
