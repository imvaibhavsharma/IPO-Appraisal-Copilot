"""
The IC Note's sections in the DCM desk's own layout (the bank's expected IC Note for UC2, a format reference only):
the memo box, the executive summary, the limits, current exposure, proposal, investment policy and regulatory
tables, the sign-off and Annexure 1, each with the desk's headings, rows and wording.

- Every figure is read from bank_sheets.values (the IPO Working's "IPO Summary" sheet, computed in Python from the
  frozen records), so the note and the workbook print the same number; a cell whose record is missing prints
  "Not available" and is listed under the table with the [Not available] tag, never a guess.
- Under each table a grey line cites the records' documents and pages and tags the table Extracted and Calculated.
- Prose the desk writes from the RHP (the business, the biographies, the products) is a reviewer box with the RHP
  pages to read; the system writes no prose. The strengths and strategies are the RHP's own headings, cited.
- Where the desk's expected note has a slip (a peer's RoNW repeating its EPS, directors' titles that differ from the
  RHP), the note prints the RHP's value.

Inputs:   Frozen case version, documents, the sheet values, the template section spec
Outputs:  paragraphs and tables in the note; per section the records used, its tags and its gaps
Tests:    tests/test_ic_note_bank.py
Design:   docs/design.md §4.9
Status:   done (see docs/file-ownership.md)
"""

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal
from typing import Any

from docx.shared import Pt, RGBColor

from app.models.enums import Availability, PeriodType, ReportingBasis
from app.pipeline.s5_validate.availability import primary_basis
from app.pipeline.s8_generate.bank_sheets import (
    CRORE,
    SUMMARY,
    Records,
    conventions,
    crore_text,
    holding_texts,
    indian,
    pct_text,
    status_line,
)
from app.pipeline.s8_generate.excel_working import clean_text

GREY = RGBColor(0x80, 0x80, 0x80)
NA = "Not available"


@dataclass
class Ctx:
    """What every builder reads: the frozen records, the documents, the IPO Summary values, the evidence pages."""
    frozen: Any
    docs: dict[Any, Any]
    v: dict[str, Any]
    issuer: str
    evidence: dict[str, list[dict[str, Any]]]
    memo: dict[str, str]
    memo_date: Any
    conclusion: str
    r: Records = field(init=False)

    def __post_init__(self) -> None:
        self.r = Records(self.frozen, {})


@dataclass
class Out:
    """One section's records, tags and gaps (the IC Note Section record keeps them)."""
    fields: list[Any] = field(default_factory=list)
    metrics: list[Any] = field(default_factory=list)
    tags: set[str] = field(default_factory=set)
    gaps: list[str] = field(default_factory=list)

    def use(self, ctx: Ctx, fields: tuple[str, ...] = (), metrics: tuple[str, ...] = ()) -> None:
        for k in fields:
            f = ctx.r.field(k)
            if f is not None and f not in self.fields:
                self.fields.append(f)
        for k in metrics:
            m = ctx.r.metric(k)
            if m is not None and m not in self.metrics:
                self.metrics.append(m)


# --- formatting (display only; stored values are never rounded) -----------------------------------------------------
def _d(x: Any) -> Decimal | None:
    return x if isinstance(x, Decimal) else None


def amt(x: Any) -> str:
    """A crore amount from the IPO Summary sheet as its cell shows it (2 decimals, rounded): 3,994.60."""
    d = _d(x)
    return NA if d is None else f"{d.quantize(Decimal('0.01'), ROUND_HALF_UP):,.2f}"


def crore(x: Any) -> str:
    """A crore amount the desk writes into its note (financials, regulatory limits): cut at 2 decimals, the desk's
    crore rule (calculations.yaml: crore, truncate)."""
    d = _d(x)
    return NA if d is None else f"{d.quantize(Decimal('0.01'), ROUND_DOWN):,.2f}"


def amt_signed(x: Any) -> str:
    d = _d(x)
    if d is None:
        return NA
    s = crore(abs(d))
    return f"({s})" if d < 0 else s


def pct2(x: Any, signed: bool = False) -> str:
    d = _d(x)
    if d is None:
        return NA
    s = f"{abs(d * 100).quantize(Decimal('0.01'), ROUND_HALF_UP)}%"
    return f"({s})" if signed and d < 0 else (f"-{s}" if d < 0 else s)


def num2(x: Any) -> str:
    d = _d(x)
    return NA if d is None else f"{d.quantize(Decimal('0.01'), ROUND_HALF_UP)}"


def plain(x: Any) -> str:
    """5.00 -> 5, 2 -> 2 (a face value or a count as the desk writes it)."""
    d = _d(x)
    return NA if d is None else f"{d.normalize():f}"


def ordinal(d: date) -> str:
    n = d.day
    suffix = "th" if 11 <= n % 100 <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def long_date(d: Any) -> str:
    """17th October 2026."""
    if isinstance(d, datetime):
        d = d.date()
    return f"{ordinal(d)} {d:%B %Y}" if isinstance(d, date) else NA


def short_date(d: Any) -> str:
    """30th Sep 2026."""
    return f"{ordinal(d)} {d:%b %Y}" if isinstance(d, date) else ""


