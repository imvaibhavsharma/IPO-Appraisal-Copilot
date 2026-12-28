"""
The IPO Working's first two sheets in the DCM desk's own layout: "IPO working" and "IPO Summary", cell for cell as the
desk's validated working has them (the bank's expected output for UC2, a format and formula reference only, never a
source of facts; design §4.9).

- Every value is either a live link to its record's cell on the Inputs or Calculations sheet (the record carries its
  document and page), or the desk's own formula over cells of these sheets (crore conversions, shares of the issue,
  the full book, EPS and P/E, the cost of funds, the expected return), at the desk's cell. The generator computes each
  formula's value in Python too and records it in `expected`, so the LibreOffice recalculation reconciles every cell.
- Never a guess: a cell whose record is missing says "Not available" and every cell built on it does too; no formula
  is written on a missing input. The desk's conventions (subscription times, FD and current account shares, the
  annualisation, the full-book shares) come from catalogue/bank_working.yaml as the desk's sheet has them.
- The split of the non-institutional portion: the desk types 10% and 5% of the offer, which is two thirds and one third
  of a 15% portion. For an offer with another portion (10% under Regulation 6(2)) the cells take two thirds and one
  third of the portion printed.
- Funding rates: the TREPS borrowing rate and the bank's 7-day FD rate are in no document. "IPO working" B4 and B5 are
  left open for the reviewer (yellow, unlocked; the assumptions funding.treps_rate and funding.fd_rate_7d fill them
  when given); until both are there, every cell that needs them shows "Pending" through its own formula.
- Current exposure summary: the holdings come from the exposure file (bank.portfolio_holdings); without them the
  existing equity line is the portfolio total less the IPO holdings, said so beside it.
- Where the desk's sheet has a broken link (#REF!) or a value typed with no source, the cell holds the formula its
  label describes on our cited records; the desk's scratch areas (other banks' responses, ad hoc blocks) are left out.

Inputs:   Frozen case version, the Inputs/Calculations cell of each record (cell_of), assumptions, Stamp
Outputs:  the two sheets, first in the workbook; `expected` for each formula
Tests:    tests/test_bank_sheets.py: layout cells, live links, Pending without rates, Not available on a missing record
Design:   docs/design.md §4.9
Status:   done (see docs/file-ownership.md)
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal, InvalidOperation
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill, Protection
from openpyxl.worksheet.worksheet import Worksheet

from app.models.enums import Availability, PeriodType, PriceBasis, ReportingBasis
from app.pipeline.s5_validate.availability import primary_basis
from app.pipeline.s8_generate.freeze import Frozen
from app.pipeline.s8_generate.stamping import SIMULATED, Stamp

CONVENTIONS = Path(__file__).resolve().parents[2] / "catalogue" / "bank_working.yaml"
WORKING, SUMMARY = "IPO working", "IPO Summary"
CRORE = Decimal(10_000_000)
LAKH = Decimal(100_000)
NA = "Not available"
PENDING = "Pending"
BOLD = Font(bold=True)
RED = Font(bold=True, color="C00000")
NOTE = Font(italic=True, color="7F6000")
INPUT_FILL = PatternFill("solid", fgColor="FFF2CC")
WRAP = Alignment(wrap_text=True, vertical="top")
F_CR, F_INR, F_SH, F_PCT, F_X, F_DAYS, F_DATE = "#,##0.00", "#,##0.00", "#,##0", "0.00%", "0.00", "0", "dd-mmm-yyyy"
SHEET_PRECISION = Decimal(2) ** -48                       # two numbers closer than this (relative) are "=" in a sheet
RATING_SCALE = ("AA+", "AA", "AA-", "A+", "A", "A-", "BBB+", "BBB", "BBB-", "BB+", "BB", "BB-", "B", "B-", "CCC")
GROUPS = ("Existing equity", "Main Board IPO", "SME IPO")
GROUP_TOTALS = {"Main Board IPO": "bank.cme_mainboard_ipo", "SME IPO": "bank.cme_sme_ipo"}


@lru_cache(maxsize=1)
def conventions() -> dict[str, Any]:
    return yaml.safe_load(CONVENTIONS.read_text(encoding="utf-8"))


def _d(v: Any) -> Decimal:
    return v if isinstance(v, Decimal) else Decimal(str(v))


def pct_text(v: Any) -> str:
    """0.15 -> '15%', 0.015 -> '1.5%'."""
    return f"{(_d(v) * 100).normalize():f}%"


def indian(n: Any) -> str:
    """57282100 -> '5,72,82,100' (Indian digit grouping, whole numbers)."""
    s = str(int(_d(n)))
    sign, s = ("-", s[1:]) if s.startswith("-") else ("", s)
    head, tail = s[:-3], s[-3:]
    groups: list[str] = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return sign + ",".join([*groups, tail])


def q2(v: Any, rounding: str = ROUND_HALF_UP) -> Decimal:
    return _d(v).quantize(Decimal("0.01"), rounding=rounding)


def crore_text(inr: Any) -> str:
    """INR to crore as the desk's narration writes it: 123450000000 -> '12,345', 123456700000 -> '12345.67'."""
    c = q2(_d(inr) / CRORE)
    return f"{c:,.0f}" if c == c.to_integral_value() else f"{c}"


@dataclass
class Grid:
    """One sheet's cells: each written as a label, a number, a live link or a formula, with its Python value."""
    ws: Worksheet
    expected: dict[tuple[str, str], Any]
    v: dict[str, Any] = field(default_factory=dict)        # cell (or outside ref) -> Decimal | date | str | bool
    pending_guard: str | None = None                        # Excel test that is true while the rates are missing

    @property
    def name(self) -> str:
        return self.ws.title

    def text(self, ref: str, s: str, *, bold: bool = False, font: Font | None = None) -> None:
        c = self.ws[ref]
        c.value = s
        c.data_type = "s"
        if bold or font is not None:
            c.font = font or BOLD

    def number(self, ref: str, value: Any, fmt: str = "General") -> None:
        self.ws[ref] = _d(value)
        self.ws[ref].number_format = fmt
        self.v[ref] = _d(value)

    def na(self, ref: str, why: str = NA) -> None:
        self.text(ref, why)
        self.v[ref] = None

    def ext(self, ref: str | None, value: Any) -> str | None:
        """An outside cell (Inputs, Calculations, the other bank sheet) a formula here may use."""
        if ref is None or value is None:
            return None
        self.v[ref] = value
        return ref

    def nil(self, ref: str, cell: str, fmt: str = "General") -> None:
        """Zero, live on the record that says Not applicable."""
        self._formula(ref, f"=N({cell})", Decimal(0), fmt)

    def link(self, ref: str, cell: str | None, value: Any, fmt: str = "General", *, scale: Decimal | None = None,
             missing: str = NA) -> None:
        if cell is None or value is None:
            self.na(ref, missing)
            return
        self.v[cell] = value
        if isinstance(value, date):                         # Inputs holds a date as ISO text
            self._formula(ref, f"=DATEVALUE({cell})", value, fmt)
        elif isinstance(value, str):
            self._formula(ref, f"={cell}", value, fmt)
        elif scale is not None:
            self._formula(ref, f"={cell}/{scale}", _d(value) / scale, fmt)
        else:
            self._formula(ref, f"={cell}", _d(value), fmt)

    def calc(self, ref: str, formula: str, deps: Iterable[str], fn: Callable[..., Any], fmt: str = "General") -> None:
        vals = [self.v.get(d) for d in deps]
        if any(x is None for x in vals):
            self.na(ref)
            return
        if any(isinstance(x, str) and x == PENDING for x in vals):
            self._formula(ref, f'=IF({self.pending_guard},"{PENDING}",{formula.lstrip("=")})', PENDING, fmt)
            return
        try:
            value = fn(*vals)
        except (ZeroDivisionError, InvalidOperation, TypeError, AttributeError):
            self.na(ref, "NM")
            return
        self._formula(ref, formula, value, fmt)

    def _formula(self, ref: str, formula: str, value: Any, fmt: str) -> None:
        self.ws[ref] = formula
        self.ws[ref].number_format = fmt
        self.expected[(self.name, ref)] = value
        self.v[ref] = value


