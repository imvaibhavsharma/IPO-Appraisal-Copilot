"""
Flags market snapshots (approved captures of public pages: exchanges, aggregators) against the case's appraisal
as-of time, and says which ones resolution must leave out (design §3, §9.2, §16.5).

- Post-decision: the data as-of time is after the appraisal as-of. Excluded from analysis (the resolver leaves its
  readings out); a Medium, non-blocking Post-decision data exception says so.
- Stale: the data is older than settings.snapshot_stale_hours at the appraisal as-of. A Medium, non-blocking Stale
  market data exception; the readings are still used, with the exception beside them.
- No data timestamp (data as-of unknown): judged on the retrieval time, and the exception says so. Retrieved after
  the appraisal as-of, it may hold later data: Stale, saying it was captured after the as-of time (it cannot be
  shown to be post-decision, so it is not excluded; a reviewer decides).
- An unapproved source is excluded until an admin approves it (no exception: it is not market data yet).
- The flags on the Snapshot row are set here; a change is audited (snapshot.flagged). Each exception is raised
  once per text: open, or cleared by a reviewer, it is not raised again.

Inputs:   Snapshot rows of the case, the case's appraisal as-of, settings.snapshot_stale_hours
Outputs:  flags on Snapshot rows, Stale market data and Post-decision data exceptions; excluded document IDs
Tests:    tests/test_snapshots.py
Design:   docs/design.md §3, §4.6, §9.2, §16.5
Status:   done (see docs/file-ownership.md)
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import settings
from app.core.audit_chain import append_event
from app.models.case import Case
from app.models.enums import ExceptionType, Severity
from app.models.exception import ExceptionRecord
from app.models.snapshot import Snapshot

ACTOR = "system:s5_validate"


@dataclass(frozen=True)
class Assessment:
    stale: bool
    post_decision: bool
    excluded: str | None                    # why resolution leaves its readings out; None: used
    note: str | None                        # the exception's text; None: nothing to say


def _aware(t: datetime | None) -> datetime | None:
    return t if t is None or t.tzinfo is not None else t.replace(tzinfo=UTC)


def assess(snap: Snapshot, as_of: datetime, stale_hours: int) -> Assessment:
    as_of = _aware(as_of)
    data, got = _aware(snap.data_as_of), _aware(snap.retrieved_at)
    name = snap.source_name
    if not snap.approved_source:
        return Assessment(False, False, f"{name} is not an approved source", None)
    if data is not None and data > as_of:
        return Assessment(False, True, f"{name}: published {data.isoformat()}, after the appraisal as-of",
                          f"Post-decision data: {name} snapshot published {data.isoformat()}, after the appraisal "
                          f"as-of {as_of.isoformat()}; excluded from analysis")
    when, basis = (data, "data as-of") if data is not None else (got, "retrieval time (no data timestamp)")
    if data is None and got > as_of:
        return Assessment(True, False, None,
                          f"Stale market data: {name} snapshot has no data timestamp and was captured after the "
                          f"appraisal as-of ({got.isoformat()}), so it may hold later data; judged on its "
                          f"retrieval time (no data timestamp)")
    age = as_of - when
    if age > timedelta(hours=stale_hours):
        return Assessment(True, False, None,
                          f"Stale market data: {name} snapshot is {age.days} day(s) "
                          f"{age.seconds // 3600} hour(s) old at the appraisal as-of (limit {stale_hours} hours), "
                          f"judged on its {basis}")
    return Assessment(False, False, None, None)


def _snapshots(session: Session, case_id: Any) -> tuple[Case | None, list[Snapshot]]:
    return session.get(Case, case_id), list(session.scalars(select(Snapshot).where(Snapshot.case_id == case_id)))


def excluded_documents(session: Session, case_id: Any, *, stale_hours: int | None = None) -> dict[Any, str]:
    """Document ID -> why resolution leaves its readings out (post-decision, or an unapproved source)."""
    case, snaps = _snapshots(session, case_id)
    if case is None or case.appraisal_as_of is None:
        return {}
    hours = settings.snapshot_stale_hours if stale_hours is None else stale_hours
    out = {}
    for s in snaps:
        a = assess(s, case.appraisal_as_of, hours)
        if a.excluded:
            out[s.document_id] = a.excluded
    return out


def flag_snapshots(session: Session, case_id: Any, *, stale_hours: int | None = None,
                   actor: str = ACTOR) -> list[ExceptionRecord]:
    """Set each snapshot's flags and raise what is new. The caller commits."""
    case, snaps = _snapshots(session, case_id)
    if case is None or case.appraisal_as_of is None or not snaps:
        return []
    hours = settings.snapshot_stale_hours if stale_hours is None else stale_hours
    latest = (select(ExceptionRecord.record_id, func.max(ExceptionRecord.version).label("v"))
              .where(ExceptionRecord.case_id == case_id).group_by(ExceptionRecord.record_id).subquery())
    known = {e.description for e in session.scalars(select(ExceptionRecord).join(
        latest, (ExceptionRecord.record_id == latest.c.record_id) & (ExceptionRecord.version == latest.c.v)))}
    raised = []
    for s in sorted(snaps, key=lambda s: (s.source_name, str(s.document_id))):
        a = assess(s, case.appraisal_as_of, hours)
        if (s.stale, s.post_decision) != (a.stale, a.post_decision):
            before = {"stale": s.stale, "post_decision": s.post_decision}
            s.stale, s.post_decision = a.stale, a.post_decision
            append_event(session, actor=actor, action="snapshot.flagged", record_type="snapshot", record_id=s.id,
                         case_id=case_id, source_document_id=s.document_id, before_value=before,
                         after_value={"stale": a.stale, "post_decision": a.post_decision})
        if a.note is None or a.note in known:
            continue
        exc = ExceptionRecord(case_id=case_id, severity=Severity.MEDIUM, blocking=False, description=a.note,
                              type=ExceptionType.POST_DECISION_DATA if a.post_decision
                              else ExceptionType.STALE_MARKET_DATA,
                              linked_records=[{"record_type": "document", "record_id": str(s.document_id)}],
                              created_by=actor)
        session.add(exc)
        session.flush()
        known.add(a.note)
        raised.append(exc)
        append_event(session, actor=actor, case_id=case_id, record_type="exception", record_id=exc.record_id,
                     action="exception.raised", after_value={"type": exc.type.value, "severity": exc.severity.value,
                                                             "blocking": False})
    session.flush()
    return raised
