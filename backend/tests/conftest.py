import os
import sys

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

# Tests never touch the network, whatever a developer's .env says (environment variables beat .env files).
os.environ["LLM_PROVIDER"] = "mock"


@pytest.fixture
def engine():
    """Fresh in-memory SQLite database with every table created."""
    import app.models  # noqa: F401  (registers every model on Base.metadata)
    from app.core.db import make_engine
    from app.models.base import Base

    eng = make_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(eng)
    yield eng
    eng.dispose()


@pytest.fixture
def session(engine):
    from sqlalchemy.orm import Session

    with Session(engine) as s:
        yield s