def same_in_a_sheet(a: Decimal, b: Decimal) -> bool:
    """Whether a spreadsheet's "=" finds two figures equal: it compares about 15 significant digits, so the sum of the
    parts of an offer stated in rupees (a fraction of a share each) equals the whole, as it does on paper."""
    return abs(a - b) <= max(abs(a), abs(b)) * SHEET_PRECISION


@dataclass
class Records:
    """The frozen records on the case's primary basis (and records with no basis), with their cells."""
    frozen: Frozen
    cell_of: dict[str, str]

    def __post_init__(self) -> None:
        self.pool = (primary_basis(self.frozen.fields), ReportingBasis.NOT_APPLICABLE)

    def field(self, key: str, *, full_year: bool = False, period_end: date | None = None) -> Any:
        fs = [f for f in self.frozen.fields if f.field_name == key and f.reporting_basis in self.pool
              and f.validation_status.value != "Conflict" and f.value is not None]
        if full_year:
            fs = [f for f in fs if f.period_type == PeriodType.FULL_YEAR]
        if period_end is not None:
            fs = [f for f in fs if f.period_end == period_end]
        return max(fs, key=lambda f: f.period_end or date.min, default=None)

    def metric(self, key: str, band: PriceBasis | None = None) -> Any:
        ms = [m for m in self.frozen.metrics if m.metric == key and m.reporting_basis in self.pool
              and m.result is not None]
        if band is not None and any(m.price_basis == band for m in ms):
            ms = [m for m in ms if m.price_basis == band]
        return max(ms, key=lambda m: m.period_end or date.min, default=None)

    def not_applicable(self, key: str) -> Any:
        """The record of a field a rule sets Not applicable (no offer for sale, nothing reserved): a nil figure."""
        return next((f for f in self.frozen.fields if f.field_name == key and f.reporting_basis in self.pool
                     and f.availability == Availability.NOT_APPLICABLE), None)

    def cell(self, rec: Any) -> str | None:
        return None if rec is None else self.cell_of.get(str(rec.record_id))

    @staticmethod
    def value(rec: Any) -> Any:
        if rec is None:
            return None
        if hasattr(rec, "result"):
            return rec.result if isinstance(rec.result, Decimal | int) else None    # "NM": nothing to build on
        return rec.value

    def test(self, rule: str) -> Any:
        return next((t for t in self.frozen.tests if t.rule_id == rule), None)


def build(wb: Workbook, frozen: Frozen, cell_of: dict[str, str], expected: dict[tuple[str, str], Any],
          stamp: Stamp | None, assumptions: dict[str, Decimal] | None = None) -> dict[str, dict[str, Any]]:
    """Adds "IPO working" and "IPO Summary" as the workbook's first two sheets; returns each sheet's cell values
    (the IC Note quotes the same figures)."""
    assumptions = assumptions or {}
    r = Records(frozen, cell_of)
    summary = Grid(wb.create_sheet(SUMMARY, 0), expected)
    working = Grid(wb.create_sheet(WORKING, 0), expected)
    _summary(summary, r, assumptions)
    _working(working, summary, assumptions)
    for g in (summary, working):
        if stamp is None:
            continue
        if stamp.draft:
            g.ws.oddHeader.center.text = "DRAFT"
            g.ws.oddHeader.center.size, g.ws.oddHeader.center.color = 20, "C00000"
        if stamp.simulated:
            g.ws.oddHeader.right.text = SIMULATED
        g.ws.oddFooter.left.text = stamp.footer()
        g.ws.protection.sheet = True
        if stamp.draft or stamp.simulated:
            g.ws["P1"] = stamp.status
            g.ws["P1"].font = RED
    return {SUMMARY: summary.v, WORKING: working.v}


def values(frozen: Frozen, assumptions: dict[str, Decimal] | None = None) -> dict[str, dict[str, Any]]:
    """Each bank sheet's cells as the workbook holds them (labels as text, every formula as its Python value, None
    where a cell is Not available): the IC Note quotes these, so the note and the IPO Working show the same figures."""
    ids = [str(x.record_id) for x in (*frozen.fields, *frozen.metrics)]
    cell_of = {rid: f"Inputs!$E${i}" for i, rid in enumerate(ids, start=1)}
    if assumptions and assumptions.get("case.amount_tested") is not None:
        cell_of["case.amount_tested"] = "Inputs!$F$1"
    wb = Workbook()
    computed = build(wb, frozen, cell_of, {}, None, assumptions)
    out: dict[str, dict[str, Any]] = {}
    for name, v in computed.items():
        cells = {c.coordinate: c.value for row in wb[name].iter_rows() for c in row
                 if c.value is not None and not (isinstance(c.value, str) and c.value.startswith("="))}
        cells.update({k: x for k, x in v.items() if "!" not in k})
        out[name] = cells
    return out


