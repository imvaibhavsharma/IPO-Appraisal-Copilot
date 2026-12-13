"""
Shared fixtures and helpers for the API tests (tests/test_api_*.py). Import the fixtures into a test module:

    from tests.api_support import as_user, make_client, users  # noqa: F401  (fixtures)

- `users`: one demo user per role, plus a second reviewer and an inactive user (in-memory SQLite, `engine` from
  conftest.py).
- `make_client(engine, storage, *routers)`: a TestClient on an app with the contract's error envelope; the routers
  are mounted under /api/v1 like the real app, and get_db / get_storage point at the test database and folder.
- `as_user(user)`: the X-Demo-User header.
"""

from collections.abc import Iterator
from types import SimpleNamespace

import pytest
from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api import deps
from app.api.errors import install_error_handlers
from app.models.enums import Confidentiality, Role

API_PREFIX = "/api/v1"


def make_app(engine, storage=None, *routers: APIRouter) -> FastAPI:
    app = FastAPI()
    install_error_handlers(app)
    for r in routers:
        app.include_router(r, prefix=API_PREFIX)

    def _db() -> Iterator[Session]:
        with Session(engine, expire_on_commit=False) as s:
            yield s

    app.dependency_overrides[deps.get_db] = _db
    if storage is not None:
        app.dependency_overrides[deps.get_storage] = lambda: storage
    return app


def make_client(engine, storage=None, *routers: APIRouter) -> TestClient:
    # raise_server_exceptions=False: a handler bug shows up as a 500 response the test can assert on.
    return TestClient(make_app(engine, storage, *routers), raise_server_exceptions=False)


def as_user(user) -> dict[str, str]:
    return {"X-Demo-User": str(user.id)}


@pytest.fixture
def users(engine) -> SimpleNamespace:
    """analyst (Internal clearance), public_analyst, reviewer and reviewer2 (Confidential), ic (IC member),
    admin, viewer (Demo viewer), inactive (a Reviewer who left)."""
    from app.models.user import User

    spec = {
        "analyst": ("Demo Analyst", Role.ANALYST, Confidentiality.INTERNAL, True),
        "public_analyst": ("Public Analyst", Role.ANALYST, Confidentiality.PUBLIC, True),
        "reviewer": ("Demo Reviewer", Role.REVIEWER, Confidentiality.CONFIDENTIAL, True),
        "reviewer2": ("Second Reviewer", Role.REVIEWER, Confidentiality.CONFIDENTIAL, True),
        "ic": ("IC Member", Role.IC_MEMBER, Confidentiality.CONFIDENTIAL, True),
        "admin": ("Admin", Role.ADMIN, Confidentiality.PUBLIC, True),
        "viewer": ("Demo Viewer", Role.DEMO_VIEWER, Confidentiality.PUBLIC, True),
        "inactive": ("Former Reviewer", Role.REVIEWER, Confidentiality.CONFIDENTIAL, False),
    }
    out = {}
    with Session(engine, expire_on_commit=False) as s:
        for key, (name, role, clearance, active) in spec.items():
            u = User(name=name, role=role, clearance=clearance, active=active)
            s.add(u)
            out[key] = u
        s.commit()
    return SimpleNamespace(**out)
