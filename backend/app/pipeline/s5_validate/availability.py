"""
Marks missing fields critical/non-critical, applies rule-based Not applicable, and marks placeholders Pending
(design §4.6, §9.2, principle 4: never invent).

- Expected records: every catalogue field once (reporting basis Not applicable); a per-basis, per-period field
  (financials) once per reporting basis and period end the case's financial records show, so a gap in one
  statement line is seen against the periods the others have. Reported-only fields (shown beside a metric) and
  per-segment fields (segments unknown in advance) are not expected.
- Not applicable is decided by a rule, never by the LLM:
  * the field's `na_rule` in catalogue/fields.yaml, evaluated with a fixed operator set (`==`, `!=`, `in`) on
    resolved values; no eval. A rule whose input is not resolved (missing, pending or in conflict) cannot be
    decided, so the field stays missing and the note says why;
  * a period the offer document presents on a standalone basis only (s4_extract/period_basis.py: "the restated
    financial information for Fiscal 2024 is presented on a standalone basis") has no consolidated figures: Not
    applicable on the consolidated basis, cited to that page. The converse is not a rule: a period presented on a
    consolidated basis still has standalone statements somewhere (Tonbo's are on the company website), so its
    standalone figures are Not available, not Not applicable.
- Missing: Not available critical when the field is critical on the primary reporting basis (consolidated when
  the case has consolidated figures, else standalone), otherwise Not available non-critical. Optional statement
  lines (catalogue `optional`) are recorded as not reported, with no exception. A period missing on the
  non-primary basis as a whole (standalone statements not in the RHP) gives one Low exception for the period, not
  one per field.
- Derived (catalogue `derived: {metric, from, when, or_adds_up}`): a field the documents do not print (per basis and
  period for a financial field, once for an issue field such as the QIB portion), whose derived metric's inputs
  (`from`) are all available for that basis and period and whose `when` rule (same fixed operators) holds, is Not
  available non-critical with no exception: the calculations use the derived metric (s6_calculate,
  printed|metric.<derived>), cited to its inputs. The field itself is never filled in. A `from` entry may list
  alternatives (`shares|amount`), and one its own rule sets Not applicable needs no value. `or_adds_up` is the
  other ground for the condition: a printed total equal to its printed parts alone (total equity that is share
  capital and other equity shows no non-controlling interest, so the owners' profit is the profit).
- Pending: a field the documents print as a placeholder (₹[●], filled in at the prospectus or allotment), given by
  the extractors, is Pending with the citation of the placeholder.
- Exceptions (§9.2): Missing field, Critical and blocking for a critical field, else Low. When a value later
  arrives (the resolver writes a new version), the open Missing field exception is resolved by the system with
  the record version as its rationale.
- Never overwrites a value or a reviewer's record; writes a record only when its availability or note changes
  (append-only, a new version of the same record_id).

Inputs:   latest Extracted Field Records (after s5_validate/resolver.py) + catalogue/fields.yaml + basis statements
          (period_basis) + placeholders reported by the extractors
Outputs:  Extracted Field Records with availability Not applicable, Not available critical/non-critical or
          Pending; Missing field exceptions; audit events
Tests:    tests/test_availability.py: OFS-only issue → fresh issue fields Not applicable
Design:   docs/design.md §4.6, §9.2
Status:   done (see docs/file-ownership.md)
"""

import re
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.audit_chain import append_event
from app.models.base import utcnow
from app.models.enums import (
    Availability,
    ExceptionStatus,
    ExceptionType,
    PeriodType,
    ReportingBasis,
    Severity,
    ValidationStatus,
)
from app.models.exception import ExceptionRecord
from app.models.extracted_field import ExtractedField
from app.pipeline.s4_extract.period_basis import BasisStatement
from app.pipeline.s5_validate.normalise import Period
from app.pipeline.s5_validate.resolver import HUMAN, latest_fields

ACTOR = "system:s5_validate"
CODE_VERSION = "availability.2"
DERIVED_NOTE = "not printed"
CATALOGUE = Path(__file__).resolve().parents[2] / "catalogue"
C, S, NA = ReportingBasis.CONSOLIDATED, ReportingBasis.STANDALONE, ReportingBasis.NOT_APPLICABLE
_RULE = re.compile(r"^\s*(?P<field>[a-z_]+(?:\.[a-z0-9_]+)+)\s*(?P<op>==|!=|in)\s*(?P<rhs>.+?)\s*$")