# --- docx helpers -----------------------------------------------------------------------------------------------------
def _tag(par: Any, tag: str) -> None:
    run = par.add_run(f"  [{tag}]")
    run.font.size, run.font.color.rgb = Pt(7), GREY


def _grey(par: Any, text: str, size: int = 8, italic: bool = False) -> Any:
    run = par.add_run(text)
    run.font.size, run.font.color.rgb, run.italic = Pt(size), GREY, italic
    return run


def table(doc: Any, rows: list[list[str]], header: bool = True, bold_first_col: bool = False) -> Any:
    t = doc.add_table(rows=0, cols=max(len(r) for r in rows))
    t.style = "Table Grid"
    for i, row in enumerate(rows):
        cells = t.add_row().cells
        for j, text in enumerate(row):
            cells[j].text = ""
            run = cells[j].paragraphs[0].add_run(clean_text(text))
            run.bold = (header and i == 0) or (bold_first_col and j == 0)
    return t


def reviewer_box(doc: Any, prompt: str, out: Out) -> None:
    box = doc.add_table(rows=1, cols=1)
    box.style = "Table Grid"
    cell = box.rows[0].cells[0]
    cell.text = ""
    r = cell.paragraphs[0].add_run(f"{prompt} To be written by the reviewer.")
    r.italic, r.font.color.rgb = True, GREY
    _tag(cell.paragraphs[0], "Reviewer judgement")
    out.tags.add("Reviewer judgement")


def cite(rec: Any, docs: dict[Any, Any]) -> str:
    from app.pipeline.s8_generate.ic_note import _cite

    return _cite(rec, docs)


def trail(doc: Any, ctx: Ctx, out: Out, calculated: bool = True) -> None:
    """The grey source line under a table, and one [Not available] line per gap."""
    src = sorted({cite(f, ctx.docs) for f in out.fields if f.value is not None} - {""})
    par = doc.add_paragraph()
    _grey(par, "Sources: " + ("; ".join(src) if src else "the records below") +
          ("; figures computed by the system from them, as on the IPO Working's IPO Summary sheet" if calculated
           else ""), 7)
    if src:
        _tag(par, "Extracted")
        out.tags.add("Extracted")
    if calculated:
        _tag(par, "Calculated")
        out.tags.add("Calculated")
    for gap in out.gaps:
        _tag(doc.add_paragraph(clean_text(f"{gap}: Not available")), "Not available")


def pages(ctx: Ctx, names: list[str]) -> str:
    from app.pipeline.s8_generate.ic_note import DOC_SHORT, _pages

    parts = []
    for name in names:
        refs = ctx.evidence.get(name, [])
        if refs:
            d = next((x for x in ctx.docs.values() if str(x.id) == str(refs[0]["document_id"])), None)
            short = DOC_SHORT.get(d.doc_type.value, d.doc_type.value) if d is not None else "RHP"
            parts.append(f"{name}, {short} p. {_pages(refs)}")
    return "; ".join(parts) if parts else "the offer document"


def val(ctx: Ctx, out: Out, ref: str, label: str, fmt: Any = amt) -> str:
    x = ctx.v.get(ref)
    if x is None:
        out.gaps.append(label)
        return NA
    return fmt(x)


# --- the desk's sections ----------------------------------------------------------------------------------------------
def memo(doc: Any, ctx: Ctx, spec: dict[str, Any], out: Out) -> None:
    table(doc, [["Date", long_date(ctx.memo_date)], ["To", ctx.memo.get("to", "")],
                ["From", ctx.memo.get("from", "")],
                ["Subject", f"Approval for investment in IPO of {ctx.issuer}"]], header=False, bold_first_col=True)
    out.tags.add("Template")


