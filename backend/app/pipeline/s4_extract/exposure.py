"""
Parses the bank's Capital Market Exposure summary (bank-level, Confidential) into dated exposure rows, and the
pending-commitment ledger into commitments; gives the case's bank fields as cited candidates.

- Files: CSV or XLSX. An exposure summary has the columns as_on_date, category, name, limit_inr,
  utilisation_inr, clause, notes; a commitment ledger has commitment_ref, issuer, group, industry, amount_inr,
  status, as_of, notes. Anything else is refused with an issue, never guessed.
- XLSX (design §16.3): the first visible sheet (hidden sheets are skipped and reported); merged cells take the
  top-left value; a formula without a cached value is an issue and its cell gives nothing; date serials are read
  as dates. Amounts are parsed from their text into Decimal, never float.
- Every value is cited to its cell: page index = the sheet's index, page label = the cell (E6), section = the
  sheet or file and the row's category and name.
- Bank fields for a case (issuer, its industry and group as resolved): existing holding (the holding_shares row
  of the issuer), industry and group utilisation (the row of that name), and pending commitments for the industry
  and group (bank_metrics.pending_commitments_total: released never counts; a commitment recorded after the
  appraisal as-of is excluded; allotted counts only after the snapshot date). Names match exactly after
  whitespace and case folding; a missing row is an issue and the field stays missing (R5/R6 then give Manual
  review), never zero. An unresolved industry or group gives no industry or group fields, with the reason.
- Bank-level figures (decision 15 Dec 2026): rows of category bank_figure (paid-up capital and reserves, net
  worth, capital funds) and cme (portfolio tentative exposure, main-board IPO exposure, SME IPO exposure, reported
  exposure, reported exposure % of net worth) give the bank.* fields of BANK_FIGURES, amount in utilisation_inr,
  cited to the cell; an unknown or repeated name is an issue, never guessed.
- Portfolio holdings: rows of category portfolio_existing_equity, portfolio_mainboard_ipo or portfolio_sme_ipo
  (name = the holding, amount in utilisation_inr) give bank.portfolio_holdings, one list in file order with each
  holding's group, cited to its cells; a row without an amount is an issue and the list is not given.
- Point-in-time: a summary dated after the appraisal as-of time gives no candidates (an issue). One as-on date
  per summary; mixed dates are an issue.
- Simulated data: a file whose notes say "Simulated data" must be ingested as simulated (Document.simulated), so
  every output that uses it says "Simulated data"; otherwise nothing is stored.

Inputs:   exposure file (xlsx/csv; data/simulated/exposure_summary.csv and pending_commitments.csv until the
          bank's files arrive)
Outputs:  Exposure (rows, commitments, as-on date, issues); bank field candidates (method Parser) cited to cells
Tests:    tests/test_exposure.py: merged cells, hidden sheets, formulas without cached values, date serials (design
          §16.3); released commitment never counts; missing industry/group detail is reported so R6 returns Manual
          review; the simulated Defence demo (₹18 cr used, ₹10 cr pending)
Design:   docs/design.md §4.1 (bank-level documents), §6 (Bank internal), §8.1, §16.3
Status:   done (see docs/file-ownership.md)
"""

import csv
import hashlib
import io
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.audit_chain import append_event
from app.models.document import Document
from app.models.enums import CommitmentStatus, ExtractionMethod, ReportingBasis
from app.models.field_candidate import FieldCandidate
from app.pipeline.s6_calculate.bank_metrics import pending_commitments_total

CODE_VERSION = "exposure.1"
ACTOR = "system:s4_extract"
SIMULATED = "Simulated data"
SUMMARY_COLUMNS = ("as_on_date", "category", "name", "limit_inr", "utilisation_inr", "clause", "notes")
# Bank-level figures (decision 15 Dec 2026): category, name as written (case and spaces ignored) -> field, unit.
# The amount is in utilisation_inr (the figure as the bank states it); notes carry its source and caveat.
BANK_FIGURES = {("bank_figure", "paid-up capital and reserves"): ("bank.paid_up_capital_reserves", "INR"),
                ("bank_figure", "net worth"): ("bank.net_worth", "INR"),
                ("bank_figure", "capital funds"): ("bank.capital_funds", "INR"),
                ("cme", "portfolio tentative exposure"): ("bank.cme_portfolio_tentative", "INR"),
                ("cme", "main-board ipo exposure"): ("bank.cme_mainboard_ipo", "INR"),
                ("cme", "sme ipo exposure"): ("bank.cme_sme_ipo", "INR"),
                ("cme", "reported exposure"): ("bank.cme_reported", "INR"),
                ("cme", "reported exposure % of net worth"): ("bank.cme_reported_pct_net_worth", "ratio")}
