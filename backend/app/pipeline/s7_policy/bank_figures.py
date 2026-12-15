"""
Cross-checks of the bank's own figures (decision 15 Dec 2026), raised as non-blocking exceptions: both figures are
used where the bank uses them, and the reviewer sees that they disagree.

- Capital market exposure: the portfolio tentative exposure (includes pending IPO amounts; the limits table) and
  the reported CME (as on the deck's date; the regulatory table) differ by more than CME_TOLERANCE (relative):
  Policy uncertainty, Medium, non-blocking.
- Net worth: the net worth the CME deck implies (its exposure over its stated % of net worth,
  metric bank_net_worth_implied) differs from the stated net worth by more than NET_WORTH_TOLERANCE (relative):
  Policy uncertainty, Low, non-blocking.
- Raised once while open (same description). An open one whose figures have changed is resolved as superseded;
  one whose figures now agree is resolved with that note. Nothing here changes a value or picks between figures.

Inputs:   the case's latest bank.* field records, the run's Calculated Metric results
Outputs:  Exception Records (Policy uncertainty, Medium / Low, non-blocking) and audit events
Tests:    tests/test_bank_figures.py
Design:   docs/design.md §14.1 (15 Dec 2026, CME and net worth)
Status:   done (see docs/file-ownership.md)
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.audit_chain import append_event
from app.core.decimal_ctx import D
from app.models.enums import Availability, ExceptionStatus, ExceptionType, Severity
from app.models.exception import ExceptionRecord
from app.models.base import utcnow

ACTOR = "system:s7_policy"
CME_TOLERANCE = D("0.005")              # 0.5% of the larger figure
NET_WORTH_TOLERANCE = D("0.01")         # 1% of the stated net worth
CME = "Bank figures: capital market exposure"
NET_WORTH = "Bank figures: net worth"
FIELDS = ("bank.cme_portfolio_tentative", "bank.cme_reported", "bank.net_worth", "bank.cme_reported_pct_net_worth")


@dataclass(frozen=True)
class Finding:
    kind: str                           # CME or NET_WORTH: the description's prefix
    severity: Severity
    description: str
    fields: tuple[str, ...]


def _crore(v: Decimal) -> str:
    return f"₹{(v / D('10000000')).quantize(D('0.01')):,} crore"


def findings(values: Mapping[str, Decimal | None], implied_net_worth: Decimal | None) -> list[Finding]:
    out = []
    port, reported = values.get("bank.cme_portfolio_tentative"), values.get("bank.cme_reported")
    if port is not None and reported is not None and abs(port - reported) > CME_TOLERANCE * max(port, reported):
        out.append(Finding(CME, Severity.MEDIUM, (
            f"{CME}: the portfolio tentative exposure {_crore(port)} (includes pending IPO amounts; used in the "
            f"limits table) differs from the reported capital market exposure {_crore(reported)} (as on the CME "
            f"deck's date; used in the regulatory limits table). Both are shown where the bank uses them; the "
            f"reviewer confirms which applies to each table."), ("bank.cme_portfolio_tentative", "bank.cme_reported")))
    nw = values.get("bank.net_worth")
    if nw and implied_net_worth is not None and abs(implied_net_worth - nw) > NET_WORTH_TOLERANCE * nw:
        out.append(Finding(NET_WORTH, Severity.LOW, (
            f"{NET_WORTH}: the stated net worth {_crore(nw)} (used for the internal limits) differs from the "
            f"{_crore(implied_net_worth)} the CME deck implies (its exposure over its stated % of net worth). The "
            f"stated figure is used."), ("bank.net_worth", "bank.cme_reported", "bank.cme_reported_pct_net_worth")))
    return out


def _open(session: Session, case_id: Any) -> list[ExceptionRecord]:
    latest = (select(ExceptionRecord.record_id, func.max(ExceptionRecord.version).label("v"))
              .where(ExceptionRecord.case_id == case_id, ExceptionRecord.type == ExceptionType.POLICY_UNCERTAINTY)
              .group_by(ExceptionRecord.record_id).subquery())
    return [e for e in session.scalars(select(ExceptionRecord).join(
        latest, (ExceptionRecord.record_id == latest.c.record_id) & (ExceptionRecord.version == latest.c.v)))
        if e.status == ExceptionStatus.OPEN and e.description.startswith((CME, NET_WORTH))]


def record(session: Session, case_id: Any, found: Iterable[Finding],
           field_records: Mapping[str, Any] | None = None) -> list[ExceptionRecord]:
    """Raise each finding once while open; resolve open ones that changed or no longer hold."""
    found = list(found)
    by_kind = {f.kind: f for f in found}
    raised = []
    for e in _open(session, case_id):
        kind = CME if e.description.startswith(CME) else NET_WORTH
        now = by_kind.get(kind)
        if now is not None and now.description == e.description:
            by_kind.pop(kind)                                  # raised once while open
            continue
        why = "superseded: the bank's figures changed" if now is not None else "the bank's figures now agree"
        closed = ExceptionRecord(
            record_id=e.record_id, version=e.version + 1, case_id=case_id, type=e.type, severity=e.severity,
            blocking=e.blocking, clear_before_final=e.clear_before_final, linked_records=e.linked_records,
            description=e.description, status=ExceptionStatus.RESOLVED, resolution={"action": "superseded"},
            rationale=why, resolved_by=ACTOR, resolved_at=utcnow(), created_by=ACTOR)
        session.add(closed)
        session.flush()
        append_event(session, actor=ACTOR, case_id=case_id, record_type="exception", record_id=e.record_id,
                     action="exception.resolved", before_value={"status": e.status.value},
                     after_value={"status": closed.status.value, "rationale": why})
    for f in by_kind.values():
        links = [{"record_type": "field", "record_id": str(r.record_id), "version": r.version}
                 for name in f.fields if (r := (field_records or {}).get(name)) is not None]
        exc = ExceptionRecord(case_id=case_id, type=ExceptionType.POLICY_UNCERTAINTY, severity=f.severity,
                              blocking=False, clear_before_final=False, description=f.description[:4000],
                              linked_records=links, created_by=ACTOR)
        session.add(exc)
        session.flush()
        append_event(session, actor=ACTOR, case_id=case_id, record_type="exception", record_id=exc.record_id,
                     action="exception.raised", after_value={"type": exc.type.value, "severity": f.severity.value,
                                                             "blocking": False, "check": f.kind})
        raised.append(exc)
    return raised


def check(session: Session, case_id: Any, results: Iterable[Any]) -> list[ExceptionRecord]:
    """The case's bank figures from its latest field records and the run's metric results."""
    from app.pipeline.s5_validate.resolver import latest_fields

    recs = {f.field_name: f for f in latest_fields(session, case_id)
            if f.field_name in FIELDS and f.availability == Availability.AVAILABLE and isinstance(f.value, Decimal)}
    implied = next((m.value for m in results if m.metric == "bank_net_worth_implied"), None)
    return record(session, case_id, findings({k: r.value for k, r in recs.items()}, implied), recs)