def exec_summary(doc: Any, ctx: Ctx, spec: dict[str, Any], out: Out) -> None:
    cv, v, r = conventions(), ctx.v, ctx.r
    out.use(ctx, ("issuer.legal_name", "issuer.nse_symbol", "issuer.industry", "issuer.promoters",
                  "issuer.registered_office", "issue.ofs_shares", "issue.face_value", "issue.qib_pct", "issue.nib_pct",
                  "issue.retail_pct", "issue.price_band_lower", "issue.price_band_upper", "issue.lot_size",
                  "issue.bid_open", "issue.bid_close", "issue.brlms", "issue.listing_exchanges", "issue.objects",
                  "financial.pat", "shareholding.pre_issue_shares"),
            ("fresh_issue_shares",))

    def text_of(key: str, label: str) -> str:
        f = r.field(key)
        if f is None:
            out.gaps.append(label)
            return NA
        return "\n".join(str(x) for x in f.value) if isinstance(f.value, list) else str(f.value)

    symbol = r.field("issuer.nse_symbol")
    issuer = ctx.issuer + (f" ({symbol.value})" if symbol is not None else "")
    fv = plain(v.get("B23"))

    def offered(ref: str, amount_key: str) -> str:
        """A part of the offer in shares; where the offer document states an amount, that too (the shares then
        follow from the upper price)."""
        n, amount = v.get(ref), r.field(amount_key)
        shares = f"{NA if n is None else 'NIL' if n == 0 else indian(n)} Equity Shares of face value of ₹ {fv} each"
        return shares if amount is None else f"{shares}, aggregating up to ₹ {crore_text(amount.value)} Crs"

    lines = [
        f"Fresh issue of up to {offered('C6', 'issue.fresh_issue_amount')}",
        f"OFS issue of up to {offered('C7', 'issue.ofs_amount')}",
        f"Total Issue Size: ₹ {val(ctx, out, 'B5', 'Total issue size')} Crs at upper end of the issue.",
        f"QIB {pct_text(v['H2']) if v.get('H2') is not None else NA} (of which reserved "
        f"{pct_text(cv['qib_mf_share'])} for MF); NIB {pct_text(v['H3']) if v.get('H3') is not None else NA}; "
        f"Retail {pct_text(v['H4']) if v.get('H4') is not None else NA}",
        f"Price Band ₹ {plain(v.get('B18'))}- ₹ {plain(v.get('B19'))} per share Equity Share of Face Value "
        f"Rs. {fv}/-",
        f"Margin Money: {pct_text(cv['margin_money'])}   Lot for Application: {plain(v.get('B24'))} shares",
    ]
    for ref, label in (("C6", "Fresh issue shares"), ("C7", "Offer for sale shares"), ("B18", "Price band"),
                       ("B24", "Lot size"), ("H2", "Category split")):
        if v.get(ref) is None:
            out.gaps.append(label)
    pat = r.field("financial.pat", full_year=True)
    fy = f"FY{pat.period_end.year % 100:02d}" if pat is not None and pat.period_end else "FY"
    eps = f"EPS: Rs {val(ctx, out, 'B20', 'EPS', num2)} basis Annualised {fy} P/E: " \
          f"{val(ctx, out, 'B21', 'P/E at the upper band', num2)} / {val(ctx, out, 'B22', 'P/E at the lower band', num2)}"
    opens, closes = v.get("B10"), v.get("B11")
    if not (isinstance(opens, date) and isinstance(closes, date)):
        out.gaps.append("Issue dates")
    when = f"{long_date(opens)} – {long_date(closes)}"
    ex = r.field("issue.listing_exchanges")
    listing = f"To be Listed at {'/'.join(sorted(ex.value))}" if ex is not None and isinstance(ex.value, list) \
        else NA
    if ex is None:
        out.gaps.append("Listing exchanges")
    objects = r.field("issue.objects")
    # "(i) achieve the benefits of listing ..." follows "to"; a numbered list of headings stands on its own
    to = "to " if objects is not None and re.match(r"\W*(?:\(?[ivx]+\)\s*)?[a-z]", str(objects.value)) else ""
    obj = f"The objects of the offer are: {to}{objects.value}" if objects is not None else NA
    if objects is None:
        out.gaps.append("Objects of the offer")
    industry = text_of("issuer.industry", "Industry")
    table(doc, [
        ["Issuer", issuer],
        ["Sector / Industry / Date of Inc.", f"{industry[:1].upper()}{industry[1:]} (date of incorporation: see "
                                             f"the RHP's history section)"],
        ["Business", f"For the reviewer: the business in brief, from {pages(ctx, spec.get('evidence', []))}."],
        ["Promoter/s", text_of("issuer.promoters", "Promoters")],
        ["Reg. Office & Corp Office", text_of("issuer.registered_office", "Registered office")],
        ["Present Issue – Details", "\n".join(lines)],
        ["EPS & P/E Ratio", eps],
        ["Date of Issue Opening / Closure", when],
        ["Lead Manager / Book Runner", text_of("issue.brlms", "Book running lead managers")],
        ["Underwritten by", "For the reviewer: the underwriters named in the RHP's underwriting section"],
        ["Listing Proposed", listing],
        ["Objects of Issue", obj],
    ], header=False, bold_first_col=True)
    trail(doc, ctx, out)
    out.tags.add("Reviewer judgement")


def promoter_bg(doc: Any, ctx: Ctx, spec: dict[str, Any], out: Out) -> None:
    out.use(ctx, ("issuer.promoters", "issuer.directors"))
    directors = ctx.r.field("issuer.directors")
    promoters = ctx.r.field("issuer.promoters")
    names = list(promoters.value) if promoters is not None else []
    for d in directors.value if directors is not None else []:
        if isinstance(d, dict) and d.get("name") not in names:
            names.append(d["name"])
    roles = {d.get("name"): d.get("designation") for d in (directors.value if directors is not None else [])
             if isinstance(d, dict)}
    for name in names:
        par = doc.add_paragraph()
        par.add_run(clean_text(name)).bold = True
        if roles.get(name):
            par.add_run(clean_text(f" is the {roles[name].rstrip('*#^ ')} of the Company."))
        _tag(par, "Extracted")
    if not names:
        out.gaps.append("Promoters and directors")
    trail(doc, ctx, out, calculated=False)
    reviewer_box(doc, f"{spec['judgement']} Pages: {pages(ctx, spec.get('evidence', []))}.", out)


