"""
Resolves each field from its candidates by the source hierarchy; raises a Conflict beyond tolerance (design §4.6, §9.1).

- Group: one Extracted Field Record per field, reporting basis and period. Every candidate in the group is
  considered; none is dropped without a recorded reason.
- Left out, with the reason kept on the record and in the audit event: a candidate from a document another
  document of the case replaces (`replaces_id`), a DRHP's once the case has the RHP (the later version of the same
  offer document), a document dated after the appraisal as-of time (point-in-time), and anything from a
  previous IC note or working (`never_a_fact_source`).
- Rank: the field's override list in catalogue/source_hierarchy.yaml (keys match the field exactly, by glob, or
  as a prefix: `issue.price_band` covers `issue.price_band_lower`), else the default order. A document type not
  named there ranks as its family (an addendum or DRHP as the RHP, a price band ad or rating rationale as an
  official filing), else after every named source. Rank 1 is the top source.
- Agreement: every remaining candidate must agree with the top-ranked one. Numbers agree within half the coarser
  printed precision (4,690.80 in ₹ million is ±₹5,000); text after case and spacing; lists as sets of items;
  dates exactly; ratings on agency, grade, outlook and term. Agreement resolves to the top-ranked candidate (ties:
  newer document, then lower page), logged as a system audit event.
- Disagreement: the record is a Conflict (no value, no source, confidence Low) with a blocking High Conflicting
  value exception listing every candidate with its citation. The resolver never picks; a reviewer does, through
  the field's select_candidate correction. Calculations given the record (`field_values`) see conflict=True and
  mark every dependent metric Conflict in input (Unsupported), and rules that read it give Manual review.
- Validation status: Auto-validated when two independent readings agree (two methods, two documents or two
  printings on different pages), else Extracted. Confidence (§9.3, before accounting checks): High when two
  methods agree on the top-ranked source, Low in conflict, else Medium; s5_validate/confidence.py lowers it
  when a covering check fails.
- Append-only and idempotent: a changed outcome is a new version of the same record_id; the same outcome writes
  nothing. A record a reviewer confirmed, overrode or entered is never replaced by the system.

Inputs:   Field Candidates of a case + their Documents + catalogue/source_hierarchy.yaml
Outputs:  Extracted Field Records, Conflicting value exceptions, audit events; field_values() for calculations
Tests:    tests/test_resolver.py: never silently picks; dependents Unsupported
Design:   docs/design.md §4.6, §9.1, §9.2, §9.3
Status:   done (see docs/file-ownership.md)
"""

import fnmatch
import json
import re
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.audit_chain import append_event
from app.core.errors import NormalisationError
from app.models.case import Case
from app.models.document import CaseDocument, Document
from app.models.enums import (
    Availability,
    Confidence,
    ExceptionStatus,
    ExceptionType,
    ExtractionMethod,
    ReportingBasis,
    Severity,
    ValidationStatus,
)
from app.models.exception import ExceptionRecord
from app.models.extracted_field import ExtractedField
from app.models.field_candidate import FieldCandidate
from app.pipeline.s5_validate.normalise import Period, parse_number

ACTOR = "system:s5_validate"
CODE_VERSION = "resolver.1"
HIERARCHY_PATH = Path(__file__).resolve().parents[2] / "catalogue" / "source_hierarchy.yaml"
HUMAN = {ValidationStatus.REVIEWER_CONFIRMED, ValidationStatus.OVERRIDDEN, ValidationStatus.REVIEWER_ENTERED}
FAMILY = {"rhp_addendum": "rhp", "drhp": "rhp", "price_band_ad_en": "official_filing",
          "price_band_ad_hi": "official_filing", "rating_rationale": "official_filing"}
CONFLICT_NOTE = "Sources disagree beyond tolerance; a reviewer must pick a value"