# --- IPO Summary ---------------------------------------------------------------------------------------------------
def _summary(g: Grid, r: Records, assumptions: dict[str, Decimal]) -> None:  # noqa: PLR0915
    cv = conventions()
    U = PriceBasis.UPPER

    def fld(ref: str, key: str, fmt: str = "General", scale: Decimal | None = None, **kw: Any) -> Any:
        rec = r.field(key, **kw)
        g.link(ref, r.cell(rec), r.value(rec), fmt, scale=scale)
        return rec

    def met(ref: str, key: str, fmt: str = "General", band: PriceBasis | None = None) -> None:
        rec = r.metric(key, band)
        g.link(ref, r.cell(rec), r.value(rec), fmt)

    def part(ref: str, key: str, derived: str | None = None, fmt: str = F_SH) -> None:
        """A part of the offer: as printed; nil where a rule makes it Not applicable; else derived from the amount
        the offer document states, at the upper band."""
        nil = r.not_applicable(key)
        if r.field(key) is None and nil is not None and r.cell(nil) is not None:
            g.nil(ref, r.cell(nil), fmt)
        elif r.field(key) is None and derived is not None:
            met(ref, derived, fmt, U)
        else:
            fld(ref, key, fmt)

    # company, issue size and its parts (A2:F8)
    g.text("A2", "Company")
    fld("B2", "issuer.legal_name")
    g.text("A3", "Symbol")
    fld("B3", "issuer.nse_symbol")
    g.text("C4", "Shares In Qty")
    g.text("A5", "Issue Size (In Crs)")
    g.text("A6", "Fresh Issue (In Crs) ")
    g.text("A7", "OFS (In Crs)")
    g.text("A8", "Employee Discount")
    g.text("A18", "Lower Band")
    fld("B18", "issue.price_band_lower", F_INR)
    g.text("A19", "Upper Band")
    fld("B19", "issue.price_band_upper", F_INR)
    met("C6", "fresh_issue_shares", F_SH, U)
    part("C7", "issue.ofs_shares", "ofs_shares_derived")
    g.calc("B6", "=(C6*B$19/10000000)", ["C6", "B19"], lambda s, p: s * p / CRORE, F_CR)
    g.calc("B7", "=(C7*B$19/10000000)", ["C7", "B19"], lambda s, p: s * p / CRORE, F_CR)
    g.calc("C5", "=C6+C7", ["C6", "C7"], lambda a, b: a + b, F_SH)
    g.text("D19", "Employee Discount")
    part("E19", "issue.employee_discount", fmt=F_INR)
    g.text("A36", "Employee Reservation")
    part("B36", "issue.employee_reservation_shares", "employee_reservation_shares_derived")
    g.text("I20", "Emp Discount (in Crs)")
    g.calc("J20", "=(E19*B36)/10000000", ["E19", "B36"], lambda d, s: d * s / CRORE, F_CR)
    g.calc("B8", "=J20", ["J20"], lambda x: x, F_CR)
    g.calc("C8", "=B36", ["B36"], lambda x: x, F_SH)
    if g.v.get("B8") is not None:
        g.calc("B5", "=(B6+B7)-B8", ["B6", "B7", "B8"], lambda a, b, c: a + b - c, F_CR)
    else:                                                   # as the issue_size metric: never a guessed discount
        g.calc("B5", "=B6+B7", ["B6", "B7"], lambda a, b: a + b, F_CR)
        g.text("D8", "No employee discount printed: the gross offer size", font=NOTE)
    g.text("E5", "Size (Lower Price) in crs")
    g.calc("F5", "=(C5*B18)/10000000", ["C5", "B18"], lambda s, p: s * p / CRORE, F_CR)

    # category split (H2:M5)
    for row, (name, key) in enumerate((("QIB", "issue.qib_pct"), ("HNI", "issue.nib_pct"),
                                       ("Retail", "issue.retail_pct")), start=2):
        g.text(f"J{row}", name)
        fld(f"H{row}", key, F_PCT)
        g.calc(f"I{row}", f"=C$5*H{row}", ["C5", f"H{row}"], lambda s, p: s * p, F_SH)
    g.text("J5", "Total")
    g.calc("I5", "=SUM(I2:I4)", ["I2", "I3", "I4"], lambda a, b, c: a + b + c, F_SH)
    nib2, nib1 = _d(cv["nib2_share_of_issue"]), _d(cv["nib1_share_of_issue"])
    if g.v.get("H3") in (None, nib1 + nib2):
        g.calc("K3", f"=C5*{pct_text(nib2)}", ["C5"], lambda s: s * nib2, F_SH)
        g.calc("K4", f"=C5*{pct_text(nib1)}", ["C5"], lambda s: s * nib1, F_SH)
    else:                                                   # another NIB share: two thirds and one third of it (ICDR)
        g.calc("K3", "=I3*2/3", ["I3"], lambda s: s * 2 / 3, F_SH)
        g.calc("K4", "=I3/3", ["I3"], lambda s: s / 3, F_SH)
    g.calc("L3", "=K3/C5", ["K3", "C5"], lambda a, b: a / b, F_PCT)
    g.calc("L4", "=K4/C5", ["K4", "C5"], lambda a, b: a / b, F_PCT)
    g.text("M3", "HNI Big")
    g.text("M4", "HNI Small")
    g.calc("K5", "=SUM(K3:K4)", ["K3", "K4"], lambda a, b: a + b, F_SH)
    g.calc("L5", "=SUM(L3:L4)", ["L3", "L4"], lambda a, b: a + b, F_PCT)
    g.calc("M5", "=K5=I3", ["K5", "I3"], same_in_a_sheet)

    # dates (A10:B15)
    for row, text, key in ((10, "Issue Opening Day", "issue.bid_open"), (11, "Issue Closing Day", "issue.bid_close"),
                           (12, "Shares Allotment Date (Refund Date)", "issue.refund_date"),
                           (13, "Listing Date", "issue.listing_date")):
        g.text(f"A{row}", text)
        fld(f"B{row}", key, F_DATE)
    g.text("A14", "Money Blocked for No. of Days")
    g.calc("B14", "=B12-B11", ["B12", "B11"], lambda a, b: Decimal((a - b).days), F_DAYS)
    g.text("A15", "Listing")
    ex = r.field("issue.listing_exchanges")
    if ex is not None and isinstance(ex.value, list) and ex.value:
        g.text("B15", "/ ".join(sorted(ex.value, reverse=True)))
    else:
        g.na("B15")

    # PAT annualised (E10:G15), EPS and P/E (A20:B22), stop loss (D21:D22)
    pat = r.field("financial.pat", full_year=True)
    fy = pat.period_end.year if pat is not None and pat.period_end else None
    g.text("F10", "(In Crs)")
    g.text("E11", "Months")
    if pat is not None and pat.period_end:
        g.ws["F11"] = pat.period_end
        g.ws["F11"].number_format = "mmm-yy"
    g.text("E12", "PAT")
    g.link("F12", r.cell(pat), r.value(pat), F_CR, scale=CRORE)
    g.text("E14", f"Months (Apr to Mar) {fy}" if fy else "Months (Apr to Mar)")
    g.text("F14", "Monthly")
    g.number("E15", 12)
    g.calc("F15", "=F12/E15", ["F12", "E15"], lambda p, m: p / m, F_CR)
    g.calc("G15", "=F15*12", ["F15"], lambda x: x * 12, F_CR)
    g.text("A39", "Pre Issue Equity Shares")
    fld("B39", "shareholding.pre_issue_shares", F_SH)
    g.text("A20", f"EPS Annualized For Fy {fy % 100:02d}" if fy else "EPS Annualized")
    g.calc("B20", "=G15/B39*10000000", ["G15", "B39"], lambda p, s: p * CRORE / s, F_INR)
    g.text("A21", "P/E at Upper Band")
    g.calc("B21", "=B19/B20", ["B19", "B20"], lambda p, e: p / e, F_X)
    g.text("A22", "P/E at Lower Band")
    g.calc("B22", "=B18/B20", ["B18", "B20"], lambda p, e: p / e, F_X)
    g.text("D21", "SL")
    loss = Decimal(1) - _d(assumptions.get("param.stop_loss_factor", "0.95"))
    g.calc("D22", f"=B19*{pct_text(loss)}", ["B19"], lambda p: p * loss, F_INR)
    g.text("A23", "Face Value")
    fld("B23", "issue.face_value", F_INR)
    g.text("A24", "Lot Size")
    fld("B24", "issue.lot_size", F_SH)
    g.text("A25", "Grey Market Premium")
    fld("B25", "valuation.gmp_per_share", F_INR)
    g.calc("C25", "=B25/B19", ["B25", "B19"], lambda a, b: a / b, F_PCT)

    # book value and price to book (F21:G26), added up as the desk does
    g.text("F21", "Networth ")
    fld("G21", "financial.total_equity", F_CR, scale=CRORE, period_end=pat.period_end if pat is not None else None)
    g.text("F22", "fresh issue")
    if g.v.get("B6"):                                       # only a fresh issue adds to the company's net worth
        g.calc("G22", "=B6", ["B6"], lambda x: x, F_CR)
    else:
        g.calc("G22", "=B5", ["B5"], lambda x: x, F_CR)
        g.text("H22", "As the desk's working: the issue size (B5)", font=NOTE)
    g.text("F23", f"Expected Profit for FY {(fy + 1) % 100:02d}" if fy else "Expected Profit")
    g.calc("G23", "=G15", ["G15"], lambda x: x, F_CR)
    g.calc("G24", "=SUM(G21:G23)", ["G21", "G22", "G23"], lambda a, b, c: a + b + c, F_CR)
    g.text("F25", "Market Cap")
    g.text("F26", "Price to Book")
    g.text("H17", "Max Application ")
    g.text("K17", "Max value")
    g.text("H18", "Max Value")

    # shares by category at the upper band (A28:D37) and the full book (F28:K33)
    for ref, text in (("B28", "No. Of Shares"), ("D28", "In Crs"), ("F28", "Full Book Calculation"),
                      ("A29", "Issue Size (Equity Shares) @ upperband"), ("F29", "Particulars"), ("G29", "In Crs"),
                      ("H29", "% of Total Issue"), ("A30", "QIB @ upperband"), ("A31", "Anchor @ upperband"),
                      ("A32", "NIB"), ("A33", "  NIB2 @ upperband (Above Rs 10 Lacs)"),
                      ("A34", "  NIB1 @ upperband (Between Rs 2 To 10 Lacs) "), ("A35", "Retail @ upperband"),
                      ("A37", "Shareholder Reservation"), ("J29", "QIB"), ("J30", "Anchor"), ("J31", "QIB (TOTAL)"),
                      ("G37", "(Rs In Crs)")):
        g.text(ref, text)
    met("K31", "qib_portion_max", F_SH, U)
    fld("B31", "anchor.total_shares", F_SH)
    g.calc("K30", "=B31", ["B31"], lambda x: x, F_SH)
    g.calc("K29", "=K31-K30", ["K31", "K30"], lambda a, b: a - b, F_SH)
    anchor = g.v.get("B31") is not None                     # before the anchor day the QIB portion is still whole
    if anchor:
        g.calc("B30", "=K31-B31", ["K31", "B31"], lambda q, a: q - a, F_SH)
    else:
        g.calc("B30", "=K31", ["K31"], lambda q: q, F_SH)
        g.text("E30", "Anchor included: no anchor allocation filed yet", font=NOTE)
    parts = [row for row in (30, 31, 32, 35, 36, 37) if anchor or row != 31]

    def total(col: str, rows: list[int], fmt: str) -> None:
        refs = [f"{col}{row}" for row in rows]
        g.calc(f"{col}29", "=" + "+".join(refs), refs, lambda *xs: sum(xs, Decimal(0)), fmt)

    met("B33", "nib2_shares", F_SH, U)
    met("B34", "nib1_shares", F_SH, U)
    g.calc("B32", "=B33+B34", ["B33", "B34"], lambda a, b: a + b, F_SH)
    met("B35", "retail_portion_shares", F_SH, U)
    others = [f"B{row}" for row in parts if row != 37]
    g.calc("B37", f"=C5-({'+'.join(others)})", ["C5", *others], lambda t, *xs: t - sum(xs, Decimal(0)), F_SH)
    g.text("C38", "Shareholder reservation: the issue less every other category", font=NOTE)
    total("B", parts, F_SH)
    for row in (30, 31, 32, 33, 34, 35, 36, 37):
        g.calc(f"C{row}", f"=B{row}/B$29", [f"B{row}", "B29"], lambda a, b: a / b, F_PCT)
        if row == 36 and g.v.get("E19") is not None:
            g.calc("D36", "=B36*(B$19-E19)/10000000", ["B36", "B19", "E19"],
                   lambda s, p, d: s * (p - d) / CRORE, F_CR)
        else:
            g.calc(f"D{row}", f"=B{row}*B$19/10000000", [f"B{row}", "B19"], lambda s, p: s * p / CRORE, F_CR)
    total("C", parts, F_PCT)
    total("D", parts, F_CR)
    qib = r.field("issue.qib_pct")                          # 50% under Reg 6(1), 75% under Reg 6(2), as printed
    qs, an = _d(qib.value if qib is not None else cv["qib_share_of_net_issue"]), _d(cv["anchor_share_of_qib"])
    g.text("F30", f"QIB (Issue less reservations)*{pct_text(qs)}")
    g.calc("G30", f"=(D29-D36-D37)*{pct_text(qs)}", ["D29", "D36", "D37"], lambda t, e, s: (t - e - s) * qs, F_CR)
    g.text("F31", f"Anchor ({pct_text(an)} Of QIB)")
    g.calc("G31", f"=G30*{pct_text(an)}", ["G30"], lambda x: x * an, F_CR)
    g.text("F32", "Actual Anchor Allocation")
    fld("G32", "anchor.total_amount", F_CR, scale=CRORE)
    g.text("F33", "Full Book (Issue less reservations and anchor)")
    g.calc("G33", "=(D29-D36-G31-D37)", ["D29", "D36", "G31", "D37"], lambda t, e, a, s: t - e - a - s, F_CR)
    for row in (30, 31, 32, 33):
        g.calc(f"H{row}", f"=G{row}/D$29", [f"G{row}", "D29"], lambda a, b: a / b, F_PCT)

    # share capital, holding limits and market cap (A39:H42)
    hold = _d(assumptions.get("param.holding_limit", "0.01"))
    stat = _d(cv["statutory_holding_share"])
    g.text("D39", "No. of Shares")
    g.text("E39", " Crs")
    g.text("F38", "Pre issue Share Capital")
    g.calc("G38", "=B39*B23/10000000", ["B39", "B23"], lambda s, f: s * f / CRORE, F_CR)
    g.text("A40", "Post Issue Equity Shares")
    g.calc("B40", "=B39+C6", ["B39", "C6"], lambda a, b: a + b, F_SH)
    g.number("C40", hold, F_PCT)
    g.calc("D40", "=B40*C40", ["B40", "C40"], lambda a, b: a * b, F_SH)
    g.calc("E40", "=D40*B19", ["D40", "B19"], lambda a, b: a * b, F_INR)
    g.text("F39", "Post issue Share Capital")
    g.calc("G39", "=B40*B23/10000000", ["B40", "B23"], lambda s, f: s * f / CRORE, F_CR)
    g.calc("H39", "=G39*5%", ["G39"], lambda x: x * Decimal("0.05"), F_CR)
    g.text("F40", f"{pct_text(hold)} Post Issue capital")
    g.calc("G40", f"=G39*{pct_text(hold)}", ["G39"], lambda x: x * hold, F_CR)
    g.text("F41", "No. of FV Shares")
    g.calc("G41", "=G40/B23", ["G40", "B23"], lambda c, f: c / f, "0.0000000")
    g.text("F42", f"{pct_text(stat)} Post Issue capital")
    g.calc("G42", f"=G39*{pct_text(stat)}", ["G39"], lambda x: x * stat, F_CR)
    g.text("A41", "Post Issue Market Cap (In Crs)")
    g.calc("B41", "=B40*B19/10000000", ["B40", "B19"], lambda s, p: s * p / CRORE, F_CR)
    g.calc("G25", "=B41", ["B41"], lambda x: x, F_CR)
    g.calc("G26", "=G25/G24", ["G25", "G24"], lambda a, b: a / b, F_X)

    # full book size and the max application (A43:E43, H17:L18)
    g.text("A43", "Full Book Size")
    g.calc("B43", "=G33", ["G33"], lambda x: x, F_CR)
    g.text("C43", "(Total Issue (Less) Anchor Investors)")
    g.calc("E43", "=B43/D30", ["B43", "D30"], lambda a, b: a / b, F_X)
    g.calc("L17", "=B43*10000000", ["B43"], lambda x: x * CRORE, F_INR)
    g.calc("I17", "=L17/B19", ["L17", "B19"], lambda a, b: a / b, F_SH)
    g.calc("I18", "=L17/10000000", ["L17"], lambda x: x / CRORE, F_CR)

    # the application and its scenarios (A45:K50)
    g.text("A45", "Application ")
    g.text("B45", "(In Crs)")
    g.text("C45", "No. of Shares")
    g.text("D45", "% of Total Post Issue Shares)")
    g.link("B46", r.cell_of.get("case.amount_tested"), assumptions.get("case.amount_tested"), F_CR, scale=CRORE,
           missing="Not available: the application amount is the analyst's input")
    g.calc("C46", "=B46/B$19*10000000", ["B46", "B19"], lambda a, p: a * CRORE / p, F_SH)
    g.calc("D46", "=C46/B$40%", ["C46", "B40"], lambda s, t: s / (t / 100), F_X)
    g.text("I46", " Applied (Round off)")
    for row, times in enumerate(cv["application_scenarios"], start=47):
        g.number(f"A{row}", times)
        g.calc(f"B{row}", f"=B$46/A{row}", ["B46", f"A{row}"], lambda a, t: a / t, F_CR)
        g.calc(f"C{row}", f"=B{row}/B$19*10000000", [f"B{row}", "B19"], lambda a, p: a * CRORE / p, F_SH)
        g.calc(f"D{row}", f"=C{row}/B$40%", [f"C{row}", "B40"], lambda s, t: s / (t / 100), F_X)
    g.calc("F47", "=C47/B24", ["C47", "B24"], lambda s, lot: s / lot, F_X)
    g.calc("G47", "=ROUNDDOWN(F47,0)", ["F47"], lambda x: x.quantize(Decimal(1), rounding=ROUND_DOWN), F_SH)
    g.calc("I47", "=G47*B24", ["G47", "B24"], lambda a, b: a * b, F_SH)
    g.calc("J47", "=I47/100000", ["I47"], lambda x: x / LAKH, "0.0000")
    g.calc("K47", "=ROUNDDOWN(J47,2)", ["J47"], lambda x: q2(x, ROUND_DOWN), F_X)
    g.text("I49", " Applied FV (Round off)")
    g.calc("I50", "=I47*B23", ["I47", "B23"], lambda a, b: a * b, F_INR)
    g.calc("J50", "=I50/100000", ["I50"], lambda x: x / LAKH, "0.0000")
    g.calc("K50", "=ROUNDDOWN(J50,2)", ["J50"], lambda x: q2(x, ROUND_DOWN), F_X)

    _shareholding_block(g, r)
    _policy_block(g, r)
    _limits_block(g, r)
    for i, grade in enumerate(RATING_SCALE, start=108):
        g.text(f"E{i}", grade)
    g.ws.column_dimensions["A"].width = 44.5
    for col, w in {"B": 29.5, "C": 33.5, "D": 24, "E": 24.5, "F": 32, "G": 16, "H": 17, "I": 21.5, "J": 14,
                   "K": 14, "L": 16, "M": 14}.items():
        g.ws.column_dimensions[col].width = w