def background(doc: Any, ctx: Ctx, spec: dict[str, Any], out: Out) -> None:
    where = pages(ctx, spec.get("evidence", []))
    reviewer_box(doc, f"The company's background (incorporation, what it makes, where it sells), from {where}.", out)
    doc.add_paragraph().add_run("Products:").bold = True
    reviewer_box(doc, f"The product lines, one line each, from {pages(ctx, ['Our business'])}.", out)
    doc.add_paragraph().add_run("Business Overview").bold = True
    reviewer_box(doc, f"The business overview (market position, customers, deployments), from {where}.", out)


def _headings(doc: Any, ctx: Ctx, out: Out, key: str, label: str) -> bool:
    f = ctx.r.field(key)
    if f is None or not isinstance(f.value, list) or not f.value:
        out.gaps.append(f"{label} (the RHP's headings were not read)")
        return False
    out.fields.append(f)
    for item in f.value:
        par = doc.add_paragraph(clean_text(str(item.get("text", ""))), style="List Bullet")
        par.runs[0].bold = True
        _tag(par, "Extracted")
    first, last = f.value[0]["page_index"] + 1, f.value[-1]["page_index"] + 1
    par = doc.add_paragraph()
    _grey(par, f"Source: {cite(f, ctx.docs)} (Our Business; the RHP's own headings, PDF pages {first}-{last})", 7)
    out.tags.add("Extracted")
    return True


def strengths(doc: Any, ctx: Ctx, spec: dict[str, Any], out: Out, narrative: Any = None) -> None:
    from app.pipeline.s8_generate.ic_note import _narrative

    have = _headings(doc, ctx, out, "issuer.strengths", "Competitive strengths")
    for gap in out.gaps:
        _tag(doc.add_paragraph(clean_text(f"{gap}: Not available")), "Not available")
    printed = narrative is not None and (narrative.locked is not None or narrative.printed)
    if printed or not have:
        doc.add_paragraph().add_run("In brief (AI narrative, cited and checked):").italic = True
        _narrative(doc, narrative)
    else:
        why = narrative.note if narrative is not None else "no AI narrative in this run"
        _grey(doc.add_paragraph(), clean_text(f"AI elaboration not generated ({why}); the RHP's headings above are "
                                              f"the strengths as the issuer states them."), 7, italic=True)
    out.tags.add("AI narrative")


def strategies(doc: Any, ctx: Ctx, spec: dict[str, Any], out: Out) -> None:
    if not _headings(doc, ctx, out, "issuer.strategies", "Key business strategies"):
        for gap in out.gaps:
            _tag(doc.add_paragraph(clean_text(f"{gap}: Not available")), "Not available")
        reviewer_box(doc, f"The issuer's strategies as the RHP states them, from "
                          f"{pages(ctx, spec.get('evidence', []))}.", out)


def limits(doc: Any, ctx: Ctx, spec: dict[str, Any], out: Out) -> None:
    v = ctx.v
    out.use(ctx, ("bank.paid_up_capital_reserves", "bank.net_worth", "bank.cme_portfolio_tentative",
                  "bank.cme_mainboard_ipo", "bank.cme_sme_ipo", "bank.portfolio_holdings"),
            ("bank_limit_direct_cme", "bank_limit_single_ipo", "bank_limit_mainboard_ipo", "bank_limit_sme_ipo"))
    labels = {72: "Direct capital market exposure limit", 74: "Single scrip limit", 75: "Total main-board limit",
              77: "SME IPO limit"}

    def row(n: int, label: str, current: bool = True, application: bool = True) -> list[str]:
        narration = v.get(f"B{n}") if isinstance(v.get(f"B{n}"), str) and v.get(f"B{n}") != NA else None
        if narration is None:
            out.gaps.append(labels[n])
        return [label, narration or NA, val(ctx, out, f"C{n}", labels[n]),
                val(ctx, out, f"D{n}", f"{labels[n]}: current exposure") if current else "",
                val(ctx, out, f"E{n}", f"{labels[n]}: available"),
                (val(ctx, out, f"F{n}", "Application amount") if application else "NA")]

    rows = [["Limits", "Narration", "Amt (In Crs)", "Current exposure", "Available Limit", "Application Amt"],
            row(72, "Regulatory Limit: Direct Capital Market Exposure Limit:"),
            ["Internal Limits: Mainboard", "", "", "", "", ""],
            row(74, "-Single Scrip Exposure", current=False),
            row(75, "-Total Mainboard Exposure"),
            ["Internal Limits: SME", "", "", "", "", ""],
            row(77, "Investment Limit in IPO:", application=False)]
    out.gaps = list(dict.fromkeys(out.gaps))
    table(doc, rows)
    trail(doc, ctx, out)


def exposure(doc: Any, ctx: Ctx, spec: dict[str, Any], out: Out) -> None:
    v = ctx.v
    out.use(ctx, ("bank.portfolio_holdings", "bank.cme_portfolio_tentative", "bank.cme_mainboard_ipo",
                  "bank.cme_sme_ipo"))
    rows = [["Portfolio Exposure *", "Amt In Crs"]]
    n = 81
    while n < 200:
        name = v.get(f"A{n}")
        if not isinstance(name, str):
            break
        rows.append([name.strip(), val(ctx, out, f"B{n}", f"Current exposure: {name.strip()}")])
        if name.strip() == "Total":
            break
        n += 1
    t = table(doc, rows)
    groups = {"Existing equity", "Main Board IPO", "SME IPO", "Total"}
    for row in t.rows[1:]:
        if row.cells[0].text in groups:
            for c in row.cells:
                for run in c.paragraphs[0].runs:
                    run.bold = True
    doc.add_paragraph("*Portfolio Tentative Exposure details")
    if isinstance(v.get("C81"), str):
        _grey(doc.add_paragraph(), clean_text(v["C81"]), 7, italic=True)
    trail(doc, ctx, out)


