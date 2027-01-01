"""
Builds the IPO Working with openpyxl: Inputs+sources, live formulas, policy, anchors, exceptions, sources sheets
(design §4.9).

- Built from one frozen Case Version only (freeze.load_frozen); stamped on the Cover sheet and in every sheet's
  header and footer; DRAFT while open exceptions keep the version in Draft; "Simulated data" when any source is.
- Inputs: one row per Extracted Field Record: value as a number cell (Decimal, never float), unit, basis, period,
  availability, validation status, confidence and validation basis, its source (document, PDF page index, printed page
  label, section), and what the chosen reading's own note says ("added up: ...", "printed as ..."). Assumptions (the
  amount tested, policy parameters) follow, labelled as such.
- Calculations: one row per Calculated Metric Record, with a live Excel formula: the catalogue's twin formula with
  each {argument} replaced by the cell of the record it used (an input row, or an earlier metric row), wrapped in
  IFERROR to show NM. A metric without a value (Unsupported, Conflict in input) shows its status, never a formula
  that would compute something the engine refused; so does a growth over periods that do not compare, which a sheet
  cannot see. The engine's value sits beside each formula; the LibreOffice
  recalculation (excel_recalc.py) reconciles the two: `expected` receives the Python value of every formula cell
  (the engine's Decimal or NM, the Decimal sum of the anchor rows, a printed total's field value) and
  `metric_cells` the metric record behind each Calculations formula.
- Policy: each Compliance Test Record with threshold, actual values per band, status and reason. Anchors: the
  allocation rows with SUM totals beside the printed totals, and each row's mix group (anchor_metrics'
  normalise_anchor_category: MF, Insurer, FPI, Other) so the anchor metrics' formulas ({allocations.amount},
  {allocations.category}) are live on these ranges; a catalogue constant ({category}) is written as its text.
  Peers: the listed peers as printed (each with its basis), the P/E column holding a number only where the engine
  uses it (a missing or non-positive P/E is the text NM, which MEDIAN and AVERAGE skip, as the engine excludes it),
  so peer_median_pe and pe_premium_to_peer_median ({peers.pe}) are live on that range; the rows' AVERAGE sits
  beside the RHP's printed average (valuation.peer_pe_average), both reconciled. Where the RHP states that no listed
  company compares, the sheet says so and cites it.
  Exceptions: every frozen exception. Sources: every document behind the version.
- Version changes (s1_ingest/version_diff.py, when run_generate passes it): each field whose earlier document
  version (a DRHP the RHP supersedes, a declared replaced document) printed something else, as printed on both
  sides, each with its document, PDF page index and printed page; the difference and relative change for numbers;
  the count of readings that agree. Plain values, no formulas: the later version is what every other sheet uses.
- IPO working and IPO Summary (the first two sheets, s8_generate/bank_sheets.py): the DCM desk's own two sheets, cell
  for cell as its validated working lays them out, each value a live link to its cited record or the desk's formula
  over those cells, reconciled like every other formula.
- Key figures (after the Cover; catalogue/ipo_summary.yaml): one row per item, each a
  live link to its record's Inputs or Calculations cell, rounded for display only by the metric's catalogue
  `display` (ROUND, TRUNC or ROUNDDOWN after scaling to crore, lakh or percent); both price-band ends where the
  metric is band dependent. The form of the offer this issuer does not use (shares or an amount) is left out. Every
  formula's display value is in `expected`, so the recalculation reconciles it.
- Money displays in Indian grouping; sheets are protected (the system, not the spreadsheet, is the source of truth).

Inputs:   Frozen case version, documents, Stamp
Outputs:  .xlsx bytes
Tests:    tests/test_generate.py: every formula cell references an input or metric cell; stamp and DRAFT present;
          tests/test_version_diff.py (Version changes sheet)
Design:   docs/design.md §4.9
Status:   done (see docs/file-ownership.md)
"""

import io
import re
from collections.abc import Iterable
from datetime import date
from functools import lru_cache
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any

