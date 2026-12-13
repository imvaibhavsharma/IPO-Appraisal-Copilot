"""
Shared helpers for the API's writes (Step 4): a new version of an append-only record, and re-running what depends
on a change.

- `new_version(prev, actor, **changes)`: copies every column of the previous version into a new row with the same
  record_id and version + 1 (design §4.10). The original row is never touched. Two writers saving the same next
  version collide on UNIQUE(record_id, version): the error handler turns that into 409 version_conflict.
- `rerun_downstream(db, case)`: after a correction or a new amount tested, stages 6-7 again through the pipeline's
  own functions (calculate_case with the case's amount tested, then evaluate_case), as agreed until
  orchestrator.downstream_of exists. It reports what changed (metrics written, rules with a new version), and
  approved IC Note sections bound to a changed record get a new version marked "Changes since approval" (the
  approval stays on record, so the reviewer sees what moved).

Nothing here computes a business value: values, statuses and conclusions come from the pipeline.

Inputs:   DB session, rows
Outputs:  new row versions, audit events, `Affected`
Tests:    tests/test_api_writes.py
Design:   docs/design.md §4.10 (append-only, optimistic lock), §3 (re-run only downstream)
Status:   in progress (see docs/file-ownership.md)
"""

from dataclasses import dataclass, field
from typing import Any, TypeVar

from sqlalchemy import inspect as sa_inspect
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.record_views import latest_sections
from app.core.audit_chain import append_event
from app.models.case import Case
from app.models.case_version import CaseVersion
from app.models.enums import SectionReviewStatus
from app.models.ic_note_section import IcNoteSection
from app.pipeline.s6_calculate.engine import Value
from app.pipeline.s6_calculate.records import calculate_case, latest_metrics
from app.pipeline.s7_policy.records import evaluate_case, latest_tests

T = TypeVar("T")
_NOT_COPIED = {"id", "version", "created_at", "created_by"}


def new_version(prev: T, actor: str, **changes: Any) -> T:
    """A new row: prev's columns, then `changes`, same record_id, version + 1. The caller adds and flushes."""
    cls = type(prev)
    cols = {a.key: getattr(prev, a.key) for a in sa_inspect(cls).column_attrs if a.key not in _NOT_COPIED}
    row = cls(**{**cols, **changes})
    row.version = prev.version + 1
    row.created_by = actor
    return row


@dataclass
class Affected:
    metrics: int = 0
    rules: list[str] = field(default_factory=list)
    sections_withdrawn: list[str] = field(default_factory=list)
    exceptions_resolved: list[str] = field(default_factory=list)

    def json(self) -> dict:
        return {"metrics": self.metrics, "rules": self.rules, "sections_withdrawn": self.sections_withdrawn,
                "exceptions_resolved": self.exceptions_resolved}


def rerun_downstream(db: Session, case: Case, actor: str, *, changed_records: set[str] = frozenset(),
                     out: Affected | None = None) -> Affected:
    """Stages 6-7 on the case's latest records; the caller commits."""
    out = out or Affected()
    metrics_before = {str(m.record_id): m.version for m in latest_metrics(db, case.id)}
    tests_before = {t.rule_id: t.version for t in latest_tests(db, case.id)}
    extra = [Value("case.amount_tested", case.amount_tested)] if case.amount_tested is not None else []
    calc = calculate_case(db, case.id, extra=extra)
    tests = evaluate_case(db, case.id, calc.results)
    out.metrics = calc.written
    out.rules = sorted(t.rule_id for t in tests if tests_before.get(t.rule_id) != t.version)
    changed = set(changed_records) | {str(m.record_id) for m in calc.records
                                      if metrics_before.get(str(m.record_id)) != m.version}
    out.sections_withdrawn = withdraw_sections(db, case, changed, actor)
    return out


def withdraw_sections(db: Session, case: Case, changed: set[str], actor: str) -> list[str]:
    """Approved sections of the latest case version bound to a changed record: new version, Changes since approval."""
    cv = db.scalars(select(CaseVersion).where(CaseVersion.case_id == case.id)
                    .order_by(CaseVersion.version_number.desc()).limit(1)).first()
    if cv is None or not changed:
        return []
    names = []
    for s in latest_sections(db, case.id, cv.id):
        if s.reviewer_status != SectionReviewStatus.APPROVED:
            continue
        bound = {str(b.get("record_id")) for b in s.approved_record_versions or ()}
        hit = sorted(bound & changed)
        if not hit:
            continue
        row = new_version(s, actor, reviewer_status=SectionReviewStatus.CHANGES_SINCE_APPROVAL)
        db.add(row)
        db.flush()
        append_event(db, actor=actor, action="ic_note.section_withdrawn", record_type="ic_note_section",
                     record_id=s.record_id, version=row.version, case_id=case.id,
                     before_value={"reviewer_status": s.reviewer_status.value},
                     after_value={"reviewer_status": row.reviewer_status.value, "changed_records": hit})
        names.append(s.section_name)
    return names


def latest_section(db: Session, case_id: Any, record_id: Any) -> IcNoteSection | None:
    return db.scalars(select(IcNoteSection).where(IcNoteSection.case_id == case_id,
                                                  IcNoteSection.record_id == record_id)
                      .order_by(IcNoteSection.version.desc()).limit(1)).first()
