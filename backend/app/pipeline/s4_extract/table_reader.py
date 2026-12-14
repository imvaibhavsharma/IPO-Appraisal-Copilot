"""
Method A: maps parsed table cells to catalogue fields by row label and column header (design §4.4).

- Statement: each table is a balance sheet, P&L, cash flow or other financial information (accounting ratios,
  non-GAAP reconciliations, capitalisation statement) by its title (the text printed above it), else by its marker
  rows (catalogue/row_labels.yaml), matched like row labels. A field is read only from a table of its own
  statement, so the cash flow's "Finance costs" adjustment is never the P&L line. A table of no known statement
  gives nothing. A caller may read only some statements from a section (MD&A gives only other financial
  information, never a second P&L).
- Row: the printed label (catalogue/row_labels.yaml), matched exactly or followed by a bracket. Leading dashes and
  case are ignored; a prefix never matches across words ("Total equity" is not "Total equity and liabilities").
- Column: the period from the column's header path ("For the year ended March 31, 2026" and "Fiscal ended March 31,
  2026" are FY26; "For the period ended June 30, 2026" is a stub counted from the fiscal year start; "As at ..." is an
  as-on date), and the reporting basis from s4_extract/period_basis.py (the header's own word, else the document's
  statements). A bare year is a fiscal year only under a printed "Fiscal" banner: the banner's column and the bare
  years beside it must run in consecutive years ("2026 | Fiscal 2025 | 2024"), else the column has no period.
  A stock line (a balance sheet line, or a line row_labels.yaml marks stock) in an "as at and for the year" or a
  fiscal column is read as at the period's end.
- Value: parsed from the printed string into Decimal; currency through the table's unit note into ₹. Per-share
  values stay in ₹ per share.
- Never a guess. A cell that is not one number (two values run together where a column rule was missed), a column
  whose period or basis is unknown, or a currency table with no unit note gives a ReadIssue (a Low confidence
  exception later), not a candidate. NA cells give nothing; a dash is nil (zero), as printed.
- A field matched twice in one column gives two candidates; the resolver raises the conflict.
- The LLM is not involved. Candidates carry page index, cell box, row groups and column header as the header path.

Inputs:   parsed Tables (s2_parse/tables.py), basis statements (period_basis), field types (catalogue/fields.yaml)
Outputs:  TableCandidate and ReadIssue lists; store_candidates writes Field Candidates (method Parser),
          once each (dedupe key), with the page's printed label and section, and audits the read
Tests:    tests/test_table_reader.py: synthetic tables; Tonbo RHP restated figures match the gold set with boxes
Design:   docs/design.md §4.4, §4.5
Status:   done (see docs/file-ownership.md)
"""

import hashlib
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.audit_chain import append_event
from app.core.errors import NormalisationError
from app.models.document import Document
from app.models.enums import ExtractionMethod, PeriodType, ReportingBasis
from app.models.field_candidate import FieldCandidate
from app.models.page import Page
from app.pipeline.s2_parse.tables import Table, find_unit
from app.pipeline.s4_extract.period_basis import BasisStatement, column_bases
from app.pipeline.s5_validate.normalise import NumberKind, Period, parse_number, parse_period, unit_multiplier

CODE_VERSION = "table_reader.1"
ACTOR = "system:s4_extract"
_CATALOGUE = Path(__file__).resolve().parents[2] / "catalogue"
_BASE_UNIT = {"currency": "INR", "per_share": "INR_per_share"}
_SPACES = re.compile(r"\s+")


@dataclass(frozen=True)
class TableCandidate:
    field_name: str
    value: Decimal
    raw_text: str
    unit_as_printed: str | None
    base_unit: str
    period: Period
    basis: ReportingBasis
    page_index: int
    bbox: tuple[float, float, float, float] | None
    header_path: tuple[str, ...]           # row groups, row label, column header
    basis_source: str                      # header | document | header+document
    basis_pages: tuple[int, ...] = ()
    notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class ReadIssue:
    field_name: str
    page_index: int
    bbox: tuple[float, float, float, float] | None
    raw_text: str | None
    reason: str


@dataclass
class ReadResult:
    candidates: list[TableCandidate] = field(default_factory=list)
    issues: list[ReadIssue] = field(default_factory=list)

    def extend(self, other: "ReadResult") -> None:
        self.candidates += other.candidates
        self.issues += other.issues


