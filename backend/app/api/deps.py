"""
Request dependencies: DB session, current user, role checks enforced on every request.

Prototype auth (docs/api-contract.md §1): the header `X-Demo-User: <user_id>` names a row in `users`. Roles and
clearance are checked here, in the API, on every request; the UI only hides what the API already refuses.

Dependencies:  `get_db`, `get_storage`, `get_session_factory` (background jobs open their own sessions),
               `current_user`, `require_role(*roles)`
Guards:        `actor_of`, `ensure_not_maker`, `ensure_cleared`, `log_confidential_access`, `require_reason`,
               `check_base_version`, `get_case`, `ensure_case_writable`, `ensure_not_running`

Inputs:   request headers (X-Demo-User; a JWT in AWS), DB session
Outputs:  the dependencies and guards above
Tests:    tests/test_api_foundations.py (maker cannot approve own case; Confidential access is logged)
Design:   docs/design.md §10.1, §4.10 (optimistic locking)
Status:   in progress (see docs/file-ownership.md)
"""

import uuid
from collections.abc import Callable, Iterator
from typing import Annotated, Any

from fastapi import Depends, Header
from sqlalchemy.orm import Session, sessionmaker

from app.api.errors import (case_locked, forbidden, not_found, pipeline_busy, reason_required,
                            version_conflict)
from app.core import storage as storage_mod
from app.core.audit_chain import append_event
from app.core import db as db_mod
from app.core.db import get_session
from app.models.case import Case
from app.models.enums import Confidentiality, Role
from app.models.user import User
from app.pipeline.states import CaseState

# Clearance order (design §10.1): a user sees documents up to their clearance.
_CLEARANCE = {Confidentiality.PUBLIC: 0, Confidentiality.INTERNAL: 1, Confidentiality.CONFIDENTIAL: 2}
READ_ONLY_STATES = {CaseState.APPROVED, CaseState.ARCHIVED}
RUNNING_STATES = {CaseState.INGESTING, CaseState.EXTRACTING, CaseState.ANALYSING}


# --- dependencies ----------------------------------------------------------------------------------------------
def get_db() -> Iterator[Session]:
    """One session per request. Tests override this dependency with their own engine."""
    yield from get_session()


def get_storage() -> storage_mod.Storage:
    """Local folder in dev, S3 in AWS (settings.storage_backend). Tests override it with a tmp folder."""
    return storage_mod.get_storage()


def get_session_factory() -> sessionmaker:
    """For background jobs, which outlive the request's session. Tests override it with their own engine."""
    return db_mod.SessionLocal


DB = Annotated[Session, Depends(get_db)]
SessionFactory = Annotated[sessionmaker, Depends(get_session_factory)]


def current_user(db: DB, x_demo_user: Annotated[str | None, Header()] = None) -> User:
    """The user named by X-Demo-User. Missing, malformed, unknown or inactive: 403 (never a default user)."""
    if not x_demo_user:
        raise forbidden("X-Demo-User header is required")
    try:
        user_id = uuid.UUID(x_demo_user.strip())
    except ValueError:
        raise forbidden("X-Demo-User is not a user ID") from None
    user = db.get(User, user_id)
    if user is None or not user.active:
        raise forbidden("Unknown or inactive user")
    return user


CurrentUser = Annotated[User, Depends(current_user)]


def require_role(*roles: Role | str) -> Callable[..., User]:
    """Return a FastAPI dependency that rejects users without one of `roles` (403) and yields the user."""
    allowed = {Role(r) for r in roles}

    def _check(user: CurrentUser) -> User:
        if user.role not in allowed:
            raise forbidden(f"Role {user.role.value} cannot do this",
                            allowed=sorted(r.value for r in allowed), role=user.role.value)
        return user

    return _check


# --- guards ----------------------------------------------------------------------------------------------------
def actor_of(user: User) -> str:
    """The actor string stored on records and audit events (models/base.py: "user:<uuid>")."""
    return f"user:{user.id}"


def ensure_not_maker(user: User, maker: str | None, what: str = "this") -> None:
    """Maker-checker (design §10.1): whoever made it cannot approve it. `maker` is an actor string."""
    if maker and maker == actor_of(user):
        raise forbidden(f"The maker cannot approve {what}", maker=maker)


def is_cleared(user: User, confidentiality: Confidentiality) -> bool:
    return _CLEARANCE[user.clearance] >= _CLEARANCE[confidentiality]


def ensure_cleared(user: User, confidentiality: Confidentiality) -> None:
    if not is_cleared(user, confidentiality):
        raise forbidden(f"Clearance {user.clearance.value} does not cover {confidentiality.value} data",
                        clearance=user.clearance.value, required=confidentiality.value)


def log_confidential_access(db: Session, user: User, *, record_type: str, record_id: Any,
                            case_id: Any = None, what: str = "read") -> None:
    """Every access to Confidential data is an audit event (design §10.1). Commits it on its own, so the log
    entry survives whatever the request does next."""
    append_event(db, actor=actor_of(user), action=f"confidential.{what}", record_type=record_type,
                 record_id=record_id, case_id=case_id)
    db.commit()


def require_reason(text: str | None, field: str = "reason") -> str:
    """Corrections, overrides, risk acceptance and deviations need a non-empty reason (422 reason_required)."""
    if text is None or not text.strip():
        raise reason_required(field)
    return text.strip()


def check_base_version(latest_version: int, base_version: int | None) -> None:
    """Optimistic lock: a write must name the latest version it saw (409 version_conflict otherwise)."""
    if base_version is None or base_version != latest_version:
        raise version_conflict(latest_version)


def get_case(db: Session, case_id: Any) -> Case:
    try:
        cid = case_id if isinstance(case_id, uuid.UUID) else uuid.UUID(str(case_id))
    except ValueError:
        raise not_found("Case", case_id) from None
    case = db.get(Case, cid)
    if case is None:
        raise not_found("Case", case_id)
    return case


def ensure_case_writable(case: Case) -> None:
    """Approved and Archived cases are read-only; a change opens a new case version (409 case_locked)."""
    if case.state in READ_ONLY_STATES:
        raise case_locked(case.state.value)


def ensure_not_running(case: Case) -> None:
    """A stage is running: writes that would race it get 503 pipeline_busy."""
    if case.state in RUNNING_STATES:
        raise pipeline_busy(case.state.value)