def _shareholding_block(g: Grid, r: Records) -> None:
    for ref, text in (("A62", "Shareholding of Promoters"), ("A66", "Shareholding of Public")):
        g.text(ref, text, bold=True)
    for ref, text in (("A63", "Pre Issue"), ("A64", "Post Issue"), ("A67", "Pre Issue"), ("A68", "Post Issue")):
        g.text(ref, text)
    pre = r.field("shareholding.promoter_pre_shares")
    g.link("B63", r.cell(pre), r.value(pre), F_SH)
    post = r.field("shareholding.promoter_post_shares")
    if post is not None:
        g.link("B64", r.cell(post), r.value(post), F_SH)
    else:                                                   # pre-issue holding less the shares promoters sell
        sold = r.field("issue.promoter_ofs_shares")
        ref = g.ext(r.cell(sold), r.value(sold))
        if ref is None:                                     # no offer for sale, or one stated as an amount
            left = r.metric("promoter_post_shares_derived", PriceBasis.UPPER)
            g.link("B64", r.cell(left), r.value(left), F_SH)
        else:
            g.calc("B64", f"=B63-{ref}", ["B63", ref], lambda a, b: a - _d(b), F_SH)
            g.text("D64", "Pre-issue holding less the promoters' offer for sale shares", font=NOTE)
    g.calc("C63", "=B63/B39", ["B63", "B39"], lambda a, b: a / b, F_PCT)
    g.calc("C64", "=B64/B40", ["B64", "B40"], lambda a, b: a / b, F_PCT)
    g.calc("B67", "=B39-B63", ["B39", "B63"], lambda a, b: a - b, F_SH)
    g.calc("B68", "=B40-B64", ["B40", "B64"], lambda a, b: a - b, F_SH)
    g.calc("C67", "=B67/B39", ["B67", "B39"], lambda a, b: a / b, F_PCT)
    g.calc("C68", "=B68/B40", ["B68", "B40"], lambda a, b: a / b, F_PCT)
    g.calc("F64", "=C63+C67", ["C63", "C67"], lambda a, b: a + b, F_PCT)
    g.calc("G64", "=B63+B67", ["B63", "B67"], lambda a, b: a + b, F_SH)
    g.calc("H64", "=G64=B39", ["G64", "B39"], lambda a, b: a == b)
    kind = r.field("issue.type")                            # a fresh issue dilutes the promoters: they sell nothing
    g.text("F65", "Promoter dilution" if kind is not None and kind.value == "fresh" else "Promoter Selling")
    g.calc("G65", "=C63-C64", ["C63", "C64"], lambda a, b: a - b, F_PCT)
    g.calc("F67", "=C64+C68", ["C64", "C68"], lambda a, b: a + b, F_PCT)
    g.calc("G67", "=B64+B68", ["B64", "B68"], lambda a, b: a + b, F_SH)
    g.calc("H67", "=G67=B40", ["G67", "B40"], lambda a, b: a == b)
    # promoter and public, before and after (G59:N61; the desk's post columns had broken links)
    for row, who, pre_ref, post_ref in ((59, "Promoter", "B63", "B64"), (60, "Public", "B67", "B68")):
        g.text(f"G{row}", who)
        g.text(f"H{row}", "Pre")
        g.text(f"L{row}", "Post")
        g.calc(f"I{row}", f"={pre_ref}", [pre_ref], lambda x: x, F_SH)
        g.calc(f"M{row}", f"={post_ref}", [post_ref], lambda x: x, F_SH)
        g.calc(f"N{row}", f"=M{row}-I{row}", [f"M{row}", f"I{row}"], lambda a, b: a - b, F_SH)
    g.text("G61", "TOTAL")
    g.calc("I61", "=SUM(I59:I60)", ["I59", "I60"], lambda a, b: a + b, F_SH)
    for row in (59, 60, 61):
        g.calc(f"J{row}", f"=I{row}/$I$61", [f"I{row}", "I61"], lambda a, b: a / b, F_PCT)
    g.calc("M61", "=SUM(M59:M60)", ["M59", "M60"], lambda a, b: a + b, F_SH)
    g.calc("N61", "=SUM(N59:N60)", ["N59", "N60"], lambda a, b: a + b, F_SH)
    g.text("J67", "Free Float (sell by promoter & Public)")
    g.calc("M67", "=C5/B40", ["C5", "B40"], lambda a, b: a / b, F_PCT)      # of the shares after the issue