def normalise_label(label: str) -> str:
    """Lower case, no leading dash, single spaces, none around a slash: "Profit / (Loss) for the period / year"
    reads as "profit/(loss) for the period/year"."""
    text = _SPACES.sub(" ", label.lstrip("-–— ").strip().lower())
    return re.sub(r"\s*/\s*", "/", text)


@dataclass(frozen=True)
class RowLabels:
    labels: dict[str, list[str]]                       # field -> normalised printed labels
    statement_of: dict[str, tuple[str, ...]]           # field -> the statements that print it
    titles: dict[str, list[str]]                       # statement -> title phrases
    markers: dict[str, list[str]]                      # statement -> marker row labels
    suffixes: tuple[str, ...] = ("(",)                 # what may follow a label: a bracket, "of face value ..."
    stocks: frozenset[str] = frozenset()               # fields read as at a date: balance sheet or marked stock


def _statements(f: dict) -> tuple[str, ...]:
    """A field's `statement`: one name, or a list when issuers print the line in more than one place."""
    s = f["statement"]
    return tuple(s) if isinstance(s, list) else (s,)


def load_row_labels(path: Path | None = None) -> RowLabels:
    data = yaml.safe_load((path or _CATALOGUE / "row_labels.yaml").read_text(encoding="utf-8"))
    fields = data["fields"]
    return RowLabels({k: [normalise_label(x) for x in f["labels"]] for k, f in fields.items()},
                     {k: _statements(f) for k, f in fields.items()},
                     {k: [x.lower() for x in s["titles"]] for k, s in data["statements"].items()},
                     {k: [normalise_label(x) for x in s["markers"]] for k, s in data["statements"].items()},
                     tuple(normalise_label(x) for x in data.get("suffixes", ["("])),
                     frozenset(k for k, f in fields.items() if "balance_sheet" in _statements(f) or f.get("stock")))


def table_statement(table: Table, row_labels: RowLabels, only: Iterable[str] | None = None) -> str | None:
    """The table's statement, among `only` if given: by the title above the table, else by its marker rows; None
    if neither or if either names more than one."""
    allowed = set(row_labels.titles) if only is None else set(only)
    title = _SPACES.sub(" ", table.text_above.lower())
    found = {k for k, phrases in row_labels.titles.items() if k in allowed and any(p in title for p in phrases)}
    if not found:
        found = {k for k, markers in row_labels.markers.items() if k in allowed
                 and any(match_field(r.label, {k: markers}, row_labels.suffixes) for r in table.rows)}
    return found.pop() if len(found) == 1 else None


def load_field_types(path: Path | None = None) -> dict[str, str]:
    data = yaml.safe_load((path or _CATALOGUE / "fields.yaml").read_text(encoding="utf-8"))
    return {f["key"]: f["type"] for f in data["fields"]}


def match_field(label: str, labels: dict[str, list[str]], suffixes: Iterable[str] = ("(",)) -> str | None:
    """The field a printed row label carries, or None. Two fields matching is a catalogue error."""
    text = normalise_label(label)
    suffixes = tuple(suffixes)
    hits = {key for key, options in labels.items()
            for opt in options if text == opt or (text.startswith(opt) and text[len(opt):].lstrip().startswith(suffixes))}
    if len(hits) > 1:
        raise ValueError(f"row label {label!r} matches several fields: {sorted(hits)}")
    return hits.pop() if hits else None


_MONTHS = "january|february|march|april|may|june|july|august|september|october|november|december"
_DATE = rf"(?:{_MONTHS})\s+\d{{1,2}},?\s+\d{{4}}|\d{{1,2}}\s+(?:{_MONTHS}),?\s+\d{{4}}"
_PERIOD_PHRASES = [                                   # (pattern, how the match becomes a parse_period input)
    (re.compile(rf"\b(three|six|nine|twelve|\d{{1,2}})[- ]months?(?: period)? ended,? ({_DATE})"),
     lambda m: (f"{m.group(1)} months ended {m.group(2)}", None)),
    (re.compile(rf"\b(?:(?:financial |fiscal )?year|fiscal) ended,? ({_DATE})"),
     lambda m: (f"year ended {m.group(1)}", None)),
    (re.compile(rf"\bperiod ended,? ({_DATE})"), lambda m: (m.group(1), "flow")),
    (re.compile(rf"\bas (?:at|on),? ({_DATE})"), lambda m: (f"as at {m.group(1)}", None)),
    (re.compile(r"\b(?:fiscal|fy) ?(\d{4}|\d{2})\b"), lambda m: (f"fy{m.group(1)}", None)),
]