# --- catalogue and rules ------------------------------------------------------------------------------------
@dataclass(frozen=True)
class FieldDef:
    key: str
    critical: bool
    per_basis: bool = False
    per_period: bool = False
    na_rule: str | None = None
    optional: bool = False
    expected: bool = True              # reported-only and per-segment fields are not expected
    stock: bool = False                # a balance sheet line: its periods are "as at" dates
    derived: tuple[str, tuple[str, ...], str | None] | None = None   # (metric, inputs, when rule) if not printed
    adds_up: tuple[str, tuple[str, ...]] | None = None   # (total, parts): also derived where the total is its parts


def load_catalogue(path: Path | None = None, row_labels: Path | None = None) -> list[FieldDef]:
    data = yaml.safe_load((path or CATALOGUE / "fields.yaml").read_text(encoding="utf-8"))
    rows = yaml.safe_load((row_labels or CATALOGUE / "row_labels.yaml").read_text(encoding="utf-8"))
    stock = {k for k, v in rows["fields"].items()
             if "balance_sheet" in (v["statement"] if isinstance(v["statement"], list) else [v["statement"]])
             or v.get("stock")}
    out = []
    for f in data["fields"]:
        if f.get("na_rule"):
            parse_rule(f["na_rule"])                   # a bad rule fails at load, not mid-case
        derived = adds_up = None
        if d := f.get("derived"):
            if not (isinstance(d.get("metric"), str) and d.get("from")
                    and set(d) <= {"metric", "from", "when", "or_adds_up"}):
                raise ValueError(f"{f['key']}: derived needs metric and from (and optionally when and or_adds_up)")
            if d.get("when"):
                parse_rule(d["when"])
            derived = (d["metric"], tuple(d["from"]), d.get("when"))
            if a := d.get("or_adds_up"):
                adds_up = (a["total"], tuple(a["parts"]))
        out.append(FieldDef(f["key"], bool(f.get("critical", True)), bool(f.get("per_basis")),
                            bool(f.get("per_period")), f.get("na_rule"), bool(f.get("optional")),
                            not (f.get("reported_only") or f.get("per_segment")), f["key"] in stock, derived,
                            adds_up))
    return out


@dataclass(frozen=True)
class Rule:
    text: str
    field: str
    op: str
    values: tuple[str, ...]


def parse_rule(text: str) -> Rule:
    """`<field> == <literal>`, `<field> != <literal>` or `<field> in [<literal>, ...]`; anything else is refused."""
    m = _RULE.match(text)
    if not m:
        raise ValueError(f"na_rule not understood (fixed operators ==, !=, in): {text!r}")
    rhs = m.group("rhs").strip()
    if m.group("op") == "in":
        if not (rhs.startswith("[") and rhs.endswith("]")):
            raise ValueError(f"na_rule 'in' needs a [list]: {text!r}")
        values = tuple(v.strip().strip("'\"") for v in rhs[1:-1].split(",") if v.strip())
    else:
        values = (rhs.strip("'\""),)
    if not values or any(not re.fullmatch(r"[\w.+-]+", v) for v in values):
        raise ValueError(f"na_rule literals must be plain words or numbers: {text!r}")
    return Rule(text, m.group("field"), m.group("op"), values)


def _same(value: Any, literal: str) -> bool:
    if isinstance(value, Decimal):
        try:
            return value == Decimal(literal)
        except InvalidOperation:
            return False
    return str(value).strip().casefold() == literal.casefold()


def evaluate_rule(rule: Rule, resolved: Mapping[str, Any]) -> tuple[bool | None, str]:
    """(True/False, reason), or (None, reason) when the rule's input is not resolved."""
    if rule.field not in resolved:
        return None, f"cannot decide {rule.text!r}: {rule.field} is not resolved"
    value = resolved[rule.field]
    hit = any(_same(value, v) for v in rule.values)
    result = hit if rule.op in ("==", "in") else not hit
    return result, f"Not applicable by rule: {rule.text}"