# --- hierarchy ----------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Hierarchy:
    default_order: tuple[str, ...]
    never: frozenset[str]
    overrides: dict[str, tuple[str, ...]]

    def order(self, field_name: str) -> tuple[str, ...]:
        hits = [k for k in self.overrides
                if field_name == k or fnmatch.fnmatchcase(field_name, k) or field_name.startswith(k + "_")]
        return self.overrides[max(hits, key=len)] if hits else self.default_order

    def rank(self, field_name: str, doc_type: str) -> int:
        """1 for the top source; a type the order does not name ranks as its family, else after every named one."""
        order = self.order(field_name)
        for t in (doc_type, FAMILY.get(doc_type)):
            if t in order:
                return order.index(t) + 1
        return len(order) + 1


def load_hierarchy(path: Path = HIERARCHY_PATH) -> Hierarchy:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return Hierarchy(tuple(data["default_order"]), frozenset(data.get("never_a_fact_source") or ()),
                     {k: tuple(v) for k, v in (data.get("field_overrides") or {}).items()})


# --- candidates ---------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Cand:
    """What the resolver needs to know about one Field Candidate and its document."""
    id: Any
    field_name: str
    basis: ReportingBasis
    period: Period | None
    value: Any
    raw_text: str | None
    method: ExtractionMethod
    doc_type: str
    document_id: Any
    file_name: str = ""
    document_date: date | None = None
    page_index: int | None = None
    page_label: str | None = None
    section: str | None = None

    def cite(self) -> str:
        page = f"printed page {self.page_label} (PDF page index {self.page_index})" if self.page_label else \
            f"PDF page index {self.page_index}"
        return f"{self.file_name or self.doc_type}, {page}{', ' + self.section if self.section else ''}"


@dataclass
class Resolution:
    field_name: str
    basis: ReportingBasis
    period: Period | None
    conflict: bool
    chosen: Cand | None
    live: list[Cand]                                         # in rank order
    ranks: dict[Any, int]
    left_out: list[tuple[Cand, str]] = field(default_factory=list)
    status: ValidationStatus = ValidationStatus.EXTRACTED
    confidence: Confidence = Confidence.MEDIUM
    note: str | None = None


def _precision(c: Cand) -> Decimal:
    """The value of one step in the last printed digit, in the value's base unit (0 when not known)."""
    if not isinstance(c.value, Decimal) or not c.raw_text:
        return Decimal(0)
    try:
        printed = parse_number(c.raw_text).value
    except NormalisationError:
        return Decimal(0)
    if not printed:
        return Decimal(0)
    return abs(Decimal(1).scaleb(printed.as_tuple().exponent) * (c.value / printed))


def _text(s: Any) -> str:
    s = re.sub(r"\s+", " ", str(s)).strip().rstrip(".").casefold()
    return re.sub(r"\bltd\b\.?", "limited", s)


def _rating_key(entries: Any) -> Any:
    if not isinstance(entries, list):
        return _text(entries)
    return sorted(json.dumps([_text(e.get("agency", "")), str(e.get("grade", "")).upper(), _text(e.get("outlook") or ""),
                              e.get("term")]) if isinstance(e, dict) else _text(e) for e in entries)


def agree(a: Cand, b: Cand) -> bool:
    x, y = a.value, b.value
    if isinstance(x, Decimal) and isinstance(y, Decimal):
        return abs(x - y) <= max(_precision(a), _precision(b)) / 2
    if isinstance(x, list) and isinstance(y, list):
        if any(isinstance(e, dict) for e in x + y):
            return _rating_key(x) == _rating_key(y)
        return {_text(e) for e in x} == {_text(e) for e in y}
    if isinstance(x, date) and isinstance(y, date):
        return x == y
    if isinstance(x, str) and isinstance(y, str):
        return _text(x) == _text(y)
    return False


def _show(c: Cand) -> str:
    v = c.value
    if isinstance(v, list):
        v = ", ".join(e.get("text", str(e)) if isinstance(e, dict) else str(e) for e in v)
    shown = f"{c.raw_text!r}" if c.raw_text and len(c.raw_text) <= 60 and not isinstance(c.value, list) else str(v)
    return f"{shown} ({c.cite()})"