import yaml

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from app.models.enums import MetricExceptionStatus, PriceBasis, ReportingBasis
from app.pipeline.s1_ingest.version_diff import KINDS, VersionDiff
from app.pipeline.s5_validate.availability import primary_basis
from app.pipeline.s6_calculate.anchor_metrics import normalise_anchor_category
from app.pipeline.s6_calculate.registry import Registry, load_registry
from app.pipeline.s8_generate import bank_sheets
from app.pipeline.s8_generate.freeze import Frozen
from app.pipeline.s8_generate.stamping import NOT_A_RECOMMENDATION, SIMULATED, Stamp

KEY_FIGURES = "Key figures"
INDIAN = '[>=10000000]##\\,##\\,##\\,##0.00;[>=100000]##\\,##\\,##0.00;##,##0.00'
FORMATS = {"INR": INDIAN, "INR_per_share": "0.00", "ratio": "0.00%", "x": '0.00"x"', "shares": "#,##0",
           "days": "0", "count": "#,##0"}
BOLD = Font(bold=True)
HEAD_FILL = PatternFill("solid", fgColor="DDE4EE")
RED = Font(bold=True, color="C00000", size=14)
_PLACEHOLDER = re.compile(r"\{(\w+)(?:\.(\w+))?\}")     # {arg} or {arg.column} of a list input (anchor rows)
ANCHOR_COLUMNS = {"shares": "C", "amount": "E", "category": "G"}
PEER_COLUMNS = {"pe": "G"}


# where the key does not read well
LABELS = {"issuer.ip_ownership": "Share of intellectual property owned",
          "promoter_pre_pct_computed": "Promoter and promoter group pre-offer % (computed from shares)",
          "valuation.peer_pe_average": "Peer average P/E (as printed)", "peer_median_pe": "Peer median P/E",
          "pe_premium_to_peer_median": "P/E premium to peer median"}


def label(key: str) -> str:
    """'financial.revenue_from_operations' -> 'Revenue from operations'."""
    return LABELS.get(key) or key.split(".", 1)[-1].replace("_", " ").capitalize()


CELL_MAX = 32_767                                       # characters an Excel cell holds
CUT = " … (cut: longer than an Excel cell holds)"


def clean_text(v: Any) -> Any:
    """Text from a PDF may carry control characters (openpyxl refuses them and the whole run failed) or be longer
    than a cell holds: drop the one, cut the other and say so."""
    if not isinstance(v, str):
        return v
    v = ILLEGAL_CHARACTERS_RE.sub("", v)
    return v if len(v) <= CELL_MAX else v[:CELL_MAX - len(CUT)] + CUT


def _text(ws: Worksheet, row: int, col: int, v: Any):
    """A cell of data, never a formula: text that starts with "=" stays text."""
    cell = ws.cell(row, col, clean_text(v))
    if isinstance(v, str):
        cell.data_type = "s"
    return cell


def _append(ws: Worksheet, values: Iterable[Any]) -> None:
    """ws.append for a row of data (no formulas): every text cleaned and kept as text."""
    values = list(values)
    ws.append([clean_text(v) for v in values])
    for cell, v in zip(ws[ws.max_row], values, strict=False):
        if isinstance(v, str):
            cell.data_type = "s"


def _cell_value(v: Any) -> Any:
    if isinstance(v, Decimal | int | str) or v is None:
        return v
    if isinstance(v, list):
        if all(isinstance(x, dict) for x in v):
            return f"{len(v)} rows"
        return "; ".join(str(x) for x in v)
    return str(v)


def _header(ws: Worksheet, row: int, names: Iterable[str]) -> None:
    for c, name in enumerate(names, start=1):
        cell = ws.cell(row, c, name)
        cell.font, cell.fill = BOLD, HEAD_FILL


def _finish(ws: Worksheet, stamp: Stamp, widths: dict[int, int], freeze: str | None = "A3") -> None:
    """Widths, header and footer, protection; the top rows frozen unless freeze is None. A sheet is never frozen
    and then unfrozen: openpyxl then leaves a selection pointing at the removed pane, which Excel repairs."""
    for col, w in widths.items():
        ws.column_dimensions[get_column_letter(col)].width = w
    if stamp.draft:
        ws.oddHeader.center.text = "DRAFT"
        ws.oddHeader.center.size, ws.oddHeader.center.color = 20, "C00000"
    if stamp.simulated:
        ws.oddHeader.right.text = SIMULATED
    ws.oddFooter.left.text = stamp.footer()
    ws.protection.sheet = True
    if freeze:
        ws.freeze_panes = freeze