def proposal(doc: Any, ctx: Ctx, spec: dict[str, Any], out: Out) -> None:
    v, cv = ctx.v, conventions()
    out.use(ctx, ("issue.price_band_upper", "issue.refund_date", "issue.bid_close", "issue.listing_date",
                  "valuation.gmp_per_share", "anchor.total_shares"), ("qib_portion_max",))
    times = cv["application_scenarios"][:2]
    # D30 is the QIB portion less the anchor's part, or the whole of it until an anchor allocation is filed
    qib = v["D30"] + (v.get("D31") or 0) if isinstance(v.get("D30"), Decimal) else None
    listing = v.get("B13")
    if not isinstance(listing, date):
        out.gaps.append("Listing date")
    gmp, prem = v.get("B25"), v.get("C25")
    if gmp is None:
        out.gaps.append("Grey market premium (the reviewer's input, unofficial)")
    loss = v.get("D22")
    stop = pct_text((loss / v["B19"]).quantize(Decimal("0.0001"))) if isinstance(loss, Decimal) and v.get("B19") \
        else NA
    table(doc, [
        ["Amount Reserved under QIB Investors", f"Rs {amt(qib)} crs (QIB portion with anchor, at the upper price)"
            if qib is not None else NA],
        ["Present Investment proposal", f"{val(ctx, out, 'B46', 'Application amount')} Crs"],
        ["Amount to be Blocked for No of days", f"{plain(v.get('B14'))} days"],
        ["Tentative Date of Listing of Shares", f"{listing:%d-%m-%Y}" if isinstance(listing, date) else NA],
        ["Expected Oversubscription under QIB", f"{times[0]} times - {times[1]} times"],
        ["Expected Allotment", f"Rs {val(ctx, out, 'B47', 'Expected allotment')} crores - "
                               f"Rs {val(ctx, out, 'B48', 'Expected allotment')} crores"],
        ["Expected Listing Premium per share", f"Around Rs. ₹ {plain(gmp)} (~{pct2(prem)} Premium)"
            if gmp is not None else "Not available: the grey market premium is the reviewer's input"],
        [f"Stop Loss Limit per share ({stop} of Issue Price)", f"Rs. {val(ctx, out, 'D22', 'Stop loss', num2)}"],
    ], header=False, bold_first_col=True)
    if qib is None:
        out.gaps.append("QIB portion")
    if v.get("B14") is None:
        out.gaps.append("Days money blocked")
    out.gaps = list(dict.fromkeys(out.gaps))
    trail(doc, ctx, out)


def guideline(t: Any) -> str:
    """The policy's guideline as the desk words it, from the rule's own threshold (never a typed figure); the rule's
    description where its operator has no such wording."""
    th = t.threshold if isinstance(t.threshold, dict) else {}
    op, value = th.get("operator"), th.get("value")
    if op == "rating_at_least" and th.get("rating"):
        outlook = " / ".join(x.lower() for x in th.get("outlook_in") or ()) or "any"
        return f"Minimum “{th['rating']}” with {outlook} outlook"
    if op in ("gte", "lte") and value is not None:
        word = "Minimum" if op == "gte" else "Maximum"
        if th.get("unit") == "INR":
            return f"{word} Rs. {crore_text(Decimal(str(value)))} crs"
        return f"{word} {pct_text(Decimal(str(value)))} post issue capital"
    if t.rule_id == "RBI_DEFAULTER":
        return "Should not be in RBI’s defaulter’s list"
    return t.rule_description


def policy(doc: Any, ctx: Ctx, spec: dict[str, Any], out: Out) -> None:
    from app.pipeline.s8_generate.ic_note import _tests_table

    v, r = ctx.v, ctx.r
    out.use(ctx, ("issuer.credit_rating", "shareholding.pre_issue_shares", "issue.face_value"),
            ("market_cap_post_issue", "free_float_post_issue"))
    limit, allot = holding_texts(v, conventions()["application_scenarios"][0], shares_from="K47")
    if allot is None:
        out.gaps.append("Maximum allotment")

    def desc(rule: str) -> str:
        t = r.test(rule)
        return guideline(t) if t is not None else NA

    def got(rule: str, text: str) -> str:
        t = r.test(rule)
        return f"{text} ({t.status.value})" if t is not None else text

    cap = v.get("B41")
    if cap is None:
        out.gaps.append("Post-issue market cap")
    rbi = r.test("RBI_DEFAULTER")
    table(doc, [
        ["Particulars", "Investment Policy Guidelines", ctx.issuer],
        ["Issuer Long term rating", desc("R1"), clean_text(str(v.get("C59") or NA))],
        ["Post Issue Market Cap", desc("R2"), got("R2", f"Rs {amt(cap)} Crs at upper end of issue price")
            if cap is not None else NA],
        ["Profitability", desc("R3"), clean_text(str(v.get("C54") or NA))],
        ["Maximum Allotment of Equity Shares (Amt)", desc("R6"), got("R6", allot or NA)],
        ["Maximum Holding of Equity Shares", limit or NA, got("R5", allot or NA)],
        ["Free Float of Equity Shares", desc("R4"), got("R4", f"{pct2(v.get('M67'))} of post issue Capital")],
        ["RBI Defaulter List", desc("RBI_DEFAULTER"), status_line(rbi) if rbi is not None else NA],
    ])
    trail(doc, ctx, out)
    par = doc.add_paragraph()
    par.add_run("Policy eligibility statement (rules, not a recommendation): ").bold = True
    par.add_run(clean_text(ctx.conclusion))
    _tag(par, "Calculated")
    doc.add_paragraph().add_run("All policy rules and checklist items").bold = True
    _tests_table(doc, ctx.frozen.tests)