# the portfolio behind the tentative exposure, holding by holding (the desk's Current Exposure Summary)
PORTFOLIO_GROUPS = {"portfolio_existing_equity": "Existing equity", "portfolio_mainboard_ipo": "Main Board IPO",
                    "portfolio_sme_ipo": "SME IPO"}
LEDGER_COLUMNS = ("commitment_ref", "issuer", "group", "industry", "amount_inr", "status", "as_of", "notes")
_EXCEL_EPOCH = date(1899, 12, 30)


@dataclass(frozen=True)
class Cell:
    sheet: str
    sheet_index: int
    ref: str                                    # "E6"
    raw: str


@dataclass(frozen=True)
class ExposureRow:
    as_on: date
    category: str
    name: str
    limit: Decimal | None
    utilisation: Decimal | None
    clause: str | None
    notes: str | None
    limit_cell: Cell | None
    utilisation_cell: Cell | None
    row: int
    name_cell: Cell | None = None


@dataclass(frozen=True)
class Commitment:
    """Shaped like the PendingCommitment model, so bank_metrics.pending_commitments_total reads either."""
    ref: str
    issuer: str
    group_name: str | None
    industry: str | None
    amount: Decimal
    status: CommitmentStatus
    as_of: datetime
    cell: Cell


@dataclass
class Exposure:
    kind: str                                   # "summary", "ledger" or "unknown"
    as_on: date | None = None
    rows: list[ExposureRow] = field(default_factory=list)
    commitments: list[Commitment] = field(default_factory=list)
    simulated: bool = False                     # the file says "Simulated data"
    issues: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class BankCandidate:
    field_name: str
    value: Decimal | str | list
    raw_text: str
    base_unit: str | None
    cells: tuple[Cell, ...]                     # the cells the value is read or summed from
    section: str
    rule: str
    scope: str | None = None                    # "industry: <name>" or "group: <name>": what the row was read for


@dataclass
class BankFields:
    candidates: list[BankCandidate] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)
    industry_mapping: Any = None                # industry_map.Mapping, when the industry was mapped here


# --- reading ------------------------------------------------------------------------------------------------
def _col(n: int) -> str:
    out = ""
    while n:
        n, r = divmod(n - 1, 26)
        out = chr(65 + r) + out
    return out


def _grid_csv(data: bytes, name: str) -> tuple[list[tuple[str, int, list[list[str]]]], list[str]]:
    text = data.decode("utf-8-sig")
    return [(name, 0, [list(r) for r in csv.reader(io.StringIO(text))])], []


def _grid_xlsx(data: bytes) -> tuple[list[tuple[str, int, list[list[str]]]], list[str]]:
    from openpyxl import load_workbook

    issues: list[str] = []
    values = load_workbook(io.BytesIO(data), data_only=True)
    formulas = load_workbook(io.BytesIO(data), data_only=False)
    sheets = []
    for index, ws in enumerate(values.worksheets):
        if ws.sheet_state != "visible":
            issues.append(f"sheet {ws.title!r} is {ws.sheet_state}: not read")
            continue
        merged = {}
        for rng in ws.merged_cells.ranges:
            top = ws.cell(rng.min_row, rng.min_col).value
            for r in range(rng.min_row, rng.max_row + 1):
                for c in range(rng.min_col, rng.max_col + 1):
                    merged[(r, c)] = top
        fws = formulas.worksheets[index]
        grid: list[list[str]] = []
        for r in range(1, ws.max_row + 1):
            row = []
            for c in range(1, ws.max_column + 1):
                v = merged.get((r, c), ws.cell(r, c).value)
                f = fws.cell(r, c).value
                if v is None and isinstance(f, str) and f.startswith("="):
                    issues.append(f"{ws.title}!{_col(c)}{r}: formula {f} has no cached value: not read")
                    v = None
                if isinstance(v, datetime):
                    v = v.date().isoformat()
                elif isinstance(v, date):
                    v = v.isoformat()
                elif isinstance(v, float):
                    v = repr(v)                     # parsed from its text below, never used as a float
                row.append("" if v is None else str(v))
            grid.append(row)
        sheets.append((ws.title, index, grid))
        break                                       # the first visible sheet
    return sheets, issues