def holding_texts(v: dict[str, Any], scenario_times: int, *, shares_from: str = "C47"
                  ) -> tuple[str | None, str | None]:
    """The desk's two sentences on the maximum holding, from the summary sheet's values (None if one is missing).
    The working quotes the shares at 25x unrounded (C47); the IC Note quotes them rounded down to lots (K47)."""
    need = ("G40", "G41", "B23", "B40", "B47", shares_from, "K50", "C40")
    if any(not isinstance(v.get(k), Decimal) for k in need):
        return None, None
    fv = v["B23"].normalize()
    shares = v[shares_from] if shares_from == "K47" else q2(v[shares_from] / LAKH)
    limit = (f"{pct_text(v['C40'])} post issue Capital: Rs {q2(v['G40'])} crs (Face Value) i.e "
             f"{q2(v['G41'])} crs shares of FV Rs.{fv:f} (Total Post Issue Shares – ({indian(v['B40'])})")
    allot = (f"Allotment of max Rs {q2(v['B47'])} cr will get us around max {shares} Lakh shares FV "
             f"{v['K50']} lakhs (FV Equity Shares of Rs {fv:f} each assuming oversubscription of {scenario_times} "
             f"times)")
    return limit, allot


def rating_text(r: Records) -> str | None:
    rec = r.field("issuer.credit_rating")
    if rec is None or not isinstance(rec.value, list) or not rec.value:
        return None
    long_term = [x for x in rec.value if isinstance(x, dict) and x.get("term") == "long"] or rec.value
    x = long_term[0]
    return f"{x.get('agency', '')} {x.get('text', '')}".strip() if isinstance(x, dict) else str(x)