def deviation(doc: Any, ctx: Ctx, spec: dict[str, Any], out: Out) -> None:
    devs = [t for t in ctx.frozen.tests if t.deviation_reference]
    for t in devs:
        par = doc.add_paragraph(clean_text(f"{t.rule_id}: deviation {t.deviation_reference}"
                                           + (f", approved by {t.deviation_approved_by}" if t.deviation_approved_by
                                              else ", not yet approved")))
        _tag(par, "Calculated")
    if not devs:
        par = doc.add_paragraph("No Deviation")
        _grey(par, "  (no deviation recorded against any rule in this version)", 7)
        _tag(par, "Calculated")
    out.tags.add("Calculated")


def regulatory(doc: Any, ctx: Ctx, spec: dict[str, Any], out: Out) -> None:
    v, r, cv = ctx.v, ctx.r, conventions()
    out.use(ctx, ("bank.paid_up_capital_reserves", "bank.capital_funds", "bank.cme_reported", "issuer.industry"),
            ("bank_limit_total_cme", "bank_limit_direct_cme", "bank_limit_single_borrower",
             "bank_limit_group_borrower"))
    pcr, cf, cme = (r.field(k) for k in ("bank.paid_up_capital_reserves", "bank.capital_funds", "bank.cme_reported"))
    _, allot = holding_texts(v, cv["application_scenarios"][0], shares_from="K47")
    upto = f"Upto {amt(v.get('B46'))} crs" if v.get("B46") is not None else NA

    def share(metric: str, base: Any, label: str) -> tuple[str, str]:
        m = r.metric(metric)
        lim = Records.value(m)
        if lim is None or base is None or not base.value:
            out.gaps.append(label)
            return NA, NA
        return pct_text((lim / base.value).quantize(Decimal("0.0001"))), crore(lim / CRORE)

    stat = Decimal(cv["statutory_holding_share"])
    issuer_fv = f"{ctx.issuer} : {pct_text(stat)} Rs {amt(v.get('G39'))} crs = Rs {amt(v.get('G42'))} crs (FV)"
    bank_fv = (f"The Bank: {pct_text(stat)} of {crore_text(pcr.value)} crs = Rs {crore(pcr.value * stat / CRORE)} "
               f"crs (FV)") if pcr is not None else "The Bank: Not available"
    if pcr is None or v.get("G42") is None:
        out.gaps.append("Statutory shareholding limit")
    note = ""
    if cme is not None:
        doc_of = ctx.docs.get(cme.source_document_id)
        when = short_date(getattr(doc_of, "document_date", None))
        note = f" Note: ~Rs {crore(cme.value / CRORE)} crs existing exposure to Capital Market" + \
            (f" as on {when}" if when else "")
    else:
        out.gaps.append("Reported capital market exposure")
    total_pct, total_amt = share("bank_limit_total_cme", pcr, "Aggregate capital market exposure limit")
    direct_pct, direct_amt = share("bank_limit_direct_cme", pcr, "Direct capital market exposure limit")
    single_pct, single_amt = share("bank_limit_single_borrower", cf, "Single borrower limit")
    group_pct, group_amt = share("bank_limit_group_borrower", cf, "Group borrower limit")
    base = crore_text(pcr.value) if pcr is not None else NA
    funds = crore(cf.value / CRORE) if cf is not None else NA
    industry = r.field("issuer.industry")
    fi = f" (industry on record: {industry.value})" if industry is not None else ""
    rows = [["Name", "Limit", "Applicable limit in amount", "Proposed Investment"],
            ["Statutory Limit on Shareholding in Company by a Banking Company",
             spec["statutory"].format(pct=pct_text(stat)), f"{issuer_fv}\n{bank_fv}", allot or NA],
            ["Regulatory Exposure limit to Capital Markets", spec["total_cme"].format(pct=total_pct),
             f"{total_pct} of {base} crores = Rs {total_amt} crs{note}", allot or NA],
            ["", spec["direct_cme"].format(pct=direct_pct), f"{direct_pct} of {base} crores = Rs {direct_amt}{note}",
             upto],
            ["Single Borrower Exposure", spec["borrower"].format(pct=single_pct),
             f"{single_pct} of Rs {funds} crs = Rs {single_amt} crs", upto],
            ["Group Borrower Exposure", spec["borrower"].format(pct=group_pct),
             f"{group_pct} of Rs {funds} crs = Rs {group_amt} crs", upto]]
    for name, limit in spec.get("bank_fi_rows", []):
        rows.append([name, limit, f"NA unless the issuer is a bank or financial institution{fi}", "NA"])
    out.gaps = list(dict.fromkeys(out.gaps))
    table(doc, rows)
    trail(doc, ctx, out)