def _date(raw: str, *, serial_ok: bool) -> date:
    raw = raw.strip()
    if serial_ok and re.fullmatch(r"\d{4,5}(?:\.0+)?", raw):
        return _EXCEL_EPOCH + timedelta(days=int(Decimal(raw)))
    return date.fromisoformat(raw[:10])


def _amount(raw: str) -> Decimal | None:
    raw = raw.strip().replace(",", "")
    if not raw:
        return None
    try:
        return Decimal(raw)
    except InvalidOperation as e:
        raise ValueError(f"not an amount: {raw!r}") from e


def read_exposure(data: bytes, file_name: str) -> Exposure:
    """An exposure summary or a commitment ledger, from CSV or XLSX bytes."""
    is_xlsx = file_name.lower().endswith((".xlsx", ".xlsm"))
    sheets, issues = _grid_xlsx(data) if is_xlsx else _grid_csv(data, file_name)
    if not sheets:
        return Exposure("unknown", issues=issues + ["no visible sheet"])
    sheet, index, grid = sheets[0]
    start = next((i for i, r in enumerate(grid) if any(c.strip() for c in r)), None)
    if start is None:
        return Exposure("unknown", issues=issues + ["empty file"])
    header = [c.strip().lower() for c in grid[start]]
    cols = {h: i for i, h in enumerate(header) if h}
    kind = ("summary" if set(SUMMARY_COLUMNS) <= set(cols) else "ledger" if set(LEDGER_COLUMNS) <= set(cols)
            else "unknown")
    out = Exposure(kind, issues=issues)
    if kind == "unknown":
        out.issues.append(f"columns {header} are neither an exposure summary nor a commitment ledger")
        return out

    def cell(r: int, name: str) -> Cell:
        row = grid[r]
        c = cols[name]
        return Cell(sheet, index, f"{_col(c + 1)}{r + 1}", row[c].strip() if c < len(row) else "")

    for r in range(start + 1, len(grid)):
        if not any(c.strip() for c in grid[r]):
            continue
        notes = cell(r, "notes").raw
        out.simulated |= SIMULATED.casefold() in notes.casefold()
        try:
            if kind == "summary":
                limit_c, util_c = cell(r, "limit_inr"), cell(r, "utilisation_inr")
                out.rows.append(ExposureRow(
                    _date(cell(r, "as_on_date").raw, serial_ok=is_xlsx), cell(r, "category").raw.lower(),
                    cell(r, "name").raw, _amount(limit_c.raw), _amount(util_c.raw), cell(r, "clause").raw or None,
                    notes or None, limit_c if limit_c.raw else None, util_c if util_c.raw else None, r + 1,
                    cell(r, "name")))
            else:
                amount_c = cell(r, "amount_inr")
                amount = _amount(amount_c.raw)
                if amount is None:
                    raise ValueError("no amount")
                when = datetime.fromisoformat(cell(r, "as_of").raw)
                if when.tzinfo is None:
                    raise ValueError("as_of has no time zone")
                out.commitments.append(Commitment(
                    cell(r, "commitment_ref").raw, cell(r, "issuer").raw, cell(r, "group").raw or None,
                    cell(r, "industry").raw or None, amount, CommitmentStatus(cell(r, "status").raw.lower()), when,
                    amount_c))
        except ValueError as e:
            out.issues.append(f"{sheet} row {r + 1}: {e}: row not read")
    dates = {row.as_on for row in out.rows}
    if len(dates) > 1:
        out.issues.append(f"more than one as-on date {sorted(d.isoformat() for d in dates)}: not read")
        out.rows = []
    out.as_on = next(iter(dates)) if len(dates) == 1 else None
    return out