def resolve_group(cands: list[Cand], hierarchy: Hierarchy, *, replaced: frozenset = frozenset(),
                  case_doc_types: frozenset = frozenset(), as_of: date | None = None) -> Resolution:
    """One field, basis and period. Never picks between candidates that disagree."""
    first = cands[0]
    live: list[Cand] = []
    left_out: list[tuple[Cand, str]] = []
    later_offer = case_doc_types & {"rhp", "rhp_addendum"}
    for c in cands:
        if c.doc_type in hierarchy.never:
            left_out.append((c, f"{c.doc_type} is never a source for facts"))
        elif c.document_id in replaced:
            left_out.append((c, "superseded: a later version of this document is in the case"))
        elif c.doc_type == "drhp" and later_offer:
            left_out.append((c, "superseded: the RHP replaces the DRHP"))
        elif as_of is not None and c.document_date is not None and c.document_date > as_of:
            left_out.append((c, f"published {c.document_date.isoformat()}, after the appraisal as-of"))
        else:
            live.append(c)
    ranks = {c.id: hierarchy.rank(c.field_name, c.doc_type) for c in cands}
    live.sort(key=lambda c: (ranks[c.id], -(c.document_date or date.min).toordinal(), c.page_index or 0, str(c.id)))
    res = Resolution(first.field_name, first.basis, first.period, False, None, live, ranks, left_out)
    if not live:
        res.note = "no usable candidate: " + "; ".join(f"{_show(c)}: {why}" for c, why in left_out)
        return res
    top = live[0]
    if not all(agree(top, c) for c in live[1:]):
        res.conflict, res.status, res.confidence = True, ValidationStatus.CONFLICT, Confidence.LOW
        res.note = f"{CONFLICT_NOTE}: " + "; ".join(f"rank {ranks[c.id]}: {_show(c)}" for c in live)
        return res
    res.chosen = top
    readings = {(c.method, c.document_id, c.page_index) for c in live}
    independent = len(readings) > 1
    two_methods = len({c.method for c in live if ranks[c.id] == ranks[top.id]}) > 1
    res.status = ValidationStatus.AUTO_VALIDATED if independent else ValidationStatus.EXTRACTED
    res.confidence = Confidence.HIGH if two_methods else Confidence.MEDIUM
    notes = []
    if len(live) > 1:
        notes.append(f"{len(live)} readings agree; top-ranked source used (rank {ranks[top.id]})")
    if left_out:
        notes.append("left out: " + "; ".join(f"{_show(c)}: {why}" for c, why in left_out))
    res.note = "; ".join(notes) or None
    return res


def _group_key(c: Cand) -> tuple:
    p = c.period
    return c.field_name, c.basis, p.label if p else None, p.end if p else None


def resolve(cands: Iterable[Cand], hierarchy: Hierarchy | None = None, **kw: Any) -> list[Resolution]:
    hierarchy = hierarchy or load_hierarchy()
    groups: dict[tuple, list[Cand]] = defaultdict(list)
    for c in cands:
        groups[_group_key(c)].append(c)
    return [resolve_group(g, hierarchy, **kw) for _, g in sorted(groups.items(), key=lambda kv: str(kv[0]))]


# --- persistence --------------------------------------------------------------------------------------------
def _period(fc: Any) -> Period | None:
    if fc.period_end is None:
        return None
    return Period(fc.period_type, fc.period_start, fc.period_end, fc.period_months, fc.period_label)


