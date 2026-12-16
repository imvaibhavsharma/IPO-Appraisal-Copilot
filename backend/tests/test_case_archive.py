"""
Archiving a case (decided by the team lead, 17 Dec 2026): no case is ever deleted, because the audit trail is append-only
and hash-chained. A Reviewer withdraws a case instead: it becomes Archived (read-only, still listed and readable), with
the reason and the state it left in the audit trail.
"""

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api import cases
from app.core.storage import LocalStorage
from app.models.audit_event import AuditEvent
from app.models.case import Case
from app.pipeline.states import CaseState
from tests.api_support import API_PREFIX as V
from tests.api_support import as_user, make_client, users  # noqa: F401  (users: fixture)


@pytest.fixture
def client(engine, tmp_path, users):  # noqa: F811
    return make_client(engine, LocalStorage(tmp_path / "storage"), cases.router)


@pytest.fixture
def case_id(client, users):  # noqa: F811
    body = {"issuer_name": "Test Company Ltd", "ipo_type": "SME", "appraisal_as_of": "2026-12-16T10:30:00+05:30"}
    resp = client.post(f"{V}/cases", headers=as_user(users.analyst), json=body)
    assert resp.status_code == 201, resp.text
    return resp.json()["case_id"]


def _archive(client, case_id, user, reason="test case created by mistake"):
    return client.post(f"{V}/cases/{case_id}/archive", headers=as_user(user), json={"reason": reason})


def _set_state(engine, case_id, state):
    import uuid

    with Session(engine) as s:
        s.get(Case, uuid.UUID(case_id)).state = state
        s.commit()


def test_reviewer_archives_a_case_with_a_reason_and_it_stays_listed(client, engine, users, case_id):  # noqa: F811
    resp = _archive(client, case_id, users.reviewer)
    assert resp.status_code == 200, resp.text
    assert resp.json()["state"] == "Archived"
    listed = client.get(f"{V}/cases", headers=as_user(users.reviewer)).json()["items"]
    assert [(c["case_id"], c["state"]) for c in listed] == [(case_id, "Archived")]     # kept, never deleted
    with Session(engine) as s:
        (ev,) = s.scalars(select(AuditEvent).where(AuditEvent.action == "case.archived")).all()
    assert ev.reason == "test case created by mistake" and ev.actor == f"user:{users.reviewer.id}"
    assert ev.before_value == {"state": "Draft"} and ev.after_value == {"state": "Archived"}


def test_an_archived_case_is_read_only(client, users, case_id):  # noqa: F811
    assert _archive(client, case_id, users.reviewer).status_code == 200
    again = _archive(client, case_id, users.reviewer2)
    assert again.status_code == 409 and again.json()["error"]["code"] == "case_locked"


def test_archiving_needs_a_reason(client, users, case_id):  # noqa: F811
    resp = _archive(client, case_id, users.reviewer, reason="   ")
    assert resp.status_code == 422 and resp.json()["error"]["code"] == "reason_required"


@pytest.mark.parametrize("who", ["analyst", "ic"])
def test_only_reviewers_and_admins_archive(client, users, case_id, who):  # noqa: F811
    assert _archive(client, case_id, getattr(users, who)).status_code == 403


def test_a_running_case_cannot_be_archived(client, engine, users, case_id):  # noqa: F811
    _set_state(engine, case_id, CaseState.EXTRACTING)
    resp = _archive(client, case_id, users.reviewer)
    assert resp.status_code == 503 and resp.json()["error"]["code"] == "pipeline_busy"


def test_an_approved_case_can_be_archived(client, engine, users, case_id):  # noqa: F811
    _set_state(engine, case_id, CaseState.APPROVED)
    assert _archive(client, case_id, users.admin).json()["state"] == "Archived"