def status_line(t: Any) -> str:
    return f"{t.status.value}: {t.status_reason}"


def _policy_block(g: Grid, r: Records) -> None:
    g.text("A52", "Investment Policy guidelines", bold=True)
    g.text("A53", "Particulars", bold=True)
    g.text("B53", "Investment Policy Guidelines", bold=True)
    g.calc("C53", "=B2", ["B2"], lambda x: x)
    for row, (lab, rule) in {54: ("Profitability", "R3"), 55: ("Maximum Holding of Equity Shares", "R5"),
                             56: ("Free Float of Equity Shares", "R4"), 57: ("RBI Defaulter List", "RBI_DEFAULTER"),
                             59: ("Credit Ratings", "R1")}.items():
        g.text(f"A{row}", lab)
        t = r.test(rule)
        g.text(f"B{row}", t.rule_description if t is not None else NA)
    t3 = r.test("R3")
    if t3 is not None and t3.status.value == "Pass" and isinstance(t3.actual_value, dict):
        g.text("C54", f"Profit for last {len(t3.actual_value)} years")
    else:
        g.text("C54", status_line(t3) if t3 is not None else NA)
    limit, allot = holding_texts(g.v, conventions()["application_scenarios"][0])
    if limit:
        g.text("B55", limit)
    g.text("C55", allot or NA)
    g.text("B56", "Minimum 10% post issue capital")
    g.calc("C56", "=M67", ["M67"], lambda x: x, F_PCT)
    t = r.test("RBI_DEFAULTER")
    g.text("B57", "Should not be in RBI’s defaulter’s list")
    g.text("C57", status_line(t) if t is not None else NA)
    t1, rating = r.test("R1"), rating_text(r)
    g.text("C59", f"{rating} ({t1.status.value})" if rating and t1 is not None else rating or NA)
    for ref in ("B54", "B55", "B56", "B57", "B59", "C54", "C55", "C57", "C59"):
        g.ws[ref].alignment = WRAP