def _title(ws: Worksheet, text: str, stamp: Stamp) -> None:
    ws.cell(1, 1, text).font = Font(bold=True, size=12)
    if stamp.draft or stamp.simulated:
        ws.cell(1, 6, stamp.status).font = RED


def _source(rec: Any, docs: dict[Any, Any]) -> list[Any]:
    d = docs.get(rec.source_document_id)
    return [d.file_name if d else None, d.doc_type.value if d else None, rec.page_index, rec.page_label, rec.section]


def build_workbook(frozen: Frozen, *, documents: Iterable[Any], stamp: Stamp, assumptions: dict[str, Decimal] | None = None,
                   registry: Registry | None = None, expected: dict[tuple[str, str], Any] | None = None,
                   metric_cells: dict[tuple[str, str], tuple[str, int]] | None = None,
                   version_changes: VersionDiff | None = None, reading_notes: dict[Any, str] | None = None) -> bytes:
    expected = {} if expected is None else expected
    metric_cells = {} if metric_cells is None else metric_cells
    registry = registry or load_registry()
    specs = {s.key: s for s in registry}
    docs = {d.id: d for d in documents}
    wb = Workbook()

    # --- Cover ---------------------------------------------------------------------------------------------
    ws = wb.active
    ws.title = "Cover"
    ws.cell(1, 1, f"IPO Working: {stamp.issuer}").font = Font(bold=True, size=14)
    ws.cell(2, 1, NOT_A_RECOMMENDATION)
    if stamp.draft:
        ws.cell(3, 1, "DRAFT").font = Font(bold=True, size=28, color="C00000")
    if stamp.simulated:
        ws.cell(3, 3, SIMULATED).font = RED
    for i, (k, v) in enumerate(stamp.lines(), start=5):
        ws.cell(i, 1, k).font = BOLD
        _text(ws, i, 2, v)
    r = 5 + len(stamp.lines()) + 1
    if stamp.draft_reasons:
        ws.cell(r, 1, "Open exceptions keeping this version in Draft").font = BOLD
        for i, reason in enumerate(stamp.draft_reasons, start=r + 1):
            _text(ws, i, 1, reason)
    _finish(ws, stamp, {1: 40, 2: 90}, freeze=None)

    # --- Inputs --------------------------------------------------------------------------------------------
    ws = wb.create_sheet("Inputs")
    _title(ws, "Inputs: resolved values with their sources", stamp)
    cols = ["Field", "Key", "Basis", "Period", "Value", "Unit", "Availability", "Validation status", "Confidence",
            "Validation basis", "Document", "Type", "PDF page index", "Printed page", "Section", "Record", "Version",
            "Note on the reading"]
    _header(ws, 2, cols)
    cell_of: dict[str, str] = {}                 # record_id (field or metric) or assumption key -> absolute cell
    fields = sorted(frozen.fields, key=lambda f: (f.field_name, f.reporting_basis.value, f.period_end or 0,
                                                  f.period_label or ""))
    row = 3
    for f in fields:
        value = None if f.validation_status.value == "Conflict" else f.value
        _append(ws, [label(f.field_name), f.field_name, f.reporting_basis.value, f.period_label, _cell_value(value),
                   f.unit, f.availability.value, f.validation_status.value,
                   f.confidence.value if f.confidence else None,
                   f.validation_basis.value if f.validation_basis else None, *_source(f, docs), str(f.record_id),
                   f.version, (reading_notes or {}).get(f.chosen_candidate_id)])
        if isinstance(value, Decimal):
            ws.cell(row, 5).number_format = FORMATS.get(f.unit or "", "General")
        cell_of[str(f.record_id)] = f"Inputs!$E${row}"
        row += 1
    row += 1
    ws.cell(row, 1, "Assumptions (set by the analyst or the policy rules; not extracted)").font = BOLD
    row += 1
    for key, value in sorted((assumptions or {}).items()):
        _append(ws, [label(key), key, None, None, value, None, "Assumption"])
        cell_of[key] = f"Inputs!$E${row}"
        row += 1
    _finish(ws, stamp, {1: 34, 2: 40, 4: 22, 5: 18, 11: 26, 15: 30, 16: 38, 18: 60})

    # anchor rows: their ranges are known before the Anchor analysis sheet is written
    alloc = next((f for f in frozen.fields if f.field_name == "anchor.allocations"
                  and isinstance(f.value, list)), None)
    anchor_rows = alloc.value if alloc else []
    if anchor_rows:
        for column, letter in ANCHOR_COLUMNS.items():
            cell_of[f"anchor.allocations.{column}"] = f"'Anchor analysis'!${letter}$3:${letter}${2 + len(anchor_rows)}"

    # peer rows likewise, before the Peers sheet is written
    peer_rec = next((f for f in frozen.fields if f.field_name == "valuation.peers" and isinstance(f.value, list)), None)
    peer_rows = peer_rec.value if peer_rec else []
    if peer_rows:
        for column, letter in PEER_COLUMNS.items():
            cell_of[f"valuation.peers.{column}"] = f"Peers!${letter}$3:${letter}${2 + len(peer_rows)}"

    # --- Calculations --------------------------------------------------------------------------------------
    ws = wb.create_sheet("Calculations")
    _title(ws, "Calculations: live formulas on the input cells; the engine's value beside each", stamp)
    _header(ws, 2, ["Metric", "Basis", "Price basis", "Period", "Excel", "Engine value", "Status", "Formula",
                    "Note", "Record", "Version"])
    # rows follow the catalogue, then basis, price and period: never the order the records were loaded in. Every
    # row is placed before any formula is written, so a metric on another metric always finds its cell.
    rank = {key: i for i, key in enumerate(specs)}
    metrics = sorted(frozen.metrics, key=lambda m: (rank.get(m.metric, len(rank)), m.metric, m.reporting_basis.value,
                                                    m.price_basis.value, m.period_end or date.min,
                                                    m.period_label or "", str(m.record_id)))
    for row, m in enumerate(metrics, start=3):
        cell_of[str(m.record_id)] = f"Calculations!$E${row}"
    for row, m in enumerate(metrics, start=3):
        ws.cell(row, 1, label(m.metric))
        ws.cell(row, 2, m.reporting_basis.value)
        ws.cell(row, 3, m.price_basis.value)
        ws.cell(row, 4, m.period_label)
        # NM because of its periods is not something the cells can show: the formula would give a number there
        shown = m.result is not None or (m.is_nm and m.exception_status != MetricExceptionStatus.NON_COMPARABLE_PERIOD)
        formula = live_formula(m, specs.get(m.metric), cell_of) if shown else None
        fmt = FORMATS.get(m.unit, "General")
        if formula:
            ws.cell(row, 5, formula).number_format = fmt
            expected[("Calculations", f"E{row}")] = m.result if m.result is not None else "NM"
            metric_cells[("Calculations", f"E{row}")] = (str(m.record_id), m.version)
        else:
            ws.cell(row, 5, m.exception_status.value if m.result is None else m.result).number_format = fmt
        ws.cell(row, 6, m.result if m.result is not None else ("NM" if m.is_nm else None)).number_format = fmt
        ws.cell(row, 7, m.exception_status.value)
        ws.cell(row, 8, m.formula)
        _text(ws, row, 9, m.note)
        ws.cell(row, 10, str(m.record_id))
        ws.cell(row, 11, m.version)
    _finish(ws, stamp, {1: 34, 4: 22, 5: 18, 6: 18, 7: 24, 8: 50, 9: 50, 10: 38})

    # --- Policy --------------------------------------------------------------------------------------------
    ws = wb.create_sheet("Policy tests")
    _title(ws, "Policy tests: rules decide; Pass or Fail never on uncertain input", stamp)
    _header(ws, 2, ["Rule", "Description", "Clause", "Threshold", "Actual", "Status", "Reason", "Basis",
                    "Policy version", "Rules version", "Reviewer note"])
    for t in sorted(frozen.tests, key=lambda t: t.rule_id):
        _append(ws, [t.rule_id, t.rule_description, t.policy_clause, _kv(t.threshold), _kv(t.actual_value),
                   t.status.value, t.status_reason, t.reporting_basis.value, t.policy_version, t.rules_version,
                   t.reviewer_note])
        for c in range(1, 12):
            ws.cell(ws.max_row, c).alignment = Alignment(wrap_text=True, vertical="top")
    _finish(ws, stamp, {2: 40, 3: 18, 4: 30, 5: 40, 6: 16, 7: 70})

    # --- Anchors -------------------------------------------------------------------------------------------
    ws = wb.create_sheet("Anchor analysis")
    _title(ws, "Anchor allocation as filed; totals summed here beside the printed totals", stamp)
    _header(ws, 2, ["Investor", "Category", "Shares", "Price (₹)", "Amount (₹)", "PDF page index", "Mix group"])
    rows = anchor_rows
    for a in rows:
        _append(ws, [a.get("name"), a.get("category") or "Other (not in the letter's schedules)",
                   Decimal(a["shares"]), Decimal(a["price"]), Decimal(a["amount"]), a.get("page_index"),
                   normalise_anchor_category(a.get("category"))])
        ws.cell(ws.max_row, 3).number_format = "#,##0"
        ws.cell(ws.max_row, 5).number_format = INDIAN
    if rows:
        end = 2 + len(rows)
        ws.cell(end + 1, 1, "Sum of rows").font = BOLD
        ws.cell(end + 1, 3, f"=SUM(C3:C{end})").number_format = "#,##0"
        ws.cell(end + 1, 5, f"=SUM(E3:E{end})").number_format = INDIAN
        expected[("Anchor analysis", f"C{end + 1}")] = sum((Decimal(a["shares"]) for a in rows), Decimal(0))
        expected[("Anchor analysis", f"E{end + 1}")] = sum((Decimal(a["amount"]) for a in rows), Decimal(0))
        for i, key in enumerate(("anchor.total_shares", "anchor.total_amount"), start=end + 2):
            rec = next((f for f in frozen.fields if f.field_name == key), None)
            ws.cell(i, 1, f"Printed {label(key).lower()}").font = BOLD
            if rec is not None and str(rec.record_id) in cell_of:
                col = 3 if key.endswith("shares") else 5
                ws.cell(i, col, f"={cell_of[str(rec.record_id)]}").number_format = \
                    "#,##0" if key.endswith("shares") else INDIAN
                expected[("Anchor analysis", f"{get_column_letter(col)}{i}")] = rec.value
    else:
        ws.cell(3, 1, "Anchor allocation not available in this version")
    _finish(ws, stamp, {1: 70, 2: 34, 3: 14, 4: 12, 5: 20})

    # --- Peers ---------------------------------------------------------------------------------------------
    ws = wb.create_sheet("Peers")
    _title(ws, "Listed industry peers as printed in the RHP; the P/E column feeds the peer median", stamp)
    _header(ws, 2, ["Company", "Basis", "Revenue (₹ million)", "Face value (₹)", "Closing price (₹)", "Price as on",
                    "P/E", "EPS basic (₹)", "EPS diluted (₹)", "RoNW (%)", "NAV (₹ per share)"])
    usable = []
    for p in peer_rows:
        pe = _peer_pe(p.get("pe"))
        usable += [pe] if pe is not None else []
        _append(ws, [p.get("name"), p.get("basis"), *(_dec(p.get(k)) for k in ("revenue_inr_mn", "face_value", "price")),
                   p.get("price_as_on"), pe if pe is not None else "NM",
                   *(_dec(p.get(k)) for k in ("eps_basic", "eps_diluted", "ronw_pct", "nav"))])
    if peer_rows:
        end = 2 + len(peer_rows)
        ws.cell(end + 1, 1, "Average P/E of the rows").font = BOLD
        ws.cell(end + 1, 7, f"=AVERAGE(G3:G{end})").number_format = "0.00"
        if usable:
            expected[("Peers", f"G{end + 1}")] = sum(usable, Decimal(0)) / len(usable)
        avg = next((f for f in frozen.fields if f.field_name == "valuation.peer_pe_average"), None)
        ws.cell(end + 2, 1, "Printed average P/E").font = BOLD
        if avg is not None and avg.value is not None and str(avg.record_id) in cell_of:      # not every RHP prints one
            ws.cell(end + 2, 7, f"={cell_of[str(avg.record_id)]}").number_format = "0.00"
            expected[("Peers", f"G{end + 2}")] = avg.value
        basis = {p.get("basis") for p in peer_rows}
        if len(basis) > 1:
            _text(ws, end + 3, 1, "Peers are reported on different bases: " + "; ".join(
                f"{p.get('name')} ({p.get('basis')})" for p in peer_rows if p.get("basis") != "Consolidated"))
    else:
        none = next((f for f in frozen.fields if f.field_name == "valuation.no_listed_peers" and f.value == "yes"), None)
        ws.cell(3, 1, "Listed peers not available in this version" if none is None else
                f"None: the offer document states that no listed company is comparable with the issuer (page "
                f"{none.page_label or (none.page_index or 0) + 1})")
    _finish(ws, stamp, {1: 46, 2: 14, 3: 18, 6: 14})

    # --- Exceptions ----------------------------------------------------------------------------------------
    ws = wb.create_sheet("Exceptions")
    _title(ws, "Exceptions in this version", stamp)
    _header(ws, 2, ["Type", "Severity", "Blocking", "Clear before final", "Status", "Description", "Rationale",
                    "Record", "Version"])
    sev = {"Critical": 0, "High": 1, "Medium": 2, "Low": 3}
    for e in sorted(frozen.exceptions, key=lambda e: (e.status.value != "Open", sev.get(e.severity.value, 9),
                                                      e.type.value, e.description)):
        _append(ws, [e.type.value, e.severity.value, "Yes" if e.blocking else "No",
                   "Yes" if e.clear_before_final else "No", e.status.value, e.description, e.rationale,
                   str(e.record_id), e.version])
    _finish(ws, stamp, {1: 22, 2: 10, 6: 90, 7: 40, 8: 38})

    version_changes_sheet(wb, version_changes or VersionDiff(), stamp)

    # --- Sources -------------------------------------------------------------------------------------------
    ws = wb.create_sheet("Sources")
    _title(ws, "Documents behind this version", stamp)
    _header(ws, 2, ["Document", "Type", "Date", "Pages", "SHA-256", "Confidentiality", "Simulated"])
    for d in sorted(docs.values(), key=lambda d: (d.doc_type.value, d.file_name)):
        _append(ws, [d.file_name, d.doc_type.value, d.document_date, d.page_count, d.checksum,
                   d.confidentiality.value, "Simulated data" if d.simulated else "No"])
    _finish(ws, stamp, {1: 40, 2: 20, 5: 66})

    _ipo_summary(wb, frozen, specs, cell_of, expected, stamp)
    bank_sheets.build(wb, frozen, cell_of, expected, stamp, assumptions)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