# --- bank fields for one case -------------------------------------------------------------------------------
def _norm(name: str | None) -> str:
    return re.sub(r"\s+", " ", name or "").strip().casefold()


def bank_fields(summary: Exposure, ledger: Exposure | None, *, issuer: str | None, industry: str | None,
                group: str | None, as_of: datetime, industry_map: Any = None,
                industry_category: str | None = None) -> BankFields:
    """The case's bank fields from one exposure summary and (optionally) the commitment ledger. industry is the
    issuer's industry as the RHP words it; with industry_map it is mapped to the bank's category
    (industry_map.map_industry), unless industry_category (already resolved, e.g. a reviewer's pick) is given."""
    out = BankFields()
    if summary.kind != "summary" or summary.as_on is None:
        out.issues.append("no dated exposure summary: bank fields not read")
        return out
    if summary.as_on > as_of.date():
        out.issues.append(f"exposure summary as on {summary.as_on} is after the appraisal as-of {as_of:%Y-%m-%d}: "
                          f"excluded (point-in-time)")
        return out
    label = f"Exposure summary as on {summary.as_on:%d-%b-%Y}" + (f" ({SIMULATED})" if summary.simulated else "")

    def row(category: str, name: str | None) -> ExposureRow | None:
        found = [r for r in summary.rows if r.category == category and _norm(r.name) == _norm(name)]
        return found[0] if len(found) == 1 else None

    def add(field_name: str, r: ExposureRow, unit: str, scope: str | None = None) -> None:
        if r.utilisation is None or r.utilisation_cell is None:
            out.issues.append(f"{field_name}: row {r.row} ({r.category}, {r.name}) has no utilisation")
            return
        out.candidates.append(BankCandidate(field_name, r.utilisation, r.utilisation_cell.raw, unit,
                                            (r.utilisation_cell,), f"{label}: {r.category}, {r.name}"[:80],
                                            f"exposure.{r.category}", scope))

    seen: set[str] = set()
    for r in summary.rows:
        if r.category not in {c for c, _ in BANK_FIGURES}:
            continue
        known = BANK_FIGURES.get((r.category, _norm(r.name)))
        if known is None:
            out.issues.append(f"{r.category} row {r.name!r} (row {r.row}) is not a known bank figure: not read")
        elif known[0] in seen:
            out.issues.append(f"{known[0]}: more than one {r.category} row named {r.name!r}: not read")
            out.candidates = [c for c in out.candidates if c.field_name != known[0]]
        else:
            seen.add(known[0])
            add(known[0], r, known[1])

    held = [r for r in summary.rows if r.category in PORTFOLIO_GROUPS]
    if held and all(r.utilisation is not None and r.utilisation_cell is not None for r in held):
        out.candidates.append(BankCandidate(
            "bank.portfolio_holdings",
            [{"group": PORTFOLIO_GROUPS[r.category], "name": r.name, "amount": str(r.utilisation)} for r in held],
            "; ".join(f"{r.name} {r.utilisation_cell.raw}" for r in held), "INR",
            tuple(r.utilisation_cell for r in held), f"{label}: portfolio holdings"[:80], "exposure.portfolio"))
    elif held:
        out.issues.append("bank.portfolio_holdings: a portfolio row has no amount: not read")

    holding = row("holding_shares", issuer)
    if holding is None:
        out.issues.append(f"bank.existing_holding_shares: no holding_shares row for issuer {issuer!r}")
    else:
        add("bank.existing_holding_shares", holding, "shares")

    groups = [r for r in summary.rows if r.category == "group"]
    out.candidates.append(BankCandidate(                # decides the group fields' na_rule (fields.yaml)
        "bank.group_rows", Decimal(len(groups)),
        "; ".join(f"row {r.row} {r.name}" for r in groups) or "no group rows in the exposure summary", None,
        tuple(r.name_cell for r in groups if r.name_cell is not None), f"{label}: group rows"[:80],
        "exposure.group_rows"))

    if industry_category and industry_map is not None and row("industry", industry_category) is None:
        if " or " not in industry_category:            # the equivalent categories an earlier run wrote: map again
            out.issues.append(f"bank.industry_category {industry_category!r} is not one of the bank's industry "
                              f"rows: mapped again from the RHP wording")
        industry_category = None
    if industry_category:                              # resolved already: the reviewer's pick or an earlier map
        industry = industry_category
    elif industry and industry_map is not None:
        from app.pipeline.s4_extract.industry_map import AMBIGUOUS, MAPPED, map_industry

        rows = [r for r in summary.rows if r.category == "industry"]
        m = out.industry_mapping = map_industry(industry, industry_map, [r.name for r in rows])
        if m.status == AMBIGUOUS and (same := _equivalent(m, summary, ledger, as_of)) is not None:
            out.candidates += same
            industry = None
        elif m.status != MAPPED:
            out.issues.append(f"bank.industry_category: {m.reason}")
            industry = None
        else:
            r = row("industry", m.category)
            sim = " (Simulated data)" if industry_map.simulated else ""
            out.candidates.append(BankCandidate(
                "bank.industry_category", m.category,
                f"RHP wording '{m.wording}' -> industry map {industry_map.version}{sim} "
                + "; ".join(f"row {x.row} '{x.phrase}'" for x in m.matches) + f" -> {m.category}",
                None, (r.name_cell,) if r is not None and r.name_cell is not None else (),
                f"{label}: industry, {m.category}"[:80], "industry_map"))
            industry = m.category

    commitments = ledger.commitments if ledger is not None and ledger.kind == "ledger" else None
    if commitments is None:
        out.issues.append("no commitment ledger: pending commitments not read")
    for dim, name, util_field, pending_field in (
            ("industry", industry, "bank.industry_utilisation", "bank.industry_pending_commitments"),
            ("group", group, "bank.group_utilisation", "bank.group_pending_commitments")):
        if not name and dim == "industry" and out.industry_mapping is not None and \
                out.industry_mapping.status == "equivalent":
            continue                                   # given by _equivalent, cited to every candidate row
        if not name:
            what = "the bank's industry category is not known" if dim == "industry" and out.industry_mapping \
                else f"the issuer's {dim} is not resolved"
            out.issues.append(f"{util_field}: {what}: not read (R6 needs review)")
            continue
        r = row(dim, name)
        if r is None:
            out.issues.append(f"{util_field}: no {dim} row named {name!r} in the exposure summary")
        else:
            add(util_field, r, "INR", f"{dim}: {name}")
        if commitments is not None:
            kw = {"industry": name} if dim == "industry" else {"group": name}
            total = pending_commitments_total(commitments, snapshot_as_on=summary.as_on, as_of=as_of, **kw)
            counted = [c for c in commitments if _norm(c.industry if dim == "industry" else c.group_name) ==
                       _norm(name) and pending_commitments_total([c], snapshot_as_on=summary.as_on, as_of=as_of)]
            raw = "; ".join(f"{c.ref} {c.amount} ({c.status.value})" for c in counted) or "none counting"
            sim = f" ({SIMULATED})" if ledger and ledger.simulated else ""
            out.candidates.append(BankCandidate(
                pending_field, total, raw, "INR", tuple(c.cell for c in counted),
                f"Pending commitments{sim}: {dim} {name}"[:80], "exposure.pending", f"{dim}: {name}"))
    return out


