# Migrations

Alembic migrations for `app/models/`. Run from `backend/` (or `make migrate` from the repo root).

```bash
alembic upgrade head                                   # create or update the schema
alembic revision --autogenerate -m "describe change"   # after changing a model
alembic downgrade -1                                   # undo the last migration
```

The URL comes from `DATABASE_URL` (SQLite by default, PostgreSQL in Docker). After autogenerating, read the new
file before committing; `tests/test_migrations.py` fails if the models and migrations differ.
Generated files in `versions/` are excluded from ruff.