@lru_cache(maxsize=1)
def _field_labels() -> dict[str, str]:
    data = yaml.safe_load((Path(__file__).resolve().parents[2] / "catalogue" / "fields.yaml").read_text(
        encoding="utf-8"))
    return {f["key"]: f["label"] for f in data["fields"] if f.get("label")}


def version_changes_sheet(wb: Workbook, diff: VersionDiff, stamp: Stamp) -> Worksheet:
    """The version diff as a sheet: one row per change, both sides as printed and cited; nothing computed in Excel."""
    ws = wb.create_sheet("Version changes")
    _title(ws, "Changes between document versions (the later version is used everywhere else)", stamp)
    if not diff.changes and not diff.unchanged:
        ws.cell(3, 1, "No earlier version of a document in this case: nothing superseded")
        _finish(ws, stamp, {1: 70})
        return ws
    cols = ["Status", "Field", "Key", "Basis", "Period", "Earlier (as printed)", "Earlier document",
            "Earlier PDF page index", "Earlier printed page", "Later (as printed)", "Later document",
            "Later PDF page index", "Later printed page", "Difference", "Change", "Note", "Why"]
    _header(ws, 2, cols)
    labels = _field_labels()
    for ch in diff.changes:
        e, la = ch.earlier, ch.later
        _append(ws, [ch.status, labels.get(ch.field_name) or label(ch.field_name), ch.field_name, ch.reporting_basis,
                   ch.period_label, e.raw_text or _cell_value(e.value), e.file_name, e.page_index, e.page_label,
                   (la.raw_text or _cell_value(la.value)) if la else None, la.file_name if la else None,
                   la.page_index if la else None, la.page_label if la else None, ch.difference,
                   ch.relative_change, ch.note, KINDS.get(ch.kind, ch.kind)])
        if ch.relative_change is not None:
            ws.cell(ws.max_row, 15).number_format = "0.00%"
    r = ws.max_row + 2
    ws.cell(r, 1, f"{diff.unchanged} reading(s) unchanged between versions; documents superseded: "
                  + "; ".join(f"{name} ({KINDS.get(kind, kind)})" for name, kind in diff.documents))
    _finish(ws, stamp, {1: 26, 2: 34, 3: 34, 6: 30, 7: 26, 10: 30, 11: 26, 16: 50, 17: 28})
    return ws