def _limits_block(g: Grid, r: Records) -> None:
    for col, head in zip("ABCDEF", ("Limits", "Narration", "Amt (In Crs)", "Current exposure", "Available Limit",
                                    "Application Amt"), strict=True):
        g.text(f"{col}71", head, bold=True)
    pcr, nw = r.field("bank.paid_up_capital_reserves"), r.field("bank.net_worth")

    def limit_row(row: int, metric: str, base: Any, base_name: str) -> None:
        m = r.metric(metric)
        lim, b = Records.value(m), Records.value(base)
        if lim is not None and b:
            share = (_d(lim) / _d(b)).quantize(Decimal("0.0001"))
            g.text(f"B{row}", f"{pct_text(share)} of {base_name} ({crore_text(b)} crs)")
        else:
            g.na(f"B{row}")
        g.link(f"C{row}", r.cell(m), lim, F_CR, scale=CRORE)

    g.text("A72", "Regulatory Limit :  Direct Capital Market Exposure Limit: ")
    limit_row(72, "bank_limit_direct_cme", pcr, "Paidup capital & Reserves")
    g.text("A73", "Internal Limits : Mainboard")
    g.text("A74", "   -Single Scrip Exposure")
    limit_row(74, "bank_limit_single_ipo", nw, "Networth")
    g.text("A75", "   -Total Mainboard Exposure")
    limit_row(75, "bank_limit_mainboard_ipo", nw, "Networth")
    g.text("A76", "Internal Limits : SME")
    g.text("A77", "Investment Limit in IPO:")
    limit_row(77, "bank_limit_sme_ipo", nw, "Networth")

    # current exposure summary (A79 on): each group's total, its holdings beneath it, then the total
    g.text("A79", "Current Exposure Summary:", bold=True)
    g.text("A80", "Portfolio Exposure", bold=True)
    g.text("B80", "Amt In Crs", bold=True)
    held = r.field("bank.portfolio_holdings")
    rows = held.value if held is not None and isinstance(held.value, list) else None
    group_cell: dict[str, str] = {}
    row = 81
    if rows is not None:
        for name in GROUPS:
            items = [x for x in rows if isinstance(x, dict) and x.get("group") == name]
            head = row
            g.text(f"A{head}", name)
            for i, x in enumerate(items, start=1):
                g.text(f"A{head + i}", str(x.get("name", "")))
                g.number(f"B{head + i}", _d(x["amount"]) / CRORE, F_CR)
            if items:
                g.calc(f"B{head}", f"=SUM(B{head + 1}:B{head + len(items)})",
                       [f"B{head + i}" for i in range(1, len(items) + 1)], lambda *xs: sum(xs, Decimal(0)), F_CR)
            else:                                           # no holding listed: the group total from the file
                tot = r.field(GROUP_TOTALS[name]) if name in GROUP_TOTALS else None
                g.link(f"B{head}", r.cell(tot), r.value(tot), F_CR, scale=CRORE)
            group_cell[name] = f"B{head}"
            row = head + len(items) + 1
    else:
        tot, mb, sme = (r.field(k) for k in ("bank.cme_portfolio_tentative", "bank.cme_mainboard_ipo",
                                             "bank.cme_sme_ipo"))
        for i, name in enumerate(GROUPS):
            g.text(f"A{81 + i}", name)
        g.link("B82", r.cell(mb), r.value(mb), F_CR, scale=CRORE)
        g.link("B83", r.cell(sme), r.value(sme), F_CR, scale=CRORE)
        ref = g.ext(r.cell(tot), r.value(tot))
        if ref:
            g.calc("B81", f"={ref}/10000000-B82-B83", [ref, "B82", "B83"], lambda t, a, b: _d(t) / CRORE - a - b,
                   F_CR)
        else:
            g.na("B81")
        g.text("C81", "Portfolio total less the IPO holdings (the exposure file lists no holdings)", font=NOTE)
        group_cell = dict(zip(GROUPS, ("B81", "B82", "B83"), strict=True))
        row = 84
    e, m, s = (group_cell[x] for x in GROUPS)
    g.text(f"A{row}", "Total", bold=True)
    g.calc(f"B{row}", f"={e}+{m}+{s}", [e, m, s], lambda a, b, c: a + b + c, F_CR)
    total = f"B{row}"
    g.text(f"A{row + 1}", "*Portfolio Tentative Exposure details")

    g.calc("D72", f"={total}", [total], lambda x: x, F_CR)
    g.calc("E72", "=C72-D72", ["C72", "D72"], lambda a, b: a - b, F_CR)
    g.calc("F72", "=B46", ["B46"], lambda x: x, F_CR)
    g.calc("E74", "=C74-N(D74)", ["C74"], lambda a: a, F_CR)
    g.calc("F74", "=F72", ["F72"], lambda x: x, F_CR)
    g.calc("D75", f"={m}", [m], lambda x: x, F_CR)
    g.calc("E75", "=C75-D75", ["C75", "D75"], lambda a, b: a - b, F_CR)
    g.calc("F75", "=F72", ["F72"], lambda x: x, F_CR)
    g.text("H75", "Remain Exposure")
    g.calc("I75", "=E75-F75", ["E75", "F75"], lambda a, b: a - b, F_CR)
    g.calc("D77", f"={s}", [s], lambda x: x, F_CR)
    g.calc("E77", "=C77-D77", ["C77", "D77"], lambda a, b: a - b, F_CR)
    g.text("F77", "NA")
    g.calc("F46", "=B46=F72", ["B46", "F72"], lambda a, b: a == b)