# --- planning (pure) ----------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Placeholder:
    """A field printed as a placeholder (₹[●]): Pending until the later document fills it."""
    field_name: str
    reason: str
    document_id: Any = None
    page_index: int | None = None
    page_label: str | None = None
    section: str | None = None
    bbox: list | None = None


@dataclass(frozen=True)
class Mark:
    """One availability record to write."""
    field_name: str
    basis: ReportingBasis
    period: Period | None
    availability: Availability
    note: str
    critical: bool
    source: dict | None = None                         # citation for Not applicable / Pending
    exception: bool = True


@dataclass
class Plan:
    marks: list[Mark] = field(default_factory=list)
    period_gaps: list[tuple[ReportingBasis, Period, list[str]]] = field(default_factory=list)


def _period(rec: Any) -> Period | None:
    if rec.period_end is None:
        return None
    return Period(rec.period_type, rec.period_start, rec.period_end, rec.period_months, rec.period_label)


def primary_basis(records: Iterable[Any]) -> ReportingBasis:
    bases = {r.reporting_basis for r in records if r.reporting_basis != NA}
    return C if C in bases or not bases else S


def _derived_from(f: FieldDef, by_key: Mapping[str, FieldDef], available: Mapping[str, Any],
                  printed: set[tuple]) -> list[str]:
    """The printed fields a single-valued field is derived from, or [] when one is missing. An entry may list
    alternatives (`shares|amount`), and one its own rule sets Not applicable needs no value."""
    used = []
    for entry in f.derived[1]:
        keys = entry.split("|")
        if found := next((k for k in keys if (k, NA, None) in printed), None):
            used.append(found)
        elif not any(k in by_key and by_key[k].na_rule and evaluate_rule(parse_rule(by_key[k].na_rule), available)[0]
                     for k in keys):
            return []
    return used