def column_period(header: Iterable[str], fy_end_month: int = 3) -> Period | None:
    """The period a column header names, or None when it names none or more than one. The phrase is searched
    for, so a basis word above it ("Consolidated") or a stray word beside it does not get in the way; a period
    ended on a date with no length printed is counted from the fiscal year start."""
    low = _SPACES.sub(" ", " ".join(header)).lower()
    found: dict[str, Period] = {}
    for pattern, to_input in _PERIOD_PHRASES:
        matches = list(pattern.finditer(low))
        rest = "".join(low[a:b] for a, b in zip([0, *[m.end() for m in matches]],
                                                 [*[m.start() for m in matches], len(low)], strict=True))
        if matches and re.search(r"\b(?:19|20)\d{2}\b", rest):
            return None                                # a year outside the phrase: two columns run together
        for m in matches:
            raw, statement = to_input(m)
            try:
                p = parse_period(raw, statement=statement, fy_end_month=fy_end_month)
            except NormalisationError:
                return None
            found[p.label] = p
        if found:
            break                                      # the most specific phrase present decides
    return found.popitem()[1] if len(found) == 1 else None


_BARE_YEAR = re.compile(r"^((?:19|20)\d{2})\*?$")
_BANNER = re.compile(r"^(?:fiscal|financial year|fiscal year)s?$")


def column_periods(columns: list[tuple[str, ...]], fy_end_month: int = 3) -> dict[int, Period | None]:
    """The period of each data column. A bare year (unit notes aside) takes a "Fiscal" banner printed over its
    neighbours only when the banner column and the adjacent bare-year columns run in consecutive years."""
    periods = {c: column_period(h, fy_end_month) for c, h in enumerate(columns) if c}

    def bare(c: int) -> int | None:
        rest = [x for x in columns[c] if not find_unit(x)]
        m = _BARE_YEAR.match(rest[0].strip()) if len(rest) == 1 else None
        return int(m.group(1)) if m and periods.get(c) is None else None

    for c, header in enumerate(columns):
        parts = [x.strip().lower() for x in header if not find_unit(x)]
        if not c or len(parts) != 2 or not _BANNER.match(parts[0]) or not _BARE_YEAR.match(parts[1]):
            continue
        run = [(c, int(_BARE_YEAR.match(parts[1]).group(1)))]
        for step in (-1, 1):
            k = c + step
            while 0 < k < len(columns) and not columns[k]:
                k += step                                 # an empty spacer column
            while 0 < k < len(columns) and bare(k) is not None:
                run.append((k, bare(k)))
                k += step
        run.sort()
        years = [y for _, y in run]
        steps = {b - a for a, b in zip(years, years[1:], strict=False)}
        if len(run) > 1 and steps in ({1}, {-1}):
            for k, y in run:
                periods[k] = periods[k] or parse_period(f"fy{y}", fy_end_month=fy_end_month)
    return periods


def read_table(table: Table, statements: Iterable[BasisStatement], *, row_labels: RowLabels | None = None,
               field_types: dict[str, str] | None = None, only: Iterable[str] | None = None) -> ReadResult:
    """`only`: the statements to read from this table (others give nothing, not even issues)."""
    row_labels = load_row_labels() if row_labels is None else row_labels
    field_types = load_field_types() if field_types is None else field_types
    statement = table_statement(table, row_labels, only)
    if statement is None:
        out = ReadResult()
        wanted = {k: v for k, v in row_labels.labels.items()
                  if only is None or set(row_labels.statement_of[k]) & set(only)}
        for row in table.rows:
            if (key := match_field(row.label, wanted, row_labels.suffixes)) and any(row.cells):
                out.issues.append(ReadIssue(key, row.page_index, row.label_bbox, row.label,
                                            f"{row.label!r}: the table's statement (balance sheet, P&L, cash flow or "
                                            "other financial information) is not known from its title or rows; not read"))
        return out
    labels = {k: v for k, v in row_labels.labels.items() if statement in row_labels.statement_of[k]}
    periods = column_periods(table.columns)
    ends = {c: p.end for c, p in periods.items() if p is not None}
    bases = {cb.col: cb for cb in column_bases(table, list(statements), ends)}
    out = ReadResult()
    for row in table.rows:
        key = match_field(row.label, labels, row_labels.suffixes)
        if key is None:
            continue
        kind = field_types.get(key)
        if kind not in _BASE_UNIT:
            continue
        for c, raw in enumerate(row.cells, start=1):
            if not raw:
                continue
            box = row.boxes[c - 1] if c - 1 < len(row.boxes) else None
            box = tuple(box) if box else None

            def issue(reason: str, *, _key: str = key, _row=row, _raw: str = raw, _box=box) -> None:
                out.issues.append(ReadIssue(_key, _row.page_index, _box, _raw, f"{_row.label!r}: {reason}"))

            header = table.columns[c] if c < len(table.columns) else ()
            period = periods.get(c)
            if period is None:
                issue(f"no single period in the column header {' '.join(header)!r}")
                continue
            if key in row_labels.stocks and period.type != PeriodType.AS_ON:
                period = parse_period(f"as at {period.end:%d %B %Y}")
            cb = bases.get(c)
            if cb is None or cb.basis is None:
                issue(f"reporting basis of {period.label} unknown: {cb.reason if cb else 'no evidence'}")
                continue
            try:
                number = parse_number(raw)
            except NormalisationError:
                issue(f"cell is not one number ({raw!r}): a column rule may be missing")
                continue
            if number.kind == NumberKind.NOT_AVAILABLE:
                continue
            if number.kind == NumberKind.PERCENT:
                issue("a percentage where an amount is expected")
                continue
            value, unit = number.value, None
            if kind == "currency":
                mult = unit_multiplier(table.unit)
                if mult is None:
                    issue(f"no currency unit note on the table (unit {table.unit!r}); never assumed")
                    continue
                value, unit = value * mult, table.unit
            else:
                unit = "₹"
            out.candidates.append(TableCandidate(
                key, value, raw, unit, _BASE_UNIT[kind], period, cb.basis, row.page_index, box,
                (*row.groups, row.label, *header), cb.source, tuple(cb.evidence_pages), number.notes))
    return out