def _equivalent(m: Any, summary: Exposure, ledger: Exposure | None, as_of: datetime) -> list[BankCandidate] | None:
    """For an ambiguous industry: when every candidate category's row shows nil utilisation and no pending
    commitment counts for it, R6 has the same inputs whichever is meant; the zero inputs, cited to every candidate
    row, and the mapping marked equivalent with the note. None (Manual review) otherwise."""
    from app.pipeline.s4_extract.industry_map import EQUIVALENT

    cats = list(dict.fromkeys(r.category for r in m.matches))
    rows = []
    for cat in cats:
        found = [r for r in summary.rows if r.category == "industry" and _norm(r.name) == _norm(cat)]
        if len(found) != 1 or found[0].utilisation is None or found[0].utilisation_cell is None:
            return None
        rows.append(found[0])
    if any(r.utilisation != 0 for r in rows):
        return None
    commitments = ledger.commitments if ledger is not None and ledger.kind == "ledger" else None
    if commitments is None:
        return None
    if any(pending_commitments_total(commitments, snapshot_as_on=summary.as_on, as_of=as_of, industry=cat)
           for cat in cats):
        return None
    either = " or ".join(cats)
    m.status = EQUIVALENT
    m.reason = (f"'{m.wording}' maps to {' and '.join(cats)} (industry map {m.version}); neither has an existing "
                f"holding or a pending commitment, so R6 has the same outcome whichever is meant: resolved "
                f"automatically with this note")
    label = f"Exposure summary as on {summary.as_on:%d-%b-%Y}" + (f" ({SIMULATED})" if summary.simulated else "")
    sim = f" ({SIMULATED})" if ledger is not None and ledger.simulated else ""
    scope = f"industry: {either}"
    names = tuple(r.name_cell for r in rows if r.name_cell is not None)
    return [BankCandidate("bank.industry_category", either, f"{either} ({m.reason})", None, names,
                          f"{label}: industry, {either}"[:80], "industry_map.equivalent", scope),
            BankCandidate("bank.industry_utilisation", Decimal(0),
                          "; ".join(f"{r.name} {r.utilisation_cell.raw}" for r in rows) + f" ({m.reason})", "INR",
                          tuple(r.utilisation_cell for r in rows), f"{label}: industry, {either}"[:80],
                          "exposure.industry", scope),
            BankCandidate("bank.industry_pending_commitments", Decimal(0), f"none counting for {either}", "INR", (),
                          f"Pending commitments{sim}: industry {either}"[:80], "exposure.pending", scope)]