def load_candidates(session: Session, case_id: Any) -> tuple[list[Cand], dict[Any, FieldCandidate], list[Document]]:
    docs = list(session.scalars(select(Document).join(CaseDocument, CaseDocument.document_id == Document.id)
                                .where(CaseDocument.case_id == case_id)))
    rows = session.scalars(select(FieldCandidate).where(FieldCandidate.case_id == case_id)).all()
    by_id = {d.id: d for d in docs}
    for fc in rows:                                           # a candidate's document is always cited
        if fc.source_document_id not in by_id and fc.source_document_id is not None:
            d = session.get(Document, fc.source_document_id)
            by_id[d.id] = d
    cands = []
    for fc in rows:
        d = by_id.get(fc.source_document_id)
        cands.append(Cand(fc.id, fc.field_name, fc.reporting_basis, _period(fc), fc.value, fc.raw_text, fc.method,
                          d.doc_type.value if d else "unknown", fc.source_document_id, d.file_name if d else "",
                          d.document_date if d else None, fc.page_index, fc.page_label, fc.section))
    return cands, {fc.id: fc for fc in rows}, list(by_id.values())


@dataclass
class ResolveSummary:
    written: list[ExtractedField] = field(default_factory=list)
    exceptions: list[ExceptionRecord] = field(default_factory=list)
    unchanged: int = 0
    kept_reviewer: int = 0
    conflicts: int = 0


def _latest(session: Session, case_id: Any, r: Resolution) -> ExtractedField | None:
    q = select(ExtractedField).where(ExtractedField.case_id == case_id, ExtractedField.field_name == r.field_name,
                                     ExtractedField.reporting_basis == r.basis)
    q = q.where(ExtractedField.period_label == r.period.label, ExtractedField.period_end == r.period.end) if r.period \
        else q.where(ExtractedField.period_label.is_(None))
    return session.scalars(q.order_by(ExtractedField.version.desc()).limit(1)).first()


def _same(rec: ExtractedField, r: Resolution) -> bool:
    return (rec.validation_status == r.status and rec.chosen_candidate_id == (r.chosen.id if r.chosen else None)
            and rec.confidence == r.confidence and (rec.note or None) == r.note)


def _open_conflict(session: Session, case_id: Any, record_id: Any) -> bool:
    latest = (select(ExceptionRecord.record_id, func.max(ExceptionRecord.version).label("v"))
              .where(ExceptionRecord.case_id == case_id, ExceptionRecord.type == ExceptionType.CONFLICTING_VALUE)
              .group_by(ExceptionRecord.record_id).subquery())
    rows = session.scalars(select(ExceptionRecord).join(latest, (ExceptionRecord.record_id == latest.c.record_id)
                                                        & (ExceptionRecord.version == latest.c.v))).all()
    return any(e.status == ExceptionStatus.OPEN and any(str(link.get("record_id")) == str(record_id)
                                                         for link in e.linked_records) for e in rows)


def _json(v: Any) -> Any:
    if isinstance(v, (Decimal, date)):
        return v.isoformat() if isinstance(v, date) else str(v)
    return v


