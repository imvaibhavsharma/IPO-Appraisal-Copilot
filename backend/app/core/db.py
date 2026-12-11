"""
SQLAlchemy engine and session factory. SQLite for local dev and tests, PostgreSQL in Docker and AWS.

Inputs:   settings.database_url
Outputs:  `make_engine(url)`, `engine`, `SessionLocal`, `get_session()` (FastAPI dependency)
Tests:    tests/test_models.py (foreign keys enforced on SQLite; Decimals in JSON stored as strings)
Design:   docs/design.md §5, §14.1 (local database)
Status:   done (see docs/file-ownership.md)
"""

import json
from collections.abc import Iterator
from pathlib import Path

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import settings


def _json_dumps(obj: object) -> str:
    # Decimal, UUID, date and datetime become strings (never floats), matching core.hashing.manifest_hash.
    return json.dumps(obj, default=str, ensure_ascii=False)


def make_engine(url: str) -> Engine:
    u = make_url(url)
    kwargs: dict = {"json_serializer": _json_dumps, "future": True}
    if u.get_backend_name() == "sqlite":
        kwargs["connect_args"] = {"check_same_thread": False}
        if u.database in (None, "", ":memory:"):
            kwargs["poolclass"] = StaticPool          # one shared in-memory database
        else:
            Path(u.database).parent.mkdir(parents=True, exist_ok=True)
    else:
        kwargs["pool_pre_ping"] = True

    engine = create_engine(url, **kwargs)

    if u.get_backend_name() == "sqlite":
        @event.listens_for(engine, "connect")
        def _sqlite_pragmas(dbapi_conn, _record) -> None:
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON")       # SQLite ignores foreign keys unless asked
            cur.close()

    return engine


engine = make_engine(settings.database_url)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


def get_session() -> Iterator[Session]:
    """Yield a SQLAlchemy session (FastAPI dependency); always closed."""
    with SessionLocal() as session:
        yield session