def plan(records: list[Any], catalogue: list[FieldDef], *, basis_statements: Iterable[BasisStatement] = (),
         placeholders: Iterable[Placeholder] = (), basis_document_id: Any = None) -> Plan:
    """What availability records the case needs, from the latest records. Pure: no database."""
    out = Plan()
    have = {(r.field_name, r.reporting_basis, r.period_end) for r in records}
    values = {(r.field_name, r.reporting_basis, r.period_end): r.value for r in records
              if r.availability == Availability.AVAILABLE and r.validation_status != ValidationStatus.CONFLICT
              and r.value is not None}
    printed = set(values)
    available = {r.field_name: r.value for r in records
                 if r.availability == Availability.AVAILABLE and r.reporting_basis == NA
                 and r.validation_status != ValidationStatus.CONFLICT and r.value is not None}
    pending = {p.field_name: p for p in placeholders}
    by_key = {f.key: f for f in catalogue}

    # periods per basis and kind, from the financial records the case has
    fin = [r for r in records if (f := by_key.get(r.field_name)) and f.per_basis and f.per_period and r.period_end]
    primary = primary_basis(fin)
    ends: dict[ReportingBasis, set[date]] = defaultdict(set)
    flows: dict[date, Period] = {}
    stocks: dict[date, Period] = {}
    for r in fin:
        if r.availability == Availability.AVAILABLE:
            ends[r.reporting_basis].add(r.period_end)
        p = _period(r)
        (stocks if p.type == PeriodType.AS_ON else flows)[p.end] = p
    all_ends = set().union(*ends.values()) if ends else set()
    standalone_only = {s.period_end: s for s in basis_statements if s.basis == S}

    for f in catalogue:
        if not f.expected:
            continue
        if not (f.per_basis and f.per_period):
            if (f.key, NA, None) in have:
                continue
            if f.key in pending:
                p = pending[f.key]
                out.marks.append(Mark(f.key, NA, None, Availability.PENDING, p.reason, f.critical,
                                      {"document_id": p.document_id, "page_index": p.page_index,
                                       "page_label": p.page_label, "section": p.section, "bbox": p.bbox}))
                continue
            why = "not found in the documents of the case"
            if f.na_rule:
                decided, reason = evaluate_rule(parse_rule(f.na_rule), available)
                if decided:
                    out.marks.append(Mark(f.key, NA, None, Availability.NOT_APPLICABLE, reason, f.critical,
                                          exception=False))
                    continue
                if decided is None:
                    why = f"not found; {reason}"
            if f.derived and (inputs := _derived_from(f, by_key, available, printed)):
                metric, _, when = f.derived
                if not when or evaluate_rule(parse_rule(when), available)[0]:
                    cond = f" ({when})" if when else ""
                    out.marks.append(Mark(f.key, NA, None, Availability.NOT_AVAILABLE_NON_CRITICAL,
                                          f"{DERIVED_NOTE}; derived by {metric} from {', '.join(inputs)}{cond}",
                                          False, exception=False))
                    continue
            if f.optional:
                out.marks.append(Mark(f.key, NA, None, Availability.NOT_AVAILABLE_NON_CRITICAL,
                                      f"{why} (optional)", False, exception=False))
                continue
            out.marks.append(_missing(f, NA, None, f.critical, why))
            continue
        for basis in (C, S):
            if not ends.get(basis) and basis != primary:
                continue                                                # no figures on this basis at all
            for end in sorted(all_ends):
                if (f.key, basis, end) in have:
                    continue
                period = (stocks if f.stock else flows).get(end) or flows.get(end) or stocks.get(end)
                stmt = standalone_only.get(end)
                if stmt is not None and basis == C and end not in ends.get(C, set()):
                    src = {"document_id": basis_document_id, "page_index": stmt.page_index, "page_label": None,
                           "section": None, "bbox": None}
                    out.marks.append(Mark(f.key, basis, period, Availability.NOT_APPLICABLE,
                                          f"Not applicable by rule: the offer document presents {period.label} on a "
                                          f"{stmt.basis.value.lower()} basis only (\"{stmt.quote}\")", f.critical,
                                          src, exception=False))
                    continue
                critical = f.critical and basis == primary
                whole_period_absent = end not in ends.get(basis, set())
                if whole_period_absent:
                    note = (f"no {basis.value.lower()} figures for {period.label} in the documents; the appraisal "
                            f"uses the {primary.value.lower()} basis")
                    out.marks.append(Mark(f.key, basis, period, Availability.NOT_AVAILABLE_NON_CRITICAL, note,
                                          False, exception=False))
                    continue
                if f.optional:
                    out.marks.append(Mark(f.key, basis, period, Availability.NOT_AVAILABLE_NON_CRITICAL,
                                          "not reported in the statement (optional line; checks take it as nil)",
                                          False, exception=False))
                    continue
                if f.derived and all((k, basis, end) in printed for k in f.derived[1]):
                    metric, inputs, when = f.derived
                    cond = f" ({when})" if when and evaluate_rule(parse_rule(when), available)[0] else ""
                    if when and not cond and f.adds_up:
                        total, parts = f.adds_up
                        got = [values.get((k, basis, end)) for k in (total, *parts)]
                        if None not in got and got[0] == sum(got[1:], Decimal(0)):
                            cond = f" ({total} is {' + '.join(parts)}: no other holders)"
                    if cond or not when:
                        out.marks.append(Mark(f.key, basis, period, Availability.NOT_AVAILABLE_NON_CRITICAL,
                                              f"{DERIVED_NOTE} for {period.label}; derived by {metric} from "
                                              f"{', '.join(inputs)}{cond}", False, exception=False))
                        continue
                out.marks.append(_missing(f, basis, period, critical,
                                          f"not found for {period.label} ({basis.value.lower()})"))
    gaps: dict[tuple, list[str]] = defaultdict(list)
    for m in out.marks:
        if m.period is not None and m.availability == Availability.NOT_AVAILABLE_NON_CRITICAL and not m.exception \
                and m.note.startswith("no "):
            gaps[(m.basis, m.period.end)].append(m.field_name)
    for (basis, end), keys in sorted(gaps.items(), key=lambda kv: (kv[0][0].value, kv[0][1])):
        out.period_gaps.append((basis, flows.get(end) or stocks[end], keys))
    return out