def sign_off(doc: Any, ctx: Ctx, spec: dict[str, Any], out: Out) -> None:
    for title in ("Proposed By", "Checked By"):
        doc.add_paragraph().add_run(title).bold = True
        table(doc, [["Name", "Signature"], ["", ""]])
    doc.add_paragraph("Submitted for approval.")
    doc.add_paragraph().add_run("Approved by").bold = True
    table(doc, [["Name", "Signature", "Date"], ["", "", ""]])
    out.tags.add("Reviewer sign-off")


def _fin_columns(ctx: Ctx) -> list[tuple[date, ReportingBasis, str]]:
    """The latest stub and the last three full years, each on the primary basis or, where the issuer did not prepare
    it for that period, on the other basis (said in the column heading): one basis per column, never mixed."""
    basis = primary_basis(ctx.frozen.fields)
    other = ReportingBasis.STANDALONE if basis == ReportingBasis.CONSOLIDATED else ReportingBasis.CONSOLIDATED
    have = {(f.period_end, f.reporting_basis, f.period_type) for f in ctx.frozen.fields
            if f.field_name == "financial.revenue_from_operations" and f.value is not None and f.period_end}
    cols = []
    stubs = sorted({e for e, _, t in have if t == PeriodType.STUB}, reverse=True)[:1]
    years = sorted({e for e, _, t in have if t == PeriodType.FULL_YEAR}, reverse=True)[:3]
    for end in [*stubs, *years]:
        b = basis if any(e == end and x == basis for e, x, _ in have) else other
        head = f"{end:%B} {end.day}, {end.year}" if end in stubs else str(end.year)
        cols.append((end, b, head if b == basis else f"{head} ({b.value})"))
    return cols


