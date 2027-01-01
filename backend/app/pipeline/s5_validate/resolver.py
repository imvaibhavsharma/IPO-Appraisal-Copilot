"""
Resolves each field from its candidates by the source hierarchy; raises a Conflict beyond tolerance (design §4.6, §9.1).

- Group: one Extracted Field Record per field, reporting basis and period. Every candidate in the group is
  considered; none is dropped without a recorded reason.
- Left out, never deleted, and listed on the record (`left_out`: candidate, kind, reason) and in the audit event:
  a candidate from a document another document of the case replaces (`replaces_id`), a DRHP's once the case has
  the RHP (the later version of the same offer document; kept for the DRHP-to-RHP changes view, design §4.1), a
  document dated after the appraisal as-of date (point-in-time), anything from a previous IC note, working
  or template (`never_a_fact_source`), and a bank figure read for another industry or group than the case's
  current one (`other_scope`: the reviewer picked a different bank industry category; the scope is the
  candidate's `industry: <name>` or `group: <name>` header item, compared with bank.industry_category and
  issuer.group after case and spacing).
- Rank: the field's override list in catalogue/source_hierarchy.yaml (keys match the field exactly or as a glob),
  else the default order. A document type not named there ranks as its family (`document_families`: an addendum
  or DRHP as the RHP, a price band ad or rating rationale as an official filing); a known type the field's list
  does not name ranks after every named one. Loading the file fails if a name is not a document type or a
  document type is covered by none of the order, the families and never_a_fact_source. Rank 1 is the top source.
- Agreement: every remaining candidate must agree with the top-ranked one. Numbers agree within half the coarser
  printed precision (4,690.80 in ₹ million is ±₹5,000); text after case and spacing; lists as sets of items;
  dates exactly; ratings on agency, grade, term and, where both print one, outlook. Agreement resolves to the
  top-ranked candidate (ties:
  newer document, then lower page), logged as a system audit event.
- A scan and its text-layer copy (approved 14 Dec 2026): two candidates of a list of table rows, one read by OCR
  and one from a text layer, from two documents of the same type and the same printed date, whose rows carry the
  same figures (every numeric column, so the same totals; same issuer: both are filed in this case). The text
  copy is used without a reviewer; every text-only difference (an OCR name or category misread) is logged as
  Info on the record's note and its audit event (`info`), never a conflict. A figure difference, another date,
  no date, a missing row or two text copies stay a Conflict.
- Disagreement: the record is a Conflict (no value, no source, confidence Low). The top-ranked candidate is
  suggested (`suggested_candidate_id`) for the reviewer to confirm with one click and a reason; it is never used
  until then. A Conflicting value exception lists every candidate with its rank and citation: High and blocking
  when the field is critical or the largest relative gap from the suggested value exceeds
  `conflict_materiality.relative_gap` (0.5%; values that are not numbers count as material), otherwise Medium and
  not blocking. Every one must be resolved before outputs leave Draft (`clear_before_final`). Calculations given
  the record (`field_values`) see conflict=True and mark every dependent metric Conflict in input (Unsupported),
  and rules that read it give Manual review.
- Validation basis (§9.3, before accounting checks): two_methods (confidence High, Auto-validated), else
  two_documents (Medium-High, Auto-validated), else two_pages: the same document printing the figure twice, a
  consistency check only (Medium, Extracted); one reading: no basis (Medium, Extracted). Low in conflict.
  s5_validate/confidence.py lowers the band when a covering check fails; that lowering (LOWERED in the note) is
  not a change of the resolver's outcome, so a re-run neither undoes it nor writes a new version.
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
    DocumentType,
    ExceptionStatus,
    ExceptionType,
    ExtractionMethod,
    ReportingBasis,
    Severity,
    ValidationBasis,
    ValidationStatus,
)
from app.models.exception import ExceptionRecord
from app.models.extracted_field import ExtractedField
from app.models.field_candidate import FieldCandidate
from app.pipeline.s5_validate.normalise import Period, parse_number

ACTOR = "system:s5_validate"
CODE_VERSION = "resolver.2"
CATALOGUE = Path(__file__).resolve().parents[2] / "catalogue"
HIERARCHY_PATH = CATALOGUE / "source_hierarchy.yaml"
HUMAN = {ValidationStatus.REVIEWER_CONFIRMED, ValidationStatus.OVERRIDDEN, ValidationStatus.REVIEWER_ENTERED}
CONFLICT_NOTE = "Sources disagree beyond tolerance; a reviewer must pick a value"
# Among agreeing readings of one page, the record cites the text layer's reading first (its box is the printed
# word itself); a vision reading backs it as the second method.
METHOD_ORDER = {ExtractionMethod.TEXT: 0, ExtractionMethod.PARSER: 1, ExtractionMethod.OCR: 2, ExtractionMethod.VISION: 3}
BASIS_BANDS = {ValidationBasis.TWO_METHODS: (Confidence.HIGH, ValidationStatus.AUTO_VALIDATED),
               ValidationBasis.TWO_DOCUMENTS: (Confidence.MEDIUM_HIGH, ValidationStatus.AUTO_VALIDATED),
               ValidationBasis.TWO_PAGES: (Confidence.MEDIUM, ValidationStatus.EXTRACTED),
               None: (Confidence.MEDIUM, ValidationStatus.EXTRACTED)}


class HierarchyError(ValueError):
    """catalogue/source_hierarchy.yaml names an unknown document type or leaves one uncovered."""


# --- hierarchy ----------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Hierarchy:
    default_order: tuple[str, ...]
    never: frozenset[str]
    overrides: dict[str, tuple[str, ...]]
    families: dict[str, str] = field(default_factory=dict)
    relative_gap: Decimal = Decimal("0.005")

    def order(self, field_name: str) -> tuple[str, ...]:
        hits = [k for k in self.overrides if field_name == k or fnmatch.fnmatchcase(field_name, k)]
        return self.overrides[max(hits, key=len)] if hits else self.default_order

    def rank(self, field_name: str, doc_type: str) -> int:
        """1 for the top source; a type the order does not name ranks as its family, else after every named one."""
        if doc_type not in self.default_order and doc_type not in self.families and doc_type not in self.never:
            raise HierarchyError(f"document type {doc_type!r} is not in the source hierarchy")
        order = self.order(field_name)
        for t in (doc_type, self.families.get(doc_type)):
            if t in order:
                return order.index(t) + 1
        return len(order) + 1


def load_hierarchy(path: Path = HIERARCHY_PATH) -> Hierarchy:
    """Load and check the hierarchy: every name a document type, every document type covered."""
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    known = {t.value for t in DocumentType}
    order = tuple(data["default_order"])
    never = frozenset(data.get("never_a_fact_source") or ())
    families = dict(data.get("document_families") or {})
    overrides = {k: tuple(v) for k, v in (data.get("field_overrides") or {}).items()}
    named = [*order, *never, *families, *families.values(), *(t for v in overrides.values() for t in v),
             *(t for pair in data.get("compare_pairs") or () for t in pair)]
    if unknown := sorted(set(named) - known):
        raise HierarchyError(f"{path.name}: not document types: {unknown}")
    if bad := sorted(t for t, fam in families.items() if fam not in order):
        raise HierarchyError(f"{path.name}: families must map into default_order: {bad}")
    if uncovered := sorted(known - set(order) - set(families) - never):
        raise HierarchyError(f"{path.name}: document types with no rank: {uncovered}")
    gap = Decimal(str((data.get("conflict_materiality") or {}).get("relative_gap", "0.005")))
    return Hierarchy(order, never, overrides, families, gap)


def load_critical(path: Path | None = None) -> dict[str, bool]:
    data = yaml.safe_load((path or CATALOGUE / "fields.yaml").read_text(encoding="utf-8"))
    return {f["key"]: bool(f.get("critical", True)) for f in data["fields"]}


def is_critical(field_name: str, critical: dict[str, bool]) -> bool:
    """A field not in the catalogue counts as critical (the safer reading); per-segment keys use their parent."""
    if field_name in critical:
        return critical[field_name]
    parent = next((k for k in critical if field_name.startswith(k + ".")), None)
    return critical[parent] if parent else True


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
    scope: tuple[str, str] | None = None        # ("industry" | "group", name) a bank figure was read for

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
    left_out: list[tuple[Cand, str, str]] = field(default_factory=list)     # (candidate, kind, reason)
    status: ValidationStatus = ValidationStatus.EXTRACTED
    confidence: Confidence = Confidence.MEDIUM
    note: str | None = None
    basis_of_validation: ValidationBasis | None = None
    suggested: Cand | None = None                          # a Conflict's top-ranked candidate, for the reviewer
    relative_gap: Decimal | None = None                    # a Conflict's largest gap from the suggested value
    info: str | None = None                                # Info, not a conflict: e.g. OCR name differences

    def material(self, critical: bool, threshold: Decimal) -> bool:
        return critical or self.relative_gap is None or self.relative_gap > threshold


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
    s = re.sub(r"(?<=[^\W\d])\.(?!\d)|\((?=[^\W\d])|(?<=[^\W\d])\)", " ", str(s))      # "Babulal D. Mehta", "Mimani (HUF)"
    s = re.sub(r"\s+", " ", s).strip().rstrip(".").casefold()
    return re.sub(r"\bpvt\b\.?(?=\s*(?:ltd|limited)\b)", "private", re.sub(r"\bltd\b\.?", "limited", s))


_AGENCIES = {"crisil": "crisil", "care": "care", "icra": "icra", "india ratings": "ind", "ind": "ind", "acuit": "acuite",
             "brickwork": "bwr", "bwr": "bwr", "infomerics": "ivr", "ivr": "ivr"}


def _agency(name: Any) -> str:
    """A rating agency however it is named: "CRISIL" and "CRISIL Ratings Limited" are one."""
    s = _text(name or "").lstrip("[")
    return next((key for start, key in _AGENCIES.items() if s.startswith(start)), s)


def _rating_key(e: Any) -> str:
    return json.dumps([_agency(e.get("agency")), str(e.get("grade", "")).upper(), e.get("term")]) \
        if isinstance(e, dict) else _text(e)


def _outlook(e: Any) -> str:
    return _text(e.get("outlook") or "") if isinstance(e, dict) else ""


def _same_ratings(x: list, y: list) -> bool:
    """The same ratings in both readings. An outlook only one of them prints ("CARE BBB" beside "CARE BBB; Stable") is
    no disagreement; two outlooks that differ are."""
    x, y = (sorted(v, key=lambda e: (_rating_key(e), _outlook(e))) for v in (x, y))
    return len(x) == len(y) and all(_rating_key(a) == _rating_key(b) and (_outlook(a) == _outlook(b) or not _outlook(a)
                                                                          or not _outlook(b)) for a, b in zip(x, y, strict=True))


def _outlooks_missing(c: Cand) -> int:
    return sum(isinstance(e, dict) and "agency" in e and not e.get("outlook") for e in c.value) \
        if isinstance(c.value, list) else 0


_POSITION = frozenset({"page_index", "bbox"})       # where a row is printed, not what it says


def _row_key(e: Any) -> str:
    """A table row (anchor allocation, listed peer) as compared across readings: every printed column, text
    normalised; never its position on the page."""
    if not isinstance(e, dict):
        return _text(e)
    return json.dumps({k: _text(v) if isinstance(v, str) else str(v) for k, v in sorted(e.items())
                       if k not in _POSITION}, sort_keys=True)


def _figure(v: Any) -> Decimal | None:
    if isinstance(v, Decimal | int) and not isinstance(v, bool):
        return Decimal(v)
    if isinstance(v, str) and re.fullmatch(r"-?[\d,]+(?:\.\d+)?", v.strip()):
        return Decimal(v.strip().replace(",", ""))
    return None


def _figures_of(row: Any) -> tuple:
    """A row's printed figures (every numeric column), for matching a scan's row to its text-layer row."""
    return tuple(sorted((k, str(_figure(v))) for k, v in row.items() if k not in _POSITION and _figure(v) is not None))


def _text_of(row: Any) -> dict:
    return {k: v for k, v in row.items() if k not in _POSITION and _figure(v) is None}


def _scan_twin(live: list[Cand]) -> tuple[Cand, str] | None:
    """The text-layer candidate and an Info note, when the two candidates are a scan and a text-layer copy of the
    same document whose rows differ only in text; None otherwise (the disagreement stays a Conflict)."""
    if len(live) != 2:
        return None
    scans = [c for c in live if c.method == ExtractionMethod.OCR]
    texts = [c for c in live if c.method != ExtractionMethod.OCR]
    if len(scans) != 1 or len(texts) != 1:
        return None
    scan, text = scans[0], texts[0]
    if (scan.doc_type != text.doc_type or scan.document_id == text.document_id or text.document_date is None
            or scan.document_date != text.document_date):
        return None
    rows_s, rows_t = scan.value, text.value
    if not (isinstance(rows_s, list) and isinstance(rows_t, list) and rows_s and len(rows_s) == len(rows_t)
            and all(isinstance(e, dict) for e in rows_s + rows_t)):
        return None
    if sorted(map(_figures_of, rows_s)) != sorted(map(_figures_of, rows_t)):
        return None                                        # a figure differs: never decided here
    texts_t = {json.dumps(_text_of(e), sort_keys=True, default=str) for e in rows_t}
    misread = [e for e in rows_s if json.dumps(_text_of(e), sort_keys=True, default=str) not in texts_t]
    shown = "; ".join(", ".join(f"{k} {v!r}" for k, v in sorted(_text_of(e).items())) for e in misread)
    note = (f"Info: a scan and its text-layer copy of the same {text.doc_type} dated {text.document_date.isoformat()}"
            f" carry the same figures ({len(rows_t)} rows); the text-layer copy is used ({text.file_name})"
            + (f"; OCR text differences in {len(misread)} row(s) of {scan.file_name}: {shown}" if misread else ""))
    return text, note


def agree(a: Cand, b: Cand) -> bool:
    x, y = a.value, b.value
    if isinstance(x, Decimal) and isinstance(y, Decimal):
        return abs(x - y) <= max(_precision(a), _precision(b)) / 2
    if isinstance(x, list) and isinstance(y, list):
        if any(isinstance(e, dict) and "agency" in e for e in x + y):
            return _same_ratings(x, y)
        if any(isinstance(e, dict) for e in x + y):
            return sorted(map(_row_key, x)) == sorted(map(_row_key, y))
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


def _gap(top: Cand, others: Iterable[Cand]) -> Decimal | None:
    """Largest relative gap from the top value; None when the values are not all numbers (not measurable)."""
    gaps = []
    for c in others:
        if not isinstance(top.value, Decimal) or not isinstance(c.value, Decimal):
            return None
        if top.value == 0:
            if c.value != 0:
                return None
            continue
        gaps.append(abs(c.value - top.value) / abs(top.value))
    return max(gaps, default=Decimal(0))


def _validation_basis(live: list[Cand]) -> ValidationBasis | None:
    if len({c.method for c in live}) > 1:
        return ValidationBasis.TWO_METHODS
    if len({c.document_id for c in live}) > 1:
        return ValidationBasis.TWO_DOCUMENTS
    if len({c.page_index for c in live}) > 1:
        return ValidationBasis.TWO_PAGES
    return None


def resolve_group(cands: list[Cand], hierarchy: Hierarchy, *, replaced: frozenset = frozenset(),
                  case_doc_types: frozenset = frozenset(), as_of: date | None = None,
                  scopes: dict[str, str] | None = None, excluded: dict[Any, str] | None = None) -> Resolution:
    """One field, basis and period. Never picks between candidates that disagree. scopes: the case's current
    industry category and group by dimension; a bank figure read for another one is left out. excluded: documents
    whose readings are left out, with why (a post-decision or unapproved snapshot, s5_validate/snapshots.py)."""
    first = cands[0]
    live: list[Cand] = []
    left_out: list[tuple[Cand, str, str]] = []
    later_offer = case_doc_types & {"rhp", "rhp_addendum"}
    for c in cands:
        if c.doc_type in hierarchy.never:
            left_out.append((c, "never_a_source", f"{c.doc_type} is never a source for facts"))
        elif c.scope and scopes and c.scope[0] in scopes and _text(c.scope[1]) != _text(scopes[c.scope[0]]):
            left_out.append((c, "other_scope", f"read for {c.scope[0]} {c.scope[1]!r}; the case's {c.scope[0]} "
                                               f"is now {scopes[c.scope[0]]!r}"))
        elif c.document_id in replaced:
            left_out.append((c, "replaced", "superseded: a later version of this document is in the case"))
        elif c.doc_type == "drhp" and later_offer:
            left_out.append((c, "superseded_by_rhp", "superseded: the RHP replaces the DRHP"))
        elif excluded and c.document_id in excluded:
            left_out.append((c, "excluded_snapshot", excluded[c.document_id]))
        elif as_of is not None and c.document_date is not None and c.document_date > as_of:
            left_out.append((c, "after_as_of", f"published {c.document_date.isoformat()}, after the appraisal as-of"))
        else:
            live.append(c)
    ranks = {c.id: hierarchy.rank(c.field_name, c.doc_type) for c in cands}
    live.sort(key=lambda c: (ranks[c.id], -(c.document_date or date.min).toordinal(), _outlooks_missing(c), c.page_index or 0,
                             METHOD_ORDER.get(c.method, 9), str(c.id)))
    res = Resolution(first.field_name, first.basis, first.period, False, None, live, ranks, left_out)
    if not live:
        res.note = "no usable candidate: " + "; ".join(f"{_show(c)}: {why}" for c, _, why in left_out)
        return res
    top = live[0]
    twin = None if all(agree(top, c) for c in live[1:]) else _scan_twin(live)
    if twin is not None:
        top, res.info = twin
    elif not all(agree(top, c) for c in live[1:]):
        res.conflict, res.status, res.confidence = True, ValidationStatus.CONFLICT, Confidence.LOW
        res.suggested, res.relative_gap = top, _gap(top, live[1:])
        res.note = (f"{CONFLICT_NOTE}; suggested: the top-ranked reading, to confirm: "
                    + "; ".join(f"rank {ranks[c.id]}: {_show(c)}" for c in live))
        return res
    res.chosen = top
    res.basis_of_validation = _validation_basis(live)
    res.confidence, res.status = BASIS_BANDS[res.basis_of_validation]
    notes = []
    if len(live) > 1:
        how = res.basis_of_validation.value.replace("_", " ") if res.basis_of_validation else "on one page, one method"
        notes.append(f"{len(live)} readings agree ({how}); "
                     f"top-ranked source used (rank {ranks[top.id]})")
    if res.info:
        notes = [res.info]
    if left_out:
        notes.append("left out: " + "; ".join(f"{_show(c)}: {why}" for c, _, why in left_out))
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
                          d.document_date if d else None, fc.page_index, fc.page_label, fc.section,
                          _scope(fc.table_header_path)))
    return cands, {fc.id: fc for fc in rows}, list(by_id.values())


_SCOPES = {"bank.industry_category": "industry", "issuer.group": "group"}


def _scope(path: Any) -> tuple[str, str] | None:
    for item in path or ():
        dim, sep, name = str(item).partition(": ")
        if sep and dim in _SCOPES.values() and name:
            return dim, name
    return None


def _current_scopes(session: Session, case_id: Any) -> dict[str, str]:
    """The case's bank industry category and group as resolved now (a reviewer's pick included)."""
    return {_SCOPES[f.field_name]: f.value for f in latest_fields(session, case_id)
            if f.field_name in _SCOPES and f.availability == Availability.AVAILABLE and isinstance(f.value, str)}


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


def _left_out_json(r: Resolution) -> list[dict] | None:
    return [{"candidate_id": str(c.id), "kind": kind, "reason": why} for c, kind, why in r.left_out] or None


LOWERED = "Low: accounting check failed"           # confidence.py's mark on a band it lowered


def split_lowered(note: str | None) -> tuple[bool, str | None]:
    """(lowered by an accounting check, the rest of the note)."""
    if not note or not note.startswith(LOWERED):
        return False, note or None
    _, _, rest = note.partition(" | ")
    return True, rest or None


def _same(rec: ExtractedField, r: Resolution) -> bool:
    lowered, note = split_lowered(rec.note)                # the confidence stage's lowering is not a change here
    confidence = r.confidence if lowered and rec.confidence == Confidence.LOW else rec.confidence
    return (rec.validation_status == r.status and rec.chosen_candidate_id == (r.chosen.id if r.chosen else None)
            and confidence == r.confidence and note == r.note
            and rec.validation_basis == r.basis_of_validation
            and rec.suggested_candidate_id == (r.suggested.id if r.suggested else None)
            and (rec.left_out or None) == _left_out_json(r))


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


def _resolve_all(session: Session, case_id: Any, hierarchy: Hierarchy) -> tuple[list[Resolution], dict]:
    case = session.get(Case, case_id)
    cands, rows, docs = load_candidates(session, case_id)
    replaced = frozenset(d.replaces_id for d in docs if d.replaces_id is not None)
    as_of = case.appraisal_as_of.date() if case is not None and case.appraisal_as_of else None
    from app.pipeline.s5_validate.snapshots import excluded_documents

    return resolve(cands, hierarchy, replaced=replaced, case_doc_types=frozenset(d.doc_type.value for d in docs),
                   as_of=as_of, scopes=_current_scopes(session, case_id),
                   excluded=excluded_documents(session, case_id)), rows


def resolutions(session: Session, case_id: Any, *, hierarchy: Hierarchy | None = None) -> list[Resolution]:
    """Every field group of the case resolved in memory exactly as resolve_case does, written nowhere: what the
    documents say, before any reviewer action (s1_ingest/version_diff.py reads the left-out readings)."""
    return _resolve_all(session, case_id, hierarchy or load_hierarchy())[0]


def resolve_case(session: Session, case_id: Any, *, hierarchy: Hierarchy | None = None) -> ResolveSummary:
    """Resolve every field of the case that has candidates; write what changed. The caller commits."""
    hierarchy = hierarchy or load_hierarchy()
    critical = load_critical()
    out = ResolveSummary()
    resolved, rows = _resolve_all(session, case_id, hierarchy)
    for r in resolved:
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
                             confidence=r.confidence, note=r.note, validation_basis=r.basis_of_validation,
                             suggested_candidate_id=r.suggested.id if r.suggested else None,
                             left_out=_left_out_json(r), created_by=ACTOR)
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
                                  "suggested_candidate_id": str(r.suggested.id) if r.suggested else None,
                                  "validation_basis": r.basis_of_validation.value if r.basis_of_validation else None,
                                  "candidates": [{"id": str(c.id), "rank": r.ranks[c.id], "doc_type": c.doc_type,
                                                  "page_index": c.page_index, "value": _json(c.value)} for c in r.live],
                                  "left_out": _left_out_json(r),
                                  **({"info": r.info} if r.info else {}),
                                  "code_version": CODE_VERSION})
        if r.conflict:
            out.conflicts += 1
            if not _open_conflict(session, case_id, rec.record_id):
                crit = is_critical(r.field_name, critical)
                material = r.material(crit, hierarchy.relative_gap)
                gap = "not measurable" if r.relative_gap is None else f"{(r.relative_gap * 100):.2f}%"
                exc = ExceptionRecord(
                    case_id=case_id, type=ExceptionType.CONFLICTING_VALUE,
                    severity=Severity.HIGH if material else Severity.MEDIUM, blocking=material,
                    clear_before_final=True,
                    description=f"{r.field_name}{' ' + r.period.label if r.period else ''}: {r.note} "
                                f"(largest gap {gap}; {'critical field' if crit else 'not critical'})",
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
                                          "blocking": exc.blocking, "clear_before_final": True,
                                          "field": r.field_name, "record_id": str(rec.record_id)})
    return out


# --- for calculations and rules -----------------------------------------------------------------------------
def latest_fields(session: Session, case_id: Any) -> list[ExtractedField]:
    """The latest version of every Extracted Field Record of the case."""
    latest = (select(ExtractedField.record_id, func.max(ExtractedField.version).label("v"))
              .where(ExtractedField.case_id == case_id).group_by(ExtractedField.record_id).subquery())
    return list(session.scalars(select(ExtractedField).join(
        latest, (ExtractedField.record_id == latest.c.record_id) & (ExtractedField.version == latest.c.v))))


_DATE_KEYS = ("rating_date", "as_on", "date")


def _engine_value(value: Any) -> Any:
    """Stored JSON back into engine types: a rating entry's ISO dates become dates, its rating_date the `date` the
    policy evaluator ages the rating from."""
    if not isinstance(value, list) or not all(isinstance(x, dict) for x in value):
        return value
    out = []
    for e in value:
        e = dict(e)
        for k in _DATE_KEYS:
            if isinstance(e.get(k), str):
                e[k] = date.fromisoformat(e[k])
        if "rating_date" in e:
            e.setdefault("date", e["rating_date"])
        out.append(e)
    return out


def field_values(records: Iterable[ExtractedField]) -> list:
    """Engine inputs: a Conflict is passed on as conflict=True (dependents become Conflict in input, never a
    value picked), Not applicable as not_applicable, missing or pending as no value. A period Not applicable on a
    basis (not presented on it: Tonbo FY24 consolidated) is left out, so the engine sees the period only on the
    basis that presents it and reports growth across bases as Non-comparable period, never as a zero input."""
    from app.pipeline.s6_calculate.engine import Value

    out = []
    for rec in records:
        if rec.availability == Availability.NOT_APPLICABLE and rec.period_label and \
                rec.reporting_basis != ReportingBasis.NOT_APPLICABLE:
            continue
        out.append(Value(rec.field_name, None if rec.validation_status == ValidationStatus.CONFLICT else
                         _engine_value(rec.value),
                         basis=rec.reporting_basis, period=_period(rec),
                         not_applicable=rec.availability == Availability.NOT_APPLICABLE,
                         conflict=rec.validation_status == ValidationStatus.CONFLICT,
                         ref=(str(rec.record_id), rec.version)))
    return out


__all__ = ["Cand", "Hierarchy", "HierarchyError", "Resolution", "ResolveSummary", "agree", "field_values",
           "latest_fields", "load_hierarchy", "resolve", "resolve_case", "resolve_group"]