SUMMARY = Path(__file__).resolve().parents[2] / "catalogue" / "ipo_summary.yaml"
_SCALE = {"crore": ("/10000000", Decimal(10_000_000), True), "lakh": ("/100000", Decimal(100_000), True),
          "pct": ("*100", Decimal(100), False)}
_ROUND = {"half_up": ("ROUND", ROUND_HALF_UP), "truncate": ("TRUNC", ROUND_DOWN), "down": ("ROUNDDOWN", ROUND_DOWN)}
_UNIT = {"crore": "₹ crore", "inr": "₹", "lakh": "lakh shares", "pct": "%", "shares": "shares", "x": "x",
         "days": "days"}


def display_value(value: Decimal, display: dict[str, Any]) -> Decimal:
    """The display rounding in Python, as the sheet's formula does it in Excel."""
    scale = _SCALE.get(display["unit"])
    v = value / scale[1] if scale and scale[2] else value * scale[1] if scale else value
    return v.quantize(Decimal(1).scaleb(-display["dp"]), rounding=_ROUND[display["rounding"]][1])


def display_formula(ref: str, display: dict[str, Any]) -> str:
    scale = _SCALE.get(display["unit"], ("", None, False))[0]
    return f"={_ROUND[display['rounding']][0]}({ref}{scale},{display['dp']})"