# --- IPO working ---------------------------------------------------------------------------------------------------
def _working(g: Grid, s: Grid, assumptions: dict[str, Decimal]) -> None:  # noqa: PLR0915
    cv = conventions()

    def summary(ref: str) -> str:
        out = f"'{SUMMARY}'!{ref}"
        g.v[out] = s.v.get(ref)
        return out

    g.text("A1", "Work-Sheet: ", bold=True)
    name = summary("B2")
    g.calc("B1", f"={name}", [name], lambda x: x)
    for col, head in zip("BCDE", ("No of Shrs", "Total Amt", "Bid Margin", "Issue Price"), strict=True):
        g.text(f"{col}2", head, bold=True)
    g.text("A3", "Appln for")
    shares, price = summary("C46"), summary("B19")
    g.calc("B3", f"={shares}", [shares], lambda x: x, F_SH)
    g.calc("E3", f"={price}", [price], lambda x: x, F_INR)
    g.calc("C3", "=B3*E3", ["B3", "E3"], lambda a, b: a * b, F_INR)
    g.calc("D3", "=C3", ["C3"], lambda x: x, F_INR)

    # IPO Summary D2:E2, "Under Max Application": the application's shares within the max application
    s.text("D2", "Under Max Application ")
    s.v[f"'{WORKING}'!B3"] = g.v.get("B3")
    s.calc("E2", f"='{WORKING}'!B3<=I17", [f"'{WORKING}'!B3", "I17"], lambda a, b: a <= b)

    # funding rates: the reviewer's (or the analyst's assumptions), never assumed
    g.pending_guard = "COUNT($B$4:$B$5)<2"
    g.text("A4", "Cost of Borrowing through TREPS")
    g.text("A5", "Less  Interest Rate of Bank FD for 7 days")
    for ref, key in (("B4", "funding.treps_rate"), ("B5", "funding.fd_rate_7d")):
        cell = g.ws[ref]
        cell.protection = Protection(locked=False)
        cell.fill = INPUT_FILL
        cell.number_format = F_PCT
        rate = assumptions.get(key)
        if rate is not None:
            cell.value = _d(rate)
            g.v[ref] = _d(rate)
        else:
            g.v[ref] = PENDING
    g.text("C4", "Reviewer input (yellow): rate a year. Until both rates are entered, every cost and return is "
                 "Pending", font=NOTE)
    g.text("A6", "Cost of Fds")
    g.calc("B6", "=B4-B5", ["B4", "B5"], lambda a, b: a - b, F_PCT)
    g.text("A8", "Time to Listing")
    g.text("A9", "(No. of days)")
    listing, close = summary("B13"), summary("B11")
    g.calc("B8", f"={listing}-{close}", [listing, close], lambda a, b: Decimal((a - b).days), F_DAYS)

    fd, ca = _d(cv["fd_placement_share"]), _d(cv["current_account_share"])
    ca_days, ann, year = int(cv["current_account_days"]), int(cv["annualise_days"]), int(cv["days_in_year"])
    g.text("A11", "Cost of Funds", bold=True)
    g.text("A12", "For placement in FD (90% of Investment)")
    g.text("F12", f"As the desk's working: the formula places {pct_text(fd)} in the FD", font=NOTE)
    g.calc("B12", f"=D3*{pct_text(fd)}", ["D3"], lambda x: x * fd, F_INR)
    g.calc("D12", f"=B12*B6*B8/{year}", ["B12", "B6", "B8"], lambda a, rt, d: a * rt * d / year, F_INR)
    g.text("A13", "Current Account")
    g.calc("B13", f"=C3*{pct_text(ca)}", ["C3"], lambda x: x * ca, F_INR)
    g.calc("D13", f"=B13*B4*{ca_days}/{year}", ["B13", "B4"], lambda a, rt: a * rt * ca_days / year, F_INR)
    g.text("A14", "Total ")
    g.calc("B14", "=B12+B13", ["B12", "B13"], lambda a, b: a + b, F_INR)
    g.calc("D14", "=D12+D13", ["D12", "D13"], lambda a, b: a + b, F_INR)
    g.text("A16", "(on Bid Margin)")
    g.text("A17", "Total Outlay", bold=True)
    g.calc("D17", "=D3+D14", ["D3", "D14"], lambda a, b: a + b, F_INR)

    g.text("A19", "Allotment  on Prorata basis expected :", bold=True)
    g.text("C20", "Number  of  Times  subscription  under  QIB   Category ")
    for ref, text in (("A22", "No.of times"), ("A24", "Pro Rata Allot. (No of Shares)"),
                      ("A25", "Pro Rata Allot. (Amt)"), ("A27", "Profit / per shr"), ("A30", "Price / per shr "),
                      ("A34", "(on pro rata allot)"), ("A36", "Cost of Funds")):
        g.text(ref, text)
    for ref, text in (("A26", "Expected Listing Premium"), ("A29", "Expected Listing Price"),
                      ("A33", "Expected Return"), ("A38", "Expected Return (Net of cost)"),
                      ("A40", "% Return(Annld.) ")):
        g.text(ref, text, bold=True)
    gmp = summary("B25")
    g.calc("B27", f"={gmp}", [gmp], lambda x: x, F_INR)
    g.calc("B28", "=B27/E3", ["B27", "E3"], lambda a, b: a / b, F_PCT)
    g.calc("B30", "=E3+B27", ["E3", "B27"], lambda a, b: a + b, F_INR)
    g.text("C41", f"As the desk's working: annualised over {ann} days", font=NOTE)
    for col, times in zip("CDEFG", cv["qib_subscription_times"], strict=True):
        g.number(f"{col}22", times)
        g.calc(f"{col}24", f"=B$3/{col}22", ["B3", f"{col}22"], lambda a, t: a / t, F_SH)
        g.calc(f"{col}25", f"={col}24*$E$3", [f"{col}24", "E3"], lambda a, p: a * p, F_INR)
        g.calc(f"{col}33", f"={col}24*$B$27", [f"{col}24", "B27"], lambda a, p: a * p, F_INR)
        g.calc(f"{col}36", "=$D$12", ["D12"], lambda x: x, F_INR)
        g.calc(f"{col}38", f"={col}33-{col}36", [f"{col}33", f"{col}36"], lambda a, b: a - b, F_INR)
        g.calc(f"{col}40", f"={col}38/($D$17*({ann}/{year}))", [f"{col}38", "D17"],
               lambda n, o: n / (o * Decimal(ann) / year), F_PCT)

    # the subscription table the desk fills after the issue closes (labels; the cells open for the reviewer)
    for col, head in zip("IJKL", ("Category", "No. of Equity Shares", "Amount (Rs crs)", "No. of times subscribed"),
                         strict=True):
        g.text(f"{col}1", head, bold=True)
    for row, cat in enumerate(("QIB", "NII", "Retail", "Employee", "Overall"), start=2):
        g.text(f"I{row}", cat)
        for col in "JKL":
            g.ws[f"{col}{row}"].protection = Protection(locked=False)
            g.ws[f"{col}{row}"].fill = INPUT_FILL
    g.ws.freeze_panes = "C3"
    g.ws.column_dimensions["A"].width = 43.5
    for col, w in {"B": 22.2, "C": 18.3, "D": 17.8, "E": 18, "F": 15.3, "G": 15.8, "I": 16.8, "J": 18,
                   "K": 16, "L": 20}.items():
        g.ws.column_dimensions[col].width = w
