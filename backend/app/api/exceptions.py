"""
Exception endpoints: list a case's exceptions (latest version of each) with counts by severity and type,
optionally filtered by status, severity and type.

Resolve (POST .../resolve; Reviewer, design §10.1): a new version of the exception, Resolved or Accepted as risk,
with a mandatory rationale and the version the user saw. A Conflicting value is resolved only by choosing the value,
never waved through: between two readings of a field, through the field's select_candidate correction; between a
printed figure and the computed one (linked to metrics), with `chosen: "computed"` (_check_choice). Accepting as a
known risk is allowed where design §9.2 allows it: an Accounting check failed ("until resolved or accepted") or any
non-blocking exception; never an Excel mismatch (export stays stopped). The list is ACCEPTABLE_AS_RISK below.

Inputs:   HTTP requests, DB session
Outputs:  { case_id, items: ExceptionRecord[], counts: ExceptionCounts }
Tests:    tests/test_api_read.py (shape, filters, counts); tests/test_api_writes.py (resolve, accept as risk, rules)
Design:   docs/design.md §9.2
Status:   in progress (see docs/file-ownership.md)
"""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.api import deps, writes
from app.api.case_view import CaseReader, exception_counts
from app.api.errors import bad_request, not_found, validation_error
from app.api.record_views import RecordContext, exception_record
from app.api.serializers import CaseContext, actor_display, latest_versions, users_by_id
from app.core.audit_chain import append_event
from app.models.base import utcnow
from app.models.enums import ExceptionStatus, ExceptionType, Role, Severity
from app.models.exception import ExceptionRecord
from app.models.user import User

router = APIRouter()
Reviewer = Annotated[User, Depends(deps.require_role(Role.REVIEWER))]
ACCEPTABLE_AS_RISK_WHEN_BLOCKING = {ExceptionType.ACCOUNTING_CHECK_FAILED}       # design §9.2
NEVER_ACCEPTED = {ExceptionType.EXCEL_MISMATCH, ExceptionType.CONFLICTING_VALUE}
_SEVERITY = {s.value: i for i, s in enumerate(Severity)}          # Critical first


@router.get("/cases/{case_id}/exceptions")
def list_exceptions(case: CaseReader, db: deps.DB, user: deps.CurrentUser, status: str | None = None,
                    severity: str | None = None,
                    type: str | None = None) -> dict:  # noqa: A002  (contract parameter name)
    excs = latest_versions(db, ExceptionRecord, case.id)
    users = users_by_id(db)
    rc = RecordContext(CaseContext(db, case.id), user)
    shown = [e for e in excs if (status is None or e.status.value == status)
             and (severity is None or e.severity.value == severity) and (type is None or e.type.value == type)]
    shown.sort(key=lambda e: (e.status.value != "Open", _SEVERITY[e.severity.value], e.created_at))
    return {"case_id": str(case.id),
            "items": [exception_record(e, rc, lambda a: actor_display(a, users)[0]) for e in shown],
            "counts": exception_counts(excs)}


class Resolve(BaseModel):
    base_version: int
    action: Literal["resolve", "accept_as_risk"]
    rationale: str | None = None
    chosen: Literal["computed", "printed"] | None = None   # a printed-against-computed conflict: the value used


def acceptable_as_risk(exc: ExceptionRecord) -> bool:
    if exc.type in NEVER_ACCEPTED:
        return False
    return not exc.blocking or exc.type in ACCEPTABLE_AS_RISK_WHEN_BLOCKING


def _check_choice(exc: ExceptionRecord, body: Resolve) -> None:
    """A Conflicting value is resolved by choosing the value, never waved through. Between two readings of a field:
    the field's select_candidate correction. Between a printed figure and the one computed from the inputs (its
    links are metrics, nothing to select): `chosen: computed`, the bank's method, which the outputs use; the printed
    figure stays cited as the reference. Choosing the printed one is refused: the outputs would not use it."""
    links = [link for link in exc.linked_records or () if isinstance(link, dict)]
    field = next((link.get("record_id") for link in links if link.get("record_type") == "field"), None)
    if field is not None or not links or any(link.get("record_type") != "metric" for link in links):
        raise validation_error("A Conflicting value is resolved by choosing the value: use the field's "
                               "select_candidate correction", field="action", field_record_id=field)
    if body.action != "resolve":
        raise validation_error("A Conflicting value is resolved by choosing the value, not accepted as a risk",
                               field="action")
    if body.chosen is None:
        raise validation_error("Choose the value used: chosen = computed (the bank's method)", field="chosen")
    if body.chosen != "computed":
        raise validation_error("The outputs use the computed value (the bank's method); the printed figure stays cited "
                               "as the reference. To use another figure, correct the input it is computed from",
                               field="chosen")


@router.post("/cases/{case_id}/exceptions/{exception_id}/resolve")
def resolve_exception(case_id: str, exception_id: str, body: Resolve, user: Reviewer, db: deps.DB) -> dict:
    case = deps.get_case(db, case_id)
    deps.ensure_case_writable(case)
    deps.ensure_not_running(case)
    exc = next((e for e in latest_versions(db, ExceptionRecord, case.id) if str(e.record_id) == exception_id), None)
    if exc is None:
        raise not_found("Exception", exception_id)
    deps.check_base_version(exc.version, body.base_version)
    rationale = deps.require_reason(body.rationale, "rationale")
    if exc.status != ExceptionStatus.OPEN:
        raise bad_request(f"The exception is already {exc.status.value}", status=exc.status.value)
    if exc.type == ExceptionType.CONFLICTING_VALUE:
        _check_choice(exc, body)
    if body.action == "accept_as_risk" and not acceptable_as_risk(exc):
        raise validation_error(f"A blocking {exc.type.value} exception cannot be accepted as a risk; resolve it",
                               field="action", type=exc.type.value)
    actor = deps.actor_of(user)
    status = ExceptionStatus.RESOLVED if body.action == "resolve" else ExceptionStatus.ACCEPTED_AS_RISK
    resolution = {"action": body.action, **({"chosen": body.chosen} if body.chosen else {})}
    new = writes.new_version(exc, actor, status=status, rationale=rationale, resolved_by=actor, resolved_at=utcnow(),
                             resolution=resolution)
    db.add(new)
    db.flush()
    append_event(db, actor=actor, action="exception.resolved" if body.action == "resolve" else
                 "exception.accepted_as_risk", record_type="exception", record_id=exc.record_id, version=new.version,
                 case_id=case.id, reason=rationale, before_value={"status": exc.status.value},
                 after_value={"status": new.status.value, "type": exc.type.value, "blocking": exc.blocking})
    db.commit()
    users = users_by_id(db)
    return exception_record(new, RecordContext(CaseContext(db, case.id), user), lambda a: actor_display(a, users)[0])