def _resolve(session: Session, case_id: Any, exc: ExceptionRecord, action: str, records: list[Any], rationale: str,
             out: "AvailabilitySummary") -> None:
    closed = ExceptionRecord(
        record_id=exc.record_id, version=exc.version + 1, case_id=case_id, type=exc.type, severity=exc.severity,
        blocking=exc.blocking, clear_before_final=exc.clear_before_final, linked_records=exc.linked_records,
        description=exc.description, status=ExceptionStatus.RESOLVED,
        resolution={"action": action, "records": [{"record_id": str(r.record_id), "version": r.version}
                                                  for r in records]},
        rationale=rationale, resolved_by=ACTOR, resolved_at=utcnow(), created_by=ACTOR)
    session.add(closed)
    session.flush()
    out.closed.append(closed)
    append_event(session, actor=ACTOR, case_id=case_id, record_type="exception", record_id=exc.record_id,
                 action="exception.resolved", before_value={"status": exc.status.value},
                 after_value={"status": closed.status.value, "rationale": closed.rationale})


def _missing(f: FieldDef, basis: ReportingBasis, period: Period | None, critical: bool, note: str) -> Mark:
    return Mark(f.key, basis, period,
                Availability.NOT_AVAILABLE_CRITICAL if critical else Availability.NOT_AVAILABLE_NON_CRITICAL,
                note, critical)


# --- persistence --------------------------------------------------------------------------------------------
@dataclass
class AvailabilitySummary:
    written: list[ExtractedField] = field(default_factory=list)
    exceptions: list[ExceptionRecord] = field(default_factory=list)
    closed: list[ExceptionRecord] = field(default_factory=list)
    unchanged: int = 0


def _latest_exceptions(session: Session, case_id: Any) -> list[ExceptionRecord]:
    latest = (select(ExceptionRecord.record_id, func.max(ExceptionRecord.version).label("v"))
              .where(ExceptionRecord.case_id == case_id).group_by(ExceptionRecord.record_id).subquery())
    return list(session.scalars(select(ExceptionRecord).join(
        latest, (ExceptionRecord.record_id == latest.c.record_id) & (ExceptionRecord.version == latest.c.v))))


def _key(r: Any) -> tuple:
    return r.field_name, r.reporting_basis, r.period_end