# --- storing ------------------------------------------------------------------------------------------------
def _dedupe_key(checksum: str, c: BankCandidate) -> str:
    parts = [checksum, c.field_name, ",".join(x.ref for x in c.cells), str(c.value), c.rule, CODE_VERSION]
    return hashlib.sha256("|".join(parts).encode()).hexdigest()


def store_candidates(session: Session, case_id: Any, document: Document, found: BankFields, *,
                     ledger_document: Document | None = None) -> list[FieldCandidate]:
    """Append the bank field candidates not stored before, each cited to its cell; audit the read. A value read
    from a file that says Simulated data is stored only when the document is marked simulated."""
    added: list[FieldCandidate] = []
    issues = list(found.issues)
    keys = [_dedupe_key(document.checksum, c) for c in found.candidates]
    stored = set(session.scalars(select(FieldCandidate.dedupe_key).where(FieldCandidate.dedupe_key.in_(keys))))
    for c, key in zip(found.candidates, keys, strict=True):
        source = ledger_document if c.rule == "exposure.pending" and ledger_document is not None else document
        if SIMULATED in c.section and not source.simulated:
            issues.append(f"{c.field_name}: {source.file_name} says {SIMULATED} but is not marked simulated: "
                          f"not stored")
            continue
        if key in stored:
            continue
        stored.add(key)
        first = c.cells[0] if c.cells else None
        fc = FieldCandidate(
            case_id=case_id, field_name=c.field_name, reporting_basis=ReportingBasis.NOT_APPLICABLE,
            raw_text=c.raw_text, base_unit=c.base_unit, unit_as_printed=c.base_unit,
            table_header_path=[c.rule, *[f"{x.sheet}!{x.ref}" for x in c.cells], *([c.scope] if c.scope else [])],
            method=ExtractionMethod.PARSER,
            code_version=CODE_VERSION, dedupe_key=key, created_by=ACTOR, source_document_id=source.id,
            page_index=first.sheet_index if first else 0, page_label=first.ref if first else None,
            section=c.section, bbox=None)
        fc.value = c.value
        session.add(fc)
        added.append(fc)
    session.flush()
    if added or issues:
        append_event(session, actor=ACTOR, action="document.exposure_read", record_type="document",
                     record_id=document.id, source_document_id=document.id,
                     after_value={"candidates": len(added), "fields": sorted({c.field_name for c in added}),
                                  "issues": issues, "code_version": CODE_VERSION})
    return added
