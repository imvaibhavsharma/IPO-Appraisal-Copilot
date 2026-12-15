"""
Stores the engine's results as Calculated Metric Records, append-only (design §4.7, §5.2).

- One record per metric x reporting basis x price basis x period. A run whose result for that key is the same as
  the latest version (value, status, formula, inputs and note) writes nothing; a different one writes the next
  version of the same record. Earlier versions are never changed.
- A key the latest run no longer produces (its inputs changed: an issue type resolved to offer for sale leaves no
  per-band post-issue share count) gets a retired version (no value, note RETIRED_NOTE), so a stale result is never
  read as the case's latest: latest_metrics, the freeze manifest and the API views skip retired records. Produced
  again, the key continues the same record with the next version.
- Inputs are stored as references, each with the formula argument it fills: a field's Extracted Field Record
  (record ID, version), another metric's Calculated Metric Record as stored in this run, or an assumption such as
  the amount tested by its key (no record).
- calculate_case() runs the engine on the case's latest resolved fields (resolver.field_values), with the
  parameters the policy rules give (the stop-loss factor), and stores the results. The case's amount tested and
  price inputs come from the case's fields; a missing one leaves the metrics that need it Unsupported.
- A printed figure and its derived metric that differ (engine DERIVED_CONFLICT) raise one Conflicting value
  exception per basis and period, High, blocking and clear before final, linked to the metrics in conflict; an
  open one with the same description is not raised again. Never silently picked.

Inputs:   case ID; the case's latest Extracted Field Records; catalogue/policy_rules.yaml (parameters)
Outputs:  Calculated Metric Records; audit event metrics.calculated; the engine Results; Conflicting value
          exceptions (printed and derived differ)
Tests:    tests/test_generate.py: stored once, a changed input gives a new version, references point to records,
          a key no longer produced is retired and revived
Design:   docs/design.md §4.7, §5.2
Status:   done (see docs/file-ownership.md)
"""

import uuid
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.audit_chain import append_event
from app.models.calculated_metric import CalculatedMetric
from app.models.enums import ExceptionType, PriceBasis, Severity
from app.models.enums import MetricExceptionStatus as MS
from app.models.exception import ExceptionRecord
from app.pipeline.s5_validate.resolver import field_values, latest_fields
from app.pipeline.s6_calculate.bank_metrics import params_from_ruleset
from app.pipeline.s6_calculate.engine import DERIVED_CONFLICT, MetricResult, Results, Value, compute

ACTOR = "system:s6_calculate"
RETIRED_NOTE = "retired: not produced by the latest calculation run (its inputs changed)"


@dataclass
class StoredMetrics:
    results: Results
    records: list[CalculatedMetric] = field(default_factory=list)       # the latest version of every key
    written: int = 0
    exceptions: list[ExceptionRecord] = field(default_factory=list)


def _key(metric: str, basis: Any, price: Any, period: str | None) -> tuple[str, str, str, str]:
    return (metric, getattr(basis, "value", str(basis)), getattr(price, "value", str(price)), period or "-")


def _record_key(r: CalculatedMetric) -> tuple[str, str, str, str]:
    return _key(r.metric, r.reporting_basis, r.price_basis, r.period_label)


def _input_ref(v: Value, stored: dict[tuple, CalculatedMetric]) -> dict[str, Any]:
    """A field's record (ID, version); another metric's record as stored in this run; an assumption by key."""
    if v.key.startswith("metric."):
        name = v.key.removeprefix("metric.")
        label = v.period.label if v.period else None
        rec = stored.get(_key(name, v.basis, v.price_basis, label)) or stored.get(
            _key(name, v.basis, PriceBasis.NONE, label))
        return {"kind": "metric", "key": name, "record_id": str(rec.record_id) if rec else None,
                "version": rec.version if rec else None}
    return {"kind": "assumption" if v.key.startswith("case.") else "field", "key": v.key,
            "record_id": v.ref[0] if v.ref else None,
            "version": v.ref[1] if v.ref else None}


def _num(v: Any) -> str | None:
    """Compared by value: the engine's 0E-28 and the stored 0 are the same result."""
    return None if v is None else str(v.normalize() if v else 0)


def _content(r: MetricResult, inputs: list[dict[str, Any]]) -> tuple:
    return (_num(r.value), r.status.value, r.formula, r.excel_formula, r.note,
            tuple(tuple(sorted(i.items())) for i in inputs))


def _stored_content(rec: CalculatedMetric) -> tuple:
    return (_num(rec.result), rec.exception_status.value, rec.formula,
            rec.excel_formula, rec.note, tuple(tuple(sorted(i.items())) for i in rec.inputs or []))


def is_retired(rec: CalculatedMetric) -> bool:
    return rec.note == RETIRED_NOTE and rec.result is None


def latest_metrics(session: Session, case_id: Any, *, include_retired: bool = False) -> list[CalculatedMetric]:
    latest = (select(CalculatedMetric.record_id, func.max(CalculatedMetric.version).label("v"))
              .where(CalculatedMetric.case_id == case_id).group_by(CalculatedMetric.record_id).subquery())
    found = session.scalars(select(CalculatedMetric).join(
        latest, (CalculatedMetric.record_id == latest.c.record_id) & (CalculatedMetric.version == latest.c.v)))
    return [r for r in found if include_retired or not is_retired(r)]