def _ipo_summary(wb: Workbook, frozen: Frozen, specs: dict[str, Any], cell_of: dict[str, str],
                 expected: dict[tuple[str, str], Any], stamp: Stamp) -> None:
    rows = yaml.safe_load(SUMMARY.read_text(encoding="utf-8"))["rows"]
    basis = primary_basis(frozen.fields)
    pool = (basis, ReportingBasis.NOT_APPLICABLE)
    ws = wb.create_sheet(KEY_FIGURES, 1)
    _title(ws, "IPO Summary: live links to the Inputs and Calculations cells, rounded for display only", stamp)
    _header(ws, 2, ["Item", "Upper band / value", "Lower band", "Display unit", "Rounding", "Definition or source"])
    r = 3

    def put(col: int, rec: Any, value: Any, display: dict[str, Any] | None) -> None:
        ref = cell_of.get(str(rec.record_id))
        if ref is None or not isinstance(value, Decimal):
            ws.cell(r, col, value if value is not None else getattr(rec.exception_status, "value", "Not available")
                    if hasattr(rec, "exception_status") else "Not available")
            return
        if display is None:
            ws.cell(r, col, f"={ref}")
            expected[(KEY_FIGURES, f"{get_column_letter(col)}{r}")] = value
            return
        ws.cell(r, col, display_formula(ref, display))
        expected[(KEY_FIGURES, f"{get_column_letter(col)}{r}")] = display_value(value, display)

    for spec in rows:
        if "heading" in spec:
            ws.cell(r, 1, spec["heading"]).font = BOLD
            r += 1
            continue
        if "metric" in spec:
            key = spec["metric"]
            ms = [m for m in frozen.metrics if m.metric == key and m.reporting_basis in pool]
            latest = max((m.period_end or date.min for m in ms), default=None)
            ms = [m for m in ms if (m.period_end or date.min) == latest]
            s = specs.get(key)
            display = spec.get("display") or (dict(s.display) if s is not None and s.display else None)
            ws.cell(r, 1, label(key) + (f", {ms[0].period_label}" if ms and ms[0].period_label else ""))
            by = {m.price_basis: m for m in ms}
            if not ms:
                ws.cell(r, 2, "Not available")
            elif PriceBasis.UPPER in by or PriceBasis.LOWER in by:
                for col, pb in ((2, PriceBasis.UPPER), (3, PriceBasis.LOWER)):
                    if pb in by:
                        put(col, by[pb], by[pb].result, display)
            else:
                put(2, ms[0], ms[0].result, display)
            source = s.definition_source if s is not None else None
        else:
            key = spec["field"]
            fs = [f for f in frozen.fields if f.field_name == key and f.reporting_basis in pool]
            if spec.get("latest_full_year"):
                fs = sorted((f for f in fs if f.period_months == 12 and f.value is not None),
                            key=lambda f: f.period_end, reverse=True)
            if spec.get("if_read") and not any(f.value is not None for f in fs):
                continue
            display = spec.get("display")
            ws.cell(r, 1, label(key) + (f", {fs[0].period_label}" if spec.get("latest_full_year") and fs else ""))
            if fs:
                f = fs[0]
                value = None if f.validation_status.value == "Conflict" else f.value
                if isinstance(value, Decimal) or str(f.record_id) not in cell_of:
                    put(2, f, value, display)
                elif value is None:
                    ws.cell(r, 2, "Not available")
                else:                                  # a date or text field: a live link, reconciled as itself
                    ws.cell(r, 2, f"={cell_of[str(f.record_id)]}")
                    expected[(KEY_FIGURES, f"B{r}")] = value
                source = "Extracted: see the Inputs sheet for its document and page"
            else:
                ws.cell(r, 2, "Not available")
                source = None
        if display:
            ws.cell(r, 4, _UNIT.get(display["unit"], display["unit"]))
            ws.cell(r, 5, f"{display['rounding'].replace('_', ' ')}, {display['dp']} dp")
        _text(ws, r, 6, source)
        r += 1
    _finish(ws, stamp, {1: 44, 2: 20, 3: 20, 4: 14, 5: 18, 6: 60})


