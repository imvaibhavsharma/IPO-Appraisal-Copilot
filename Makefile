.PHONY: install test lint run up migrate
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