def store_results(session: Session, case_id: Any, results: Iterable[MetricResult], *,
                  actor: str = ACTOR) -> StoredMetrics:
    results = list(results)
    out = StoredMetrics(Results(results))
    current = {_record_key(r): r for r in latest_metrics(session, case_id, include_retired=True)}
    stored: dict[tuple, CalculatedMetric] = {}
    for r in results:
        key = _key(r.metric, r.reporting_basis, r.price_basis, r.period.label if r.period else None)
        inputs = [{"arg": a, **_input_ref(v, stored)}
                  for a, v in zip(r.input_args or [None] * len(r.inputs), r.inputs, strict=True)]
        prev = current.get(key)
        if prev is not None and _stored_content(prev) == _content(r, inputs):
            stored[key] = prev
            continue
        rec = CalculatedMetric(
            record_id=prev.record_id if prev else uuid.uuid4(), version=prev.version + 1 if prev else 1,
            case_id=case_id, metric=r.metric, result=r.value, is_nm=r.is_nm, formula=r.formula,
            excel_formula=r.excel_formula, inputs=inputs, unit=r.unit, exception_status=r.status,
            reporting_basis=r.reporting_basis, price_basis=r.price_basis, calc_code_version=r.calc_code_version,
            note=r.note, created_by=actor,
            period_type=r.period.type if r.period else None, period_start=r.period.start if r.period else None,
            period_end=r.period.end if r.period else None, period_months=r.period.months if r.period else None,
            period_label=r.period.label if r.period else None)
        session.add(rec)                                  # IDs set now: later results in this run cite them
        stored[key] = rec
        out.written += 1
    for key, prev in current.items():                    # no longer produced: retired, never read as latest
        if key in stored or is_retired(prev):
            continue
        session.add(CalculatedMetric(
            record_id=prev.record_id, version=prev.version + 1, case_id=case_id, metric=prev.metric, result=None,
            is_nm=False, formula=prev.formula, excel_formula=prev.excel_formula, inputs=[], unit=prev.unit,
            exception_status=MS.UNSUPPORTED, reporting_basis=prev.reporting_basis, price_basis=prev.price_basis,
            calc_code_version=prev.calc_code_version, note=RETIRED_NOTE, created_by=actor,
            period_type=prev.period_type, period_start=prev.period_start, period_end=prev.period_end,
            period_months=prev.period_months, period_label=prev.period_label))
        out.written += 1
    session.flush()
    out.records = list(stored.values())
    if out.written:
        append_event(session, actor=actor, action="metrics.calculated", record_type="case", record_id=case_id,
                     after_value={"results": len(results), "written": out.written})
    return out


def calculate_case(session: Session, case_id: Any, *, extra: Iterable[Value] = ()) -> StoredMetrics:
    """The engine on the case's latest fields (plus `extra` inputs such as the amount tested), stored."""
    from app.models.case import Case
    from app.pipeline.s7_policy.loader import load_rules

    values = [*field_values(latest_fields(session, case_id)), *extra]
    case = session.get(Case, case_id)
    params = params_from_ruleset(load_rules(board=case.ipo_type.value if case and case.ipo_type else None))
    out = store_results(session, case_id, compute(values, params=params))
    out.exceptions = raise_derived_conflicts(session, case_id, out.records)
    return out


def raise_derived_conflicts(session: Session, case_id: Any, records: Iterable[CalculatedMetric], *,
                            actor: str = ACTOR) -> list[ExceptionRecord]:
    """One Conflicting value exception per printed-vs-derived disagreement (basis and period)."""
    groups: dict[str, list[CalculatedMetric]] = defaultdict(list)
    for rec in records:
        if rec.exception_status == MS.CONFLICT_IN_INPUT and (rec.note or "").startswith(DERIVED_CONFLICT):
            where = f"{rec.reporting_basis.value.lower()}, {rec.period_label}"
            groups[f"{rec.note} ({where}): a reviewer must pick the value"].append(rec)
    if not groups:
        return []
    latest = (select(ExceptionRecord.record_id, func.max(ExceptionRecord.version).label("v"))
              .where(ExceptionRecord.case_id == case_id).group_by(ExceptionRecord.record_id).subquery())
    # Raised once per text: open, or already resolved by a reviewer (a resolution of the same values holds; else the
    # next run would raise it again and the case could never be approved). Other values give another text.
    known = {e.description for e in session.scalars(select(ExceptionRecord).join(
        latest, (ExceptionRecord.record_id == latest.c.record_id) & (ExceptionRecord.version == latest.c.v)))
        if e.type == ExceptionType.CONFLICTING_VALUE}
    out = []
    for desc, recs in sorted(groups.items()):
        if desc in known:
            continue
        exc = ExceptionRecord(
            case_id=case_id, type=ExceptionType.CONFLICTING_VALUE, severity=Severity.HIGH, blocking=True,
            clear_before_final=True, description=desc,
            linked_records=[{"record_type": "metric", "record_id": str(r.record_id), "version": r.version}
                            for r in sorted(recs, key=lambda r: (r.metric, r.price_basis.value))],
            created_by=actor)
        session.add(exc)
        session.flush()
        out.append(exc)
        append_event(session, actor=actor, case_id=case_id, record_type="exception", record_id=exc.record_id,
                     action="exception.raised", after_value={"type": exc.type.value, "severity": exc.severity.value,
                                                             "blocking": True, "description": exc.description})
    return out