def _kv(d: Any) -> str:
    if not isinstance(d, dict):
        return "" if d is None else str(d)
    parts = []
    for k, v in d.items():
        if isinstance(v, dict):
            v = v.get("display_value") or v.get("value") or v.get("status")
        elif isinstance(v, list):
            v = "; ".join(str(x) for x in v)
        parts.append(f"{k}: {v}")
    return " | ".join(parts)


def _dec(v: Any) -> Decimal | None:
    return None if v in (None, "") else Decimal(str(v))


def _peer_pe(v: Any) -> Decimal | None:
    """A peer's P/E as the engine uses it (issue_valuation._peer_median): a positive number, else excluded."""
    pe = _dec(v)
    return pe if pe is not None and pe > 0 else None


def live_formula(metric: Any, spec: Any, cell_of: dict[str, str]) -> str | None:
    """The twin Excel formula on the cells of the records the metric used; None if any argument has no cell (the
    caller then shows the engine's value, never a formula on a guess)."""
    if spec is None or not spec.excel:
        return None
    by_arg = {i.get("arg"): i for i in metric.inputs or [] if i.get("arg")}
    refs: dict[str, str] = {}
    for name, column in set(_PLACEHOLDER.findall(spec.excel)):
        ref = by_arg.get(name)
        if ref is not None and column:                                # a list input's column: its range
            cell = cell_of.get(f"{ref.get('key', '')}.{column}")
        elif ref is not None:
            cell = cell_of.get(str(ref.get("record_id"))) or cell_of.get(ref.get("key", ""))
        elif name in spec.constants:                                  # fixed text of the catalogue, as written
            cell = str(spec.constants[name]).replace('"', '""')
        elif name in spec.params:
            cell = cell_of.get(f"param.{name}")
        else:
            cell = None
        if cell is None:
            return None
        refs[f"{name}.{column}" if column else name] = cell
    body = _PLACEHOLDER.sub(lambda m: refs[m.group(0)[1:-1]], spec.excel).lstrip("=")
    return f'=IFERROR({body},"NM")'
