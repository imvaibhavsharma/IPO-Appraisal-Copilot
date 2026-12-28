"""
Assigns rule-based High/Medium/Low bands: after the resolver's band, the accounting checks lower it (design §9.3).

- The resolver gives each record its band from what backs it (validation_basis): two methods agree (table parser
  and vision model) is High, two documents Medium-High, one reading or the same document twice Medium, a conflict
  Low. High also needs every covering accounting check to pass (§9.3): this stage runs the seven checks
  (accounting_checks.py) on the resolved values and lowers every field a failed check involves to Low, with the
  failed checks in its note ("Low: accounting check failed (income_to_pbt)"). A check that is Not checked (an input
  missing) lowers nothing; a field no check covers keeps its band.
- One Accounting check failed exception per failure (High, blocking until resolved or accepted), raised once while
  open; an open one whose check now passes is resolved by the system, saying so. No value is ever changed.
- The sanity checks (sanity_checks.py: the issue terms against SEBI's structural rules, the listed peers against their
  own arithmetic) run on the same values; each failure is a Low confidence exception (Medium, blocking), raised and
  closed the same way. They lower no band.
- A failure a reviewer has closed (accepted, or resolved with a reason) is not raised again while the figures in it are
  the same.
- When no failing check covers a lowered field any more, its band is restored from its validation basis.
- Rounding: the coarsest unit of the financial values the checks read, from each value's printed unit note and
  decimals (₹ million to two decimals = ₹10,000); none known, no check runs (said in the summary).
- A record a reviewer confirmed, overrode or entered is never changed here. A lowered record is a new version; the
  resolver treats the lowering as no change of its own (resolver.split_lowered), so re-runs write nothing new.

Inputs:   the case's latest Extracted Field Records and their chosen candidates
Outputs:  new record versions (band lowered or restored), Accounting check failed and Low confidence exceptions, audit
          events
Tests:    tests/test_confidence.py: a failed check lowers High to Low and raises once; passing restores; reviewer
          records untouched; re-runs write nothing
Design:   docs/design.md §7.3, §9.2, §9.3
Status:   done (see docs/file-ownership.md)
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from sqlalchemy import func, inspect, select
from sqlalchemy.orm import Session

from app.core.audit_chain import append_event
from app.core.errors import NormalisationError
from app.models.base import utcnow
from app.models.case import Case
from app.models.enums import Confidence, ExceptionStatus, ExceptionType
from app.models.exception import ExceptionRecord
from app.models.extracted_field import ExtractedField
from app.models.field_candidate import FieldCandidate
from app.pipeline.s5_validate.accounting_checks import (
    AccountingResult,
    CheckStatus,
    accounting_exceptions,
    fields_to_lower,
    run_accounting_checks,
)
from app.pipeline.s5_validate.normalise import unit_multiplier
from app.pipeline.s5_validate.sanity_checks import DESCRIPTION, SanityResult, run_sanity_checks, sanity_exceptions
from app.pipeline.s5_validate.resolver import (
    BASIS_BANDS,
    HUMAN,
    LOWERED,
    field_values,
    latest_fields,
    split_lowered,
)

ACTOR = "system:s5_confidence"
_DECIMALS = re.compile(r"\.(\d+)\)?\s*$")
_SKIP = {"id", "record_id", "version", "created_at", "created_by"}


@dataclass
class ConfidenceSummary:
    rounding_unit: Decimal | None = None
    results: list[AccountingResult] = field(default_factory=list)
    sanity: list[SanityResult] = field(default_factory=list)
    lowered: list[ExtractedField] = field(default_factory=list)
    restored: list[ExtractedField] = field(default_factory=list)
    raised: list[ExceptionRecord] = field(default_factory=list)
    resolved: int = 0
    note: str | None = None


def rounding_unit(session: Session, records: Iterable[ExtractedField]) -> Decimal | None:
    """The coarsest printed rounding of the financial amounts (unit note x last printed decimal), in ₹."""
    ids = [r.chosen_candidate_id for r in records if r.field_name.startswith("financial.") and r.unit == "INR"
           and r.chosen_candidate_id is not None]
    units = []
    for c in session.scalars(select(FieldCandidate).where(FieldCandidate.id.in_(ids))) if ids else []:
        try:
            mult = unit_multiplier(c.unit_as_printed)
        except NormalisationError:
            continue
        if mult is None or not c.raw_text:
            continue
        m = _DECIMALS.search(c.raw_text)
        units.append(mult * Decimal(10) ** -(len(m.group(1)) if m else 0))
    return max(units) if units else None


def _next(rec: ExtractedField, **changes: Any) -> ExtractedField:
    cols = {a.key: getattr(rec, a.key) for a in inspect(ExtractedField).mapper.column_attrs if a.key not in _SKIP}
    new = ExtractedField(**{**cols, **changes}, created_by=ACTOR)
    new.record_id, new.version = rec.record_id, rec.version + 1
    return new


def _raised_before(session: Session, case_id: Any, type_: ExceptionType, starts: str) -> list[ExceptionRecord]:
    """The latest version of every exception of the type whose description starts so."""
    latest = (select(ExceptionRecord.record_id, func.max(ExceptionRecord.version).label("v"))
              .where(ExceptionRecord.case_id == case_id, ExceptionRecord.type == type_)
              .group_by(ExceptionRecord.record_id).subquery())
    return [e for e in session.scalars(select(ExceptionRecord).join(
        latest, (ExceptionRecord.record_id == latest.c.record_id) & (ExceptionRecord.version == latest.c.v)))
        if e.description.startswith(starts)]


def _keep_exceptions(session: Session, case_id: Any, out: "ConfidenceSummary", failing: list[dict[str, Any]],
                     before: list[ExceptionRecord], passed: int, why: str) -> None:
    """Raise each failure once, and close the open ones whose check no longer fails."""
    open_ = [e for e in before if e.status == ExceptionStatus.OPEN]
    have = {e.description for e in before if e.status == ExceptionStatus.OPEN or e.resolved_by != ACTOR}
    for content in failing:
        if content["description"] in have:
            continue
        exc = ExceptionRecord(case_id=case_id, clear_before_final=True, created_by=ACTOR, **content)
        session.add(exc)
        session.flush()
        out.raised.append(exc)
        append_event(session, actor=ACTOR, case_id=case_id, record_type="exception", record_id=exc.record_id,
                     action="exception.raised", after_value={"type": exc.type.value, "severity": exc.severity.value,
                                                             "blocking": exc.blocking, "description": exc.description})
    now_failing = {c["description"] for c in failing}
    for e in open_:
        if e.description in now_failing:
            continue
        done = ExceptionRecord(case_id=e.case_id, type=e.type, severity=e.severity, blocking=e.blocking,
                               clear_before_final=e.clear_before_final, linked_records=e.linked_records,
                               description=e.description, status=ExceptionStatus.RESOLVED,
                               resolution={"action": "check_passes", "checks_passed": passed}, rationale=why,
                               resolved_by=ACTOR, resolved_at=utcnow(), created_by=ACTOR)
        done.record_id, done.version = e.record_id, e.version + 1
        session.add(done)
        session.flush()
        out.resolved += 1
        append_event(session, actor=ACTOR, case_id=case_id, record_type="exception", record_id=e.record_id,
                     action="exception.resolved", after_value={"description": e.description})


# the lines whose check direction follows their printed label, and the word that tells the label from the headings
# around it in the candidate's header path ("Income > Exceptional items > For the year ended ...")
_DIRECTED_LINES = {"financial.exceptional_items": "exceptional", "financial.total_tax_expense": "tax",
                   "financial.share_of_associates": "share"}


def printed_labels(session: Session, records: list[ExtractedField]) -> dict[str, str]:
    """Record ID -> the printed row label of its chosen candidate, for the lines whose check direction follows it."""
    out = {}
    for rec in records:
        word = _DIRECTED_LINES.get(rec.field_name)
        if word and rec.chosen_candidate_id is not None:
            cand = session.get(FieldCandidate, rec.chosen_candidate_id)
            path = [str(h) for h in (cand.table_header_path or [])] if cand is not None else []
            if path:
                out[str(rec.record_id)] = next((h for h in reversed(path) if word in h.lower()), path[0])
    return out


def apply_checks(session: Session, case_id: Any) -> ConfidenceSummary:
    """Run the sanity and accounting checks on the resolved values; lower, restore and raise. The caller commits."""
    out = ConfidenceSummary()
    records = latest_fields(session, case_id)
    out.sanity = run_sanity_checks(field_values(records), ipo_type=session.get(Case, case_id).ipo_type)
    _keep_exceptions(session, case_id, out, sanity_exceptions(out.sanity),
                     _raised_before(session, case_id, ExceptionType.LOW_CONFIDENCE, DESCRIPTION),
                     sum(1 for r in out.sanity if r.status == CheckStatus.PASS),
                     "the sanity check no longer fails on the current values")
    out.rounding_unit = rounding_unit(session, records)
    if out.rounding_unit is None:
        out.note = "no financial amount with a printed unit and decimals: accounting checks not run"
        return out
    out.results = run_accounting_checks(field_values(records), rounding_unit=out.rounding_unit,
                                        labels=printed_labels(session, records))
    lower = fields_to_lower(out.results)

    for rec in records:
        if rec.validation_status in HUMAN:
            continue
        failed = lower.get((str(rec.record_id), rec.version))
        lowered, rest = split_lowered(rec.note)
        if failed and not lowered:
            note = f"{LOWERED} ({', '.join(sorted(set(failed)))})" + (f" | {rest}" if rest else "")
            new = _next(rec, confidence=Confidence.LOW, note=note)
            out.lowered.append(new)
        elif lowered and not failed:
            band = BASIS_BANDS.get(rec.validation_basis, BASIS_BANDS[None])[0]
            new = _next(rec, confidence=band, note=rest)
            out.restored.append(new)
        else:
            continue
        session.add(new)
        session.flush()
        append_event(session, actor=ACTOR, case_id=case_id, record_type="field", record_id=new.record_id,
                     action="field.confidence_changed",
                     before_value={"version": rec.version, "confidence": rec.confidence.value if rec.confidence else None},
                     after_value={"version": new.version, "confidence": new.confidence.value if new.confidence else None,
                                  "failed_checks": sorted(set(failed or []))})

    _keep_exceptions(session, case_id, out, accounting_exceptions(out.results),
                     _raised_before(session, case_id, ExceptionType.ACCOUNTING_CHECK_FAILED, ""),
                     sum(1 for r in out.results if r.status == CheckStatus.PASS),
                     "the accounting check no longer fails on the current values")
    return out