def annexure1(doc: Any, ctx: Ctx, spec: dict[str, Any], out: Out) -> None:
    v, r = ctx.v, ctx.r
    doc.add_paragraph().add_run(ctx.issuer).bold = True
    doc.add_paragraph().add_run("Brief Biographies of Other Directors").bold = True
    directors = r.field("issuer.directors")
    if directors is not None and isinstance(directors.value, list):
        out.fields.append(directors)
        table(doc, [["Name", "Designation"]] + [[str(d.get("name", "")), str(d.get("designation", ""))
                                                 .rstrip("*#^ ")] for d in directors.value if isinstance(d, dict)])
    else:
        out.gaps.append("Directors")

    par = doc.add_paragraph()
    par.add_run("Key Financial Numbers").bold = True
    par.add_run("\t(In Rs crores)")
    cols = _fin_columns(ctx)

    def rec(key: str, end: date, b: ReportingBasis) -> Any:
        return next((f for f in ctx.frozen.fields if f.field_name == key and f.period_end == end
                     and f.reporting_basis == b and f.value is not None
                     and f.availability == Availability.AVAILABLE), None)

    def met(key: str, end: date, b: ReportingBasis) -> Any:
        return next((m for m in ctx.frozen.metrics if m.metric == key and m.period_end == end
                     and m.reporting_basis == b and isinstance(m.result, Decimal)), None)

    def money(key: str, end: date, b: ReportingBasis) -> str:
        f = rec(key, end, b)
        if f is None:
            return NA
        out.fields.append(f)
        return amt_signed(f.value / CRORE)

    def capital(end: date, b: ReportingBasis) -> str:
        te, oe = rec("financial.total_equity", end, b), rec("financial.other_equity", end, b)
        if te is None or oe is None:
            return NA
        out.fields += [te, oe]
        return amt_signed((te.value - oe.value) / CRORE)

    def ratio(key: str, end: date, b: ReportingBasis) -> str:
        m = met(key, end, b)
        if m is None:
            return NA
        out.metrics.append(m)
        return pct2(m.result, signed=True)

    fin = [["Particulars", *[h for _, _, h in cols]],
           ["Equity Share Capital*", *[capital(e, b) for e, b, _ in cols]],
           ["Other Equity", *[money("financial.other_equity", e, b) for e, b, _ in cols]],
           ["Total Equity", *[money("financial.total_equity", e, b) for e, b, _ in cols]],
           ["Revenue", *[money("financial.revenue_from_operations", e, b) for e, b, _ in cols]],
           ["PAT", *[money("financial.pat", e, b) for e, b, _ in cols]],
           ["EBIDTA", *[money("financial.ebitda", e, b) for e, b, _ in cols]],
           ["EBIDTA Margin", *[ratio("ebitda_margin", e, b) for e, b, _ in cols]],
           ["PAT Margin", *[ratio("pat_margin", e, b) for e, b, _ in cols]],
           ["ROCE (%)", *[ratio("roce", e, b) for e, b, _ in cols]],
           ["ROE(%)", *[ratio("roe", e, b) for e, b, _ in cols]]]
    if not cols:
        out.gaps.append("Key financial numbers")
    else:
        table(doc, fin)
        missing = sum(c == NA for row in fin[1:] for c in row[1:])
        if missing:
            out.gaps.append(f"Key financial numbers ({missing} of {len(cols) * 10} cells)")
        _grey(doc.add_paragraph(), "*Total equity less other equity: equity share capital with any instruments "
                                   "entirely equity in nature (such as convertible preference shares). Margins as the "
                                   "system computes them; ROE and ROCE as printed in the RHP's KPI table.", 7)

    doc.add_paragraph().add_run("Issued Share Capital (Rs crores)").bold = True
    doc.add_paragraph(f"Pre-Issue:    {val(ctx, out, 'G38', 'Pre-issue share capital')}")
    doc.add_paragraph(f"Post-Issue:  {val(ctx, out, 'G39', 'Post-issue share capital')}")
    for title, pre, post in (("Promoter & Promoter Group", "C63", "C64"), ("Public", "C67", "C68")):
        doc.add_paragraph().add_run(title).bold = True
        doc.add_paragraph(f"Pre-Issue  :   {val(ctx, out, pre, f'{title} pre-issue', pct2)}")
        doc.add_paragraph(f"Post-Issue:   {val(ctx, out, post, f'{title} post-issue', pct2)}")

    pat = r.field("financial.pat", full_year=True)
    fy = f"FY{pat.period_end.year % 100:02d}" if pat is not None and pat.period_end else "FY"
    doc.add_paragraph().add_run("Post Issue P/E:").bold = True
    eps = val(ctx, out, "B20", "EPS", num2)
    table(doc, [["Share Capital: (Post Issue)", f"EPS({fy})", "P/E"],
                ["at Upper End of the Price", eps, val(ctx, out, "B21", "P/E at the upper band", num2)],
                ["at Lower End of the Price", eps, val(ctx, out, "B22", "P/E at the lower band", num2)]])

    doc.add_paragraph().add_run("Peer Comparison:").bold = True
    peers, none = r.field("valuation.peers"), None
    roe = r.metric("roe") if pat is None else next(
        (m for m in ctx.frozen.metrics if m.metric == "roe" and m.period_end == pat.period_end
         and m.reporting_basis == pat.reporting_basis and isinstance(m.result, Decimal)), None)
    nav = (v["G21"] * CRORE / v["B39"]) if isinstance(v.get("G21"), Decimal) and v.get("B39") else None
    rows = [["Company", "FV/Shares", "EPS (Rs)", "P/E (x)", "RoNW(%)", "NAV (RS)"],
            [ctx.issuer, plain(v.get("B23")), eps, val(ctx, out, "B21", "P/E at the upper band", num2),
             pct2(roe.result) if roe is not None else NA, num2(nav)]]
    if roe is not None:
        out.metrics.append(roe)
    if peers is not None and isinstance(peers.value, list):
        out.fields.append(peers)

        def p(x: Any) -> Any:
            try:
                return Decimal(str(x)) if x not in (None, "") else None
            except ArithmeticError:
                return None

        for x in peers.value:
            if isinstance(x, dict):
                ronw = p(x.get("ronw_pct"))
                rows.append([str(x.get("name", "")), plain(p(x.get("face_value"))),
                             num2(p(x.get("eps_basic")) or p(x.get("eps_diluted"))), num2(p(x.get("pe"))),
                             f"{num2(ronw)}%" if ronw is not None else NA, num2(p(x.get("nav")))])
        unread = sum(r[4] == NA for r in rows[2:])
        if unread:
            out.gaps.append(f"Peer RoNW ({unread} of {len(rows) - 2} peers: the RHP's peer table prints NA or no "
                            f"figure)")
    elif (none := r.field("valuation.no_listed_peers")) is not None:
        out.fields.append(none)
    else:
        out.gaps.append("Listed peers")
    table(doc, rows)
    said = ("Peers as printed in the RHP's basis for the offer price." if len(rows) > 2 or none is None else
            "The RHP states that no listed company is comparable with the issuer, so there are no peers to show.")
    _grey(doc.add_paragraph(), f"The issuer's NAV: total equity at the end of {fy} over the pre-issue shares; its "
                               f"EPS and P/E as in the executive summary. {said}", 7)
    out.gaps = list(dict.fromkeys(out.gaps))
    trail(doc, ctx, out)


BUILDERS = {"memo": memo, "exec_summary": exec_summary, "promoter_bg": promoter_bg, "background": background,
            "strategies": strategies, "limits": limits, "exposure": exposure, "proposal": proposal,
            "policy": policy, "deviation": deviation, "regulatory": regulatory, "sign_off": sign_off,
            "annexure1": annexure1}


def sheet_values(frozen: Any, assumptions: dict[str, Decimal] | None) -> dict[str, Any]:
    from app.pipeline.s8_generate import bank_sheets

    return bank_sheets.values(frozen, assumptions)[SUMMARY]