def mark_availability(session: Session, case_id: Any, *, basis_statements: Iterable[BasisStatement] = (),
                      basis_document_id: Any = None, placeholders: Iterable[Placeholder] = (),
                      catalogue: list[FieldDef] | None = None) -> AvailabilitySummary:
    """Write the availability records and Missing field exceptions the case needs; close the ones a value now
    answers. Run after the resolver. The caller commits."""
    catalogue = catalogue or load_catalogue()
    out = AvailabilitySummary()
    records = latest_fields(session, case_id)
    exceptions = _latest_exceptions(session, case_id)
    by_record = {str(r.record_id): r for r in records}

    # a value arrived: close its open Missing field exception
    for exc in exceptions:
        if exc.type != ExceptionType.MISSING_FIELD or exc.status != ExceptionStatus.OPEN:
            continue
        linked = [by_record.get(str(link.get("record_id"))) for link in exc.linked_records
                  if link.get("record_type") == "field"]
        if linked and all(r is not None and r.availability == Availability.AVAILABLE for r in linked):
            _resolve(session, case_id, exc, "value_extracted", linked, "The value is now extracted: " + ", ".join(
                f"{r.field_name} version {r.version}" for r in linked), out)

    # write what the plan says, where it differs from the latest record
    present = [r for r in records if r.availability == Availability.AVAILABLE]
    the_plan = plan(present, catalogue, basis_statements=basis_statements, placeholders=placeholders,
                    basis_document_id=basis_document_id)
    latest_by_key = {_key(r): r for r in records}
    open_missing = {str(link.get("record_id")) for e in exceptions
                    if e.type == ExceptionType.MISSING_FIELD and e.status == ExceptionStatus.OPEN
                    for link in e.linked_records if link.get("record_type") == "field"}
    written: dict[tuple, ExtractedField] = {}
    for m in the_plan.marks:
        key = (m.field_name, m.basis, m.period.end if m.period else None)
        prev = latest_by_key.get(key)
        if prev is not None and (prev.validation_status in HUMAN or prev.availability == Availability.AVAILABLE):
            continue
        if prev is not None and prev.availability == m.availability and (prev.note or "") == m.note:
            out.unchanged += 1
            rec = prev
        else:
            rec = ExtractedField(case_id=case_id, field_name=m.field_name, reporting_basis=m.basis,
                                 availability=m.availability, note=m.note, created_by=ACTOR,
                                 validation_status=ValidationStatus.AUTO_VALIDATED
                                 if m.availability == Availability.NOT_APPLICABLE else ValidationStatus.EXTRACTED)
            if prev is not None:
                rec.record_id, rec.version = prev.record_id, prev.version + 1
            if m.period is not None:
                rec.period_type, rec.period_start, rec.period_end = m.period.type, m.period.start, m.period.end
                rec.period_months, rec.period_label = m.period.months, m.period.label
            if m.source:
                rec.source_document_id, rec.page_index = m.source.get("document_id"), m.source.get("page_index")
                rec.page_label, rec.section, rec.bbox = (m.source.get("page_label"), m.source.get("section"),
                                                         m.source.get("bbox"))
            session.add(rec)
            session.flush()
            out.written.append(rec)
            append_event(session, actor=ACTOR, case_id=case_id, record_type="field", record_id=rec.record_id,
                         action="field.availability",
                         before_value={"version": prev.version, "availability": prev.availability.value}
                         if prev else None,
                         after_value={"field": m.field_name, "basis": m.basis.value,
                                      "period": m.period.label if m.period else None, "version": rec.version,
                                      "availability": m.availability.value, "note": m.note,
                                      "code_version": CODE_VERSION})
        written[key] = rec
        if m.exception and m.availability != Availability.NOT_APPLICABLE \
                and str(rec.record_id) not in open_missing:
            exc = ExceptionRecord(
                case_id=case_id, type=ExceptionType.MISSING_FIELD,
                severity=Severity.CRITICAL if m.critical else Severity.LOW, blocking=m.critical,
                linked_records=[{"record_type": "field", "record_id": str(rec.record_id), "version": rec.version}],
                description=f"{m.field_name}{' ' + m.period.label if m.period else ''}"
                            f"{' (' + m.basis.value.lower() + ')' if m.basis != NA else ''}: "
                            f"{m.availability.value.lower()}; {m.note}",
                created_by=ACTOR)
            session.add(exc)
            session.flush()
            open_missing.add(str(rec.record_id))
            out.exceptions.append(exc)
            append_event(session, actor=ACTOR, case_id=case_id, record_type="exception", record_id=exc.record_id,
                         action="exception.raised",
                         after_value={"type": exc.type.value, "severity": exc.severity.value, "field": m.field_name})

    # derived since it was raised: the field's own Missing field exception is resolved, citing the record
    for exc in exceptions:
        if exc.type != ExceptionType.MISSING_FIELD or exc.status != ExceptionStatus.OPEN \
                or len(exc.linked_records) != 1 or exc.record_id in {c.record_id for c in out.closed}:
            continue
        rid = str(exc.linked_records[0].get("record_id"))
        rec = next((r for r in written.values() if str(r.record_id) == rid), None)
        if rec is not None and (rec.note or "").startswith(DERIVED_NOTE):
            _resolve(session, case_id, exc, "derived", [rec], f"{rec.field_name} version {rec.version}: {rec.note}",
                     out)

    # a whole period missing on the non-primary basis: one Low exception for the period
    for basis, period, keys in the_plan.period_gaps:
        recs = [written[(k, basis, period.end)] for k in keys if (k, basis, period.end) in written]
        if not recs or any(str(r.record_id) in open_missing for r in recs):
            continue
        exc = ExceptionRecord(
            case_id=case_id, type=ExceptionType.MISSING_FIELD, severity=Severity.LOW, blocking=False,
            linked_records=[{"record_type": "field", "record_id": str(r.record_id), "version": r.version}
                            for r in recs],
            description=f"No {basis.value.lower()} figures for {period.label} in the documents of the case "
                        f"({len(recs)} fields); the appraisal uses the other basis",
            created_by=ACTOR)
        session.add(exc)
        session.flush()
        open_missing.update(str(r.record_id) for r in recs)
        out.exceptions.append(exc)
        append_event(session, actor=ACTOR, case_id=case_id, record_type="exception", record_id=exc.record_id,
                     action="exception.raised",
                     after_value={"type": exc.type.value, "severity": exc.severity.value, "period": period.label,
                                  "basis": basis.value, "fields": len(recs)})
    return out