def resolve_case(session: Session, case_id: Any, *, hierarchy: Hierarchy | None = None) -> ResolveSummary:
    """Resolve every field of the case that has candidates; write what changed. The caller commits."""
    hierarchy = hierarchy or load_hierarchy()
    case = session.get(Case, case_id)
    cands, rows, docs = load_candidates(session, case_id)
    replaced = frozenset(d.replaces_id for d in docs if d.replaces_id is not None)
    as_of = case.appraisal_as_of.date() if case is not None and case.appraisal_as_of else None
    out = ResolveSummary()
    for r in resolve(cands, hierarchy, replaced=replaced, case_doc_types=frozenset(d.doc_type.value for d in docs),
                     as_of=as_of):
        if not r.live:
            continue                                      # availability.py marks the field missing
        prev = _latest(session, case_id, r)
        if prev is not None and prev.validation_status in HUMAN:
            out.kept_reviewer += 1
            continue
        if prev is not None and _same(prev, r):
            out.unchanged += 1
            continue
        rec = ExtractedField(case_id=case_id, field_name=r.field_name, reporting_basis=r.basis,
                             availability=Availability.AVAILABLE, validation_status=r.status,
                             confidence=r.confidence, note=r.note, created_by=ACTOR)
        if prev is not None:
            rec.record_id, rec.version = prev.record_id, prev.version + 1
        if r.period is not None:
            rec.period_type, rec.period_start, rec.period_end = r.period.type, r.period.start, r.period.end
            rec.period_months, rec.period_label = r.period.months, r.period.label
        if r.chosen is not None:
            fc = rows[r.chosen.id]
            rec.value = fc.value
            rec.unit, rec.unit_as_printed, rec.chosen_candidate_id = fc.base_unit, fc.unit_as_printed, fc.id
            rec.source_document_id, rec.page_index, rec.page_label = fc.source_document_id, fc.page_index, fc.page_label
            rec.section, rec.bbox = fc.section, fc.bbox
        session.add(rec)
        session.flush()
        out.written.append(rec)
        append_event(session, actor=ACTOR, case_id=case_id, record_type="field", record_id=rec.record_id,
                     action="field.conflict" if r.conflict else "field.resolved",
                     before_value={"version": prev.version, "value": _json(prev.value),
                                   "validation_status": prev.validation_status.value} if prev else None,
                     after_value={"field": r.field_name, "basis": r.basis.value,
                                  "period": r.period.label if r.period else None, "version": rec.version,
                                  "value": _json(rec.value), "validation_status": r.status.value,
                                  "confidence": r.confidence.value,
                                  "chosen_candidate_id": str(r.chosen.id) if r.chosen else None,
                                  "candidates": [{"id": str(c.id), "rank": r.ranks[c.id], "doc_type": c.doc_type,
                                                  "page_index": c.page_index, "value": _json(c.value)} for c in r.live],
                                  "left_out": [{"id": str(c.id), "reason": why} for c, why in r.left_out],
                                  "code_version": CODE_VERSION})
        if r.conflict:
            out.conflicts += 1
            if not _open_conflict(session, case_id, rec.record_id):
                exc = ExceptionRecord(
                    case_id=case_id, type=ExceptionType.CONFLICTING_VALUE, severity=Severity.HIGH, blocking=True,
                    description=f"{r.field_name}{' ' + r.period.label if r.period else ''}: {r.note}",
                    linked_records=[{"record_type": "field", "record_id": str(rec.record_id), "version": rec.version},
                                    *[{"record_type": "field_candidate", "record_id": str(c.id), "version": None}
                                      for c in r.live]],
                    created_by=ACTOR)
                session.add(exc)
                session.flush()
                out.exceptions.append(exc)
                append_event(session, actor=ACTOR, case_id=case_id, record_type="exception",
                             record_id=exc.record_id, action="exception.raised",
                             after_value={"type": exc.type.value, "severity": exc.severity.value,
                                          "field": r.field_name, "record_id": str(rec.record_id)})
    return out


# --- for calculations and rules -----------------------------------------------------------------------------
def latest_fields(session: Session, case_id: Any) -> list[ExtractedField]:
    """The latest version of every Extracted Field Record of the case."""
    latest = (select(ExtractedField.record_id, func.max(ExtractedField.version).label("v"))
              .where(ExtractedField.case_id == case_id).group_by(ExtractedField.record_id).subquery())
    return list(session.scalars(select(ExtractedField).join(
        latest, (ExtractedField.record_id == latest.c.record_id) & (ExtractedField.version == latest.c.v))))


def field_values(records: Iterable[ExtractedField]) -> list:
    """Engine inputs: a Conflict is passed on as conflict=True (dependents become Conflict in input, never a
    value picked), Not applicable as not_applicable, missing or pending as no value."""
    from app.pipeline.s6_calculate.engine import Value

    out = []
    for rec in records:
        out.append(Value(rec.field_name, None if rec.validation_status == ValidationStatus.CONFLICT else rec.value,
                         basis=rec.reporting_basis, period=_period(rec),
                         not_applicable=rec.availability == Availability.NOT_APPLICABLE,
                         conflict=rec.validation_status == ValidationStatus.CONFLICT,
                         ref=(str(rec.record_id), rec.version)))
    return out


__all__ = ["Cand", "Hierarchy", "Resolution", "ResolveSummary", "agree", "field_values",
           "latest_fields", "load_hierarchy", "resolve", "resolve_case", "resolve_group"]