def read_tables(tables: Iterable[Table], statements: Iterable[BasisStatement], **kw: Any) -> ReadResult:
    statements = list(statements)
    out = ReadResult()
    for t in tables:
        out.extend(read_table(t, statements, **kw))
    return out


def dedupe_key(checksum: str, c: TableCandidate, code_version: str = CODE_VERSION) -> str:
    """One candidate per document, field, basis, period, page and cell box, per code version (and so per method)."""
    parts = [checksum, c.field_name, c.basis.value, c.period.label, str(c.page_index), repr(c.bbox), code_version]
    return hashlib.sha256("|".join(parts).encode()).hexdigest()


def store_candidates(session: Session, case_id: Any, document: Document, result: ReadResult, *,
                     method: ExtractionMethod = ExtractionMethod.PARSER, code_version: str = CODE_VERSION,
                     action: str = "document.table_fields_read", extra: dict | None = None) -> list[FieldCandidate]:
    """Append the candidates not stored before; cite each with its page's printed label and section. Issues are
    returned in the audit event's summary and raised as exceptions by s5_validate. Method B (vision_reader) stores
    through here with its own method, code version and audit action."""
    pages = {p.page_index: p for p in session.scalars(select(Page).where(Page.document_id == document.id))}
    keys = [dedupe_key(document.checksum, c, code_version) for c in result.candidates]
    stored = set(session.scalars(select(FieldCandidate.dedupe_key).where(FieldCandidate.dedupe_key.in_(keys))))
    added = []
    for c, key in zip(result.candidates, keys, strict=True):
        if key in stored:
            continue
        stored.add(key)
        page = pages.get(c.page_index)
        fc = FieldCandidate(
            case_id=case_id, field_name=c.field_name, reporting_basis=c.basis, raw_text=c.raw_text,
            unit_as_printed=c.unit_as_printed, base_unit=c.base_unit, table_header_path=list(c.header_path),
            method=method, code_version=code_version, dedupe_key=key, created_by=ACTOR,
            period_type=c.period.type, period_start=c.period.start, period_end=c.period.end,
            period_months=c.period.months, period_label=c.period.label, source_document_id=document.id,
            page_index=c.page_index, page_label=page.printed_label if page else None,
            section=page.section if page else None, bbox=list(c.bbox) if c.bbox else None)
        fc.value = c.value
        session.add(fc)
        added.append(fc)
    session.flush()
    if added or result.issues or extra:
        append_event(session, actor=ACTOR, action=action, record_type="document",
                     record_id=document.id, source_document_id=document.id,
                     after_value={"candidates": len(added), "skipped_as_stored": len(keys) - len(added),
                                  "issues": [{"field": i.field_name, "page_index": i.page_index, "raw_text": i.raw_text,
                                              "reason": i.reason} for i in result.issues],
                                  "code_version": code_version, **(extra or {})})
    return added
