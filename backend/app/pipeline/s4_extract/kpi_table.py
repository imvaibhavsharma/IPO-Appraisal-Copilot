"""
Reads the offer document's printed key performance indicators: ROE and ROCE, which the bank's IC Note quotes as printed
(decision 14 Dec 2026: "ROCE/ROE as printed in RHP"), EBITDA, net worth and the issuer's own revenue growth, as cited
values per period and reporting basis.

- Tables: the KPI tables of the sections that print them under SEBI ICDR (Basis for offer price; Other financial
  information, with management's discussion; Our business), the selected figures of the offer document's summary, which
  print the net worth of every period, and the eligibility table of the regulatory disclosures,
  which prints the net worth of the last three full years as restated (ICDR regulation 6(1): a source of its own,
  beside the KPI table). Only the issuer's own table is read: every column must be a period, a unit, a note or a
  spacer. A column that names anything else is a comparison with listed peers, and so is a table that prints one period
  twice on one basis; neither is read, whatever its other columns say, nor is a table headed with another company's
  name, nor one whose revenue is not the issuer's in any period, nor pro forma figures or figures in dollars.
- Row label: the printed label, which the parser may split over the serial-number column and the label cells
  ("9 | ROCE | %(9)") or print out of order ("%(9) ROCE"). Footnote markers ("ROCE7", "(9)"), serial numbers, formula
  letters ("(D = A + B - C)"), "as restated" and units are dropped and what remains must be the indicator's name from
  end to end: "Adjusted EBITDA", "EBITDA margin", "Tangible net worth" and "Average net worth" are other lines.
- ROE and return on net worth are two definitions. Where the document prints both, ROE is the one read as ROE; return on
  net worth is read as ROE only where no ROE is printed, in any wording: beside a line this reader does not take ("ROE
  (based on opening equity)") nothing is read as ROE, and an issue says so.
- EBITDA printed only "excluding other income", in every table and statement, is read as EBITDA and says so (decision
  1 Jan 2027); where the document prints an EBITDA under that name alone, the other is never read.
- Unit: a ratio needs a percent sign, or the word "times", in its cell, its unit cell or its label, and is stored as a
  ratio ("14.54" under "%" is 0.1454; "0.92" under "Times" is 0.92; "(4.31%)*" is -0.0431, as printed: a stub is not
  annualised, and the "*" note is kept). An amount needs a currency unit in its unit cell, its label or the table's own
  note, or statements in one unit that print at least three of the table's figures for the same dates. Never assumed.
- Column: the period from the header (table_reader.column_periods) and the reporting basis from the document's own
  statements (period_basis.column_bases; Tonbo: FY2024 standalone, later periods consolidated). A column headed by a
  date alone ("June 30, 2026") or "as of" a date is that date for net worth and the period ending on it, counted from
  the start of the fiscal year, for a return, EBITDA or growth, which no single day can have.
- Every candidate carries its page index and cell box. The same table printed on two pages gives two candidates,
  so agreement across pages validates the value (resolver basis TWO_PAGES). The LLM is not involved.

Inputs:   parsed Tables of the RHP's pages in those sections; the document's basis statements
Outputs:  table_reader.ReadResult (TableCandidate per value, ReadIssue per refused cell)
Tests:    tests/test_kpi_table.py: split and reordered labels, percent cells, units guard, peer tables left out; Tonbo
          pages 148 and 416
Design:   docs/design.md §4.4, §14.1 (KPIs as printed, 14 Dec 2026)
Status:   done (see docs/file-ownership.md)
"""

import re
from collections.abc import Iterable
from dataclasses import replace
from decimal import Decimal
from functools import partial

from app.core.errors import NormalisationError
from app.models.enums import PeriodType
from app.pipeline.s2_parse.tables import HEADER_WORDS, Row, Table, find_unit, is_value, without_unit
from app.pipeline.s4_extract.period_basis import BasisStatement, column_bases
from app.pipeline.s4_extract.statement_pages import printed_lines
from app.pipeline.s4_extract.table_reader import (
    ReadIssue,
    ReadResult,
    TableCandidate,
    Units,
    another_basis,
    another_company,
    canonical_label,
    column_periods,
    foreign_currency,
    header_text,
    or_issue,
    pro_forma,
    split_label,
    unit_elsewhere,
)
from app.pipeline.s5_validate.normalise import NumberKind, parse_number, parse_period, unit_multiplier

CODE_VERSION = "kpi_table.8"
SECTIONS = frozenset({"Offer document summary", "Basis for offer price", "Other financial information", "Our business",
                      "Regulatory disclosures"})
ROE, ROCE, EBITDA = "financial.roe_printed", "financial.roce_printed", "financial.ebitda"
_EBITDA = r"(?:ebitda|ebidta|earnings before interest tax depreciation and amorti[sz]ation(?: expenses?)?)"
_REVENUE = r"(?:total )?revenue(?: from operations)?"
_GROWTH = r"(?:(?:year on year|yoy|y o y|annual) )?growth"
_OWNERS = (r"(?: of (?:our )?company)?(?: attributable to (?:equity )?(?:share ?holders?|owners?|holders?)"
           r"(?: of (?:our |parent |holding )*(?:company|parent|group))?)?")
LABELS = {                                              # field -> the whole label, brackets and units aside
    ROE: re.compile(r"(?:reported )?(?:return on (?:average )?(?:total )?equity|roa?e(?: return on (?:average )?equity)?)"
                    r"(?: ratio)?(?: roa?e)?"
                    r"(?: based on average equity)?"),
    ROCE: re.compile(r"(?:return on (?:average )?capital employed|roa?ce(?: return on (?:average )?capital employed)?)"
                     r"(?: ratio)?(?: roa?ce)?"),
    EBITDA: re.compile(rf"{_EBITDA}(?: {_EBITDA})?"),
    "financial.net_worth": re.compile(rf"(?:total |closing )?net ?worth{_OWNERS}"),
    "financial.revenue_growth_issuer_reported": re.compile(
        rf"{_REVENUE} {_GROWTH}(?: rate)?|{_GROWTH} (?:rate )?(?:in|of) {_REVENUE}"),
}
RONW = re.compile(r"(?:return on (?:average )?net ?worth|ronw)(?: ratio)?(?: ronw)?")
EBITDA_ALONE = re.compile(rf"{_EBITDA}(?: {_EBITDA})? (?:excluding|excl\.?|before|without|net of) other income(?: {_EBITDA})?")
_AN_ROE = re.compile(r"(?:reported |average |annuali[sz]ed )*(?:return on (?:\w+ ){0,2}equity|roa?e)\b")    # of any definition
_AMOUNTS = {EBITDA, "financial.net_worth"}
_AT_A_DATE = {"financial.net_worth"}
_NOT_GIVEN = re.compile(r"n\s?\.?\s?[a/]\.?\s*(?:[*#^&@†‡]|\(?\d{1,2}\)?|\s)*", re.I)     # "NA#", "N.A.(16)": no figure
_UNITS_HEADER = re.compile(r"(?:units?|unit of measure(?:ment)?|uom)(?: (?:in|rs|inr|millions?|lakhs?|lacs?|crores?))*")
# a column that is neither a period nor the name of someone else
_SIDE_COLUMN = re.compile(r"(?:units?|unit of measure(?:ment)?|uom|notes?(?: no\.?)?|s(?:r|l)?\.? ?no\.?|particulars?|metrics?"
                          r"|kpis?|parameters?|key performance indicators?|description|formula|definition"
                          r"|(?:information and )?explanations?|remarks?|cagr.*|change.*"
                          r"|growth.*|variance.*|%.*)?")


_RATIOS_TITLE = re.compile(r"\bstatement\s+of\s+(?:\w+\s+){0,2}accounting\s+ratios?\b", re.I)
_LETTER = r"(?:\d{1,2}|[a-z]|[ivx]{1,5})"
_MARKER = re.compile(rf"[(\[]\s*{_LETTER}(?:\s*[+/*×,&–-]\s*{_LETTER})*\s*[)\]]")      # "(9)", "(a)", "(19,21)", "(A + B - C)"
_FORMULA = re.compile(rf"[(\[]\s*{_LETTER}\s*=")                                       # "(D = A + B - C)", "(P = E / (O + N"
_GLUED = re.compile(r"(?<=[a-z)*])\d{1,2}(?![\d.,%])")                                  # a footnote number on the word: "roce7"
_RESTATED = re.compile(r"\b(?:as |on (?:a )?)?restated(?: (?:and|&) (?:on )?(?:a )?consolidated)?(?: basis)?\b")


def _without_formulas(text: str) -> str:
    """The label without a bracket that opens with "letter =", up to its own closing bracket or the end of the label."""
    while m := _FORMULA.search(text):
        depth, end = 0, len(text)
        for i in range(m.start(), len(text)):
            depth += (text[i] in "([") - (text[i] in ")]")
            if depth == 0:
                end = i + 1
                break
        text = f"{text[:m.start()]} {text[end:]}"
    return text


def _label_text(parts: Iterable[str]) -> str:
    text = _without_formulas(" ".join(p for p in parts if p).lower())
    text = _GLUED.sub(" ", _MARKER.sub(" ", text))
    text = _RESTATED.sub(" ", re.sub(r"=\s*$", " ", text))
    text = without_unit(text) or ""
    text = re.sub(r"%|\(x\)|\bin\b|\btimes\b|[*#^&@†‡₹“”\"]", " ", text)
    text = re.sub(r"[()\[\]/,–:-]", " ", text)
    text = re.sub(r"^\s*(?:\d{1,2}|[a-z])\b\.?(?=\s)", " ", text)                     # a serial number run into the label
    text = re.sub(r"\bthe\b|(?<=[a-z])\s+\d{1,2}$", " ", text)
    return " ".join(text.replace("taxes", "tax").split()).strip(" .")


_NO_OTHER_INCOME = "printed as EBITDA excluding other income"
_ANOTHER_ROE = "an ROE of the document's own definition: not read, and return on net worth is not taken for ROE beside it"


def _field_for(label: str) -> str | None:
    """The indicator a label names; "return on net worth" gives "ronw", and "EBITDA (excluding other income)" "ebitda_alone",
    which are not fields of their own."""
    hits = [k for k, p in LABELS.items() if p.fullmatch(label)]
    if len(hits) == 1:
        return hits[0]
    return None if hits else "ronw" if RONW.fullmatch(label) else "ebitda_alone" if EBITDA_ALONE.fullmatch(label) else None


def may_print_kpis(section: str | None, words: Iterable[tuple]) -> bool:
    """A page of the sections that print indicators, or the annexure of accounting ratios that an SME issuer has among its
    restated statements ("RESTATED STATEMENT OF MANDATORY ACCOUNTING RATIOS", Karbonsteel), known by its title."""
    if section != "Restated financial information":
        return section in SECTIONS
    top = " ".join(w[4] for w in sorted(words, key=lambda w: (w[5], w[6], w[7]))[:60])
    return _RATIOS_TITLE.search(top) is not None


def kpi_pages(pages: Iterable[tuple[int, Iterable[tuple]]]) -> tuple[int, ...]:
    """The pages that print an indicator beside figures, and the page on either side (a table's header or its end)."""
    pages = list(pages)
    hit = {i for i, (_, words) in enumerate(pages)
           if any(figures > 1 and _field_for(_label_text([label])) for label, figures in printed_lines(words))}
    return tuple(pages[i][0] for i in sorted({i + d for i in hit for d in (-1, 0, 1)} & set(range(len(pages)))))


def _is_units_column(header: Iterable[str]) -> bool:
    """ "Unit", also with a piece of the first unit cell run into it ("Unit million)")."""
    return _UNITS_HEADER.fullmatch(" ".join(re.findall(r"[a-z]+", " ".join(header).lower()))) is not None


def _without_serials(rows: list[Row]) -> list[Row]:
    """The rows without the serial number that stands between the two lines of a wrapped label ("Return on capital 9
    employed", Knack): only where every row with figures so far carries the next number, from 1, four rows at least."""
    out, n = [], 1
    for row in rows:
        words = row.label.split()
        if any(row.cells):
            if str(n) not in words:
                break
            words.remove(str(n))
            row, n = replace(row, label=" ".join(words)), n + 1
        out.append(row)
    return [*out, *rows[len(out):]] if n > 4 else rows


def _own_columns(table: Table, statements: list[BasisStatement], kind: str) -> tuple[dict, dict]:
    """The issuer's period columns and their bases, or nothing where the table compares it with others. `kind` says how
    a date printed alone reads: "stock" (as at that date) or "flow" (the period ending on it)."""
    periods = {c: p for c, p in column_periods(table.columns, statement=kind).items() if p is not None}
    used = {c for r in table.rows for c, x in enumerate(r.cells, start=1) if x}
    for c, h in enumerate(table.columns):
        if c == 0 or c in periods or c not in used or _is_units_column(h):
            continue
        text = header_text(h)
        if not _SIDE_COLUMN.fullmatch(text) and not all(w in HEADER_WORDS for w in re.findall(r"[^\W\d_]+", text)):
            return {}, {}                                    # another company, or something not understood
        if re.search(r"\b(?:19|20)\d{2}\b", text) and not text.startswith("cagr"):    # "CAGR (Fiscal 2023 – Fiscal 2025)"
            return {}, {}                                    # a period that did not read as one: a table of its own kind
    bases = {cb.col: cb for cb in column_bases(table, statements, {c: p.end for c, p in periods.items()})}
    seen = [(p.label, bases[c].basis if c in bases else None) for c, p in periods.items() if c in used]
    return ({}, {}) if len(seen) != len(set(seen)) else (periods, bases)


def read_kpi_table(table: Table, statements: Iterable[BasisStatement]) -> ReadResult:
    out = ReadResult()
    statements = list(statements)
    columns = {kind: _own_columns(table, statements, kind) for kind in ("flow", "stock")}
    if not columns["flow"][0]:
        return out
    units_col = next((c for c, h in enumerate(table.columns) if c and _is_units_column(h)), None)
    first = min(columns["flow"][0])
    for row in _without_serials(table.rows):
        cells = [row.label, *row.cells]                       # column 0 is the label column
        printed = [x for c, x in enumerate(cells[:first]) if c != units_col and not (c and is_value(x))]   # a column "Sep-24"
        key = _field_for(_label_text(printed))
        if (key is None and _AN_ROE.match(_label_text(printed)) and any(is_value(x) for x in cells[first:])
                and not another_basis(row)):
            out.issues.append(ReadIssue(ROE, row.page_index, row.label_bbox, row.label, f"{row.label!r}: {_ANOTHER_ROE}"))
        if key is None or another_basis(row):
            continue
        periods, bases = columns["stock" if key in _AT_A_DATE else "flow"]
        unit_text = cells[units_col] if units_col is not None and units_col < len(cells) else ""
        label = " ".join(p for p in printed if p)
        percent = "%" in unit_text or "%" in label
        times = not percent and re.search(r"\btimes\b", f"{unit_text} {label}", re.I) is not None
        unit = find_unit(unit_text) or find_unit(label) or (None if percent else table.unit)
        field = {"ronw": ROE, "ebitda_alone": EBITDA}.get(key, key)
        for c, period in sorted(periods.items()):
            raw = cells[c].strip() if c < len(cells) else ""
            if not raw or _NOT_GIVEN.fullmatch(raw):
                continue
            box = row.boxes[c - 1] if 0 < c <= len(row.boxes) and row.boxes[c - 1] else None
            box = tuple(box) if box else None

            def issue(reason: str, *, _field: str = field, _key: str = key, _row=row, _raw: str = raw, _box=box) -> None:
                said = f" ({_NO_OTHER_INCOME})" if _key == "ebitda_alone" else ""
                out.issues.append(ReadIssue(_field, _row.page_index, _box, _raw, reason + said))

            try:
                n = parse_number(raw)
            except NormalisationError:
                issue(f"KPI cell is not one number ({raw!r})")
                continue
            if n.kind == NumberKind.NOT_AVAILABLE or n.value is None:
                continue
            cb = bases.get(c)
            if cb is None or cb.basis is None:
                issue(f"reporting basis of {period.label} unknown: {cb.reason if cb else 'no evidence'}")
                continue
            if field in _AMOUNTS:
                multiplier = unit_multiplier(unit)
                if n.kind == NumberKind.PERCENT or percent:
                    issue(f"{label!r}: a percentage where an amount is expected")
                    continue
                if multiplier is None:
                    issue(f"{label!r}: no currency unit on the row or the table; never assumed")
                    continue
                value, printed_unit, base = n.value * multiplier, unit, "INR"
            else:
                if n.kind != NumberKind.PERCENT and not percent and not times:
                    issue(f"{label!r}: {raw!r} is not printed as a percentage")
                    continue
                whole = n.kind == NumberKind.PERCENT or times
                value = n.value if whole else n.value * Decimal("0.01")
                printed_unit, base = "times" if times and n.kind != NumberKind.PERCENT else "%", "ratio"
            if (field in _AT_A_DATE) != (period.type == PeriodType.AS_ON):
                try:
                    period = parse_period(f"{period.end:%d %B %Y}", statement="stock" if field in _AT_A_DATE else "flow")
                except NormalisationError:
                    issue(f"{label!r}: no period ends on {period.end:%d %b %Y}")
                    continue
            notes = tuple(n.notes) + (("not annualised",) if period.type == PeriodType.STUB and "*" in raw else ())
            notes += ("printed as return on net worth",) if key == "ronw" else ()
            notes += (_NO_OTHER_INCOME,) if key == "ebitda_alone" else ()
            out.candidates.append(TableCandidate(
                field, value, raw, printed_unit, base, period, cb.basis, row.page_index, box,
                (*row.groups, label, *table.columns[c]), cb.source, tuple(cb.evidence_pages), notes))
    return out


# "Comparison of our KPIs with our listed industry peers", then a table for each under nothing but its name.
_PEERS_FOLLOW = re.compile(r"\bcompar(?:ison|ed|able)\b[^.]*\b(?:peers?|compan(?:y|ies)|businesses)\b", re.I)
_LABEL_HEADS = frozenset("metric metrics particulars kpi kpis parameter parameters indicator indicators".split())
_NOT_A_NAME = frozenset("our the company operational operating financial key performance gaap non ind as other business"
                        " consolidated standalone restated summary segment product details table notes note revenue".split())
_PEER_REACH = 6                                          # pages the comparison may run over


def _peer_named(t: Table, issuer: str | None) -> str | None:
    """The short name printed alone above a table ("Havells", "Blue Star"), if it cannot be the issuer's."""
    lines = [x.strip() for x in t.text_above.split("\n") if x.strip()]
    while lines and lines[-1].lower() in _LABEL_HEADS:
        lines.pop()
    words = lines[-1].split() if lines else []
    if words and words[-1].endswith(".") and words[-1].lower() not in {"ltd.", "co.", "inc.", "corp."}:
        return None                                        # the end of a sentence: "... under the SEBI / ICDR Regulations."
    if not 1 <= len(words) <= 4 or not all(re.fullmatch(r"[A-Z][\w&.’'-]*|&|of|and", w) for w in words):
        return None
    low = {re.sub(r"\W", "", w).lower() for w in words}
    return None if low & (_NOT_A_NAME | _LABEL_HEADS | set(re.findall(r"\w+", (issuer or "").lower()))) else lines[-1]


REVENUE = "financial.revenue_from_operations"
_REVENUE_LINE = re.compile(r"(?:total )?revenue from operations?(?:, net)?")


def _another_companys_revenue(t: Table, own: dict[str, set[Decimal]]) -> bool:
    """Whether the table prints a revenue from operations for at least two of the periods the issuer's statements cover
    and it is the issuer's in none of them, whatever scale either is printed in: a peer's indicators under a name that
    stands on the page before (Indiqube, "Awfis Space Solutions Limited"), or that shares a word with the issuer's."""
    periods = {c: p for c, p in column_periods(t.columns, statement="flow").items() if p}
    units_col = next((c for c, h in enumerate(t.columns) if c and _is_units_column(h)), None)
    for row in _without_serials(t.rows) if periods else ():
        cells = [row.label, *row.cells]                       # column 0 is the label column
        label = _label_text(x for c, x in enumerate(cells[:min(periods)]) if c != units_col)
        if not _REVENUE_LINE.fullmatch(split_label(canonical_label(label))[0]):
            continue
        same = []
        for c, period in periods.items():
            raw = cells[c] if c < len(cells) else ""
            known = own.get(period.label)
            try:
                value = parse_number(raw).value if known and is_value(raw) else None
            except NormalisationError:
                value = None
            if known and value:
                same.append(any(abs(value.scaleb(k) / x - 1) < Decimal("0.006") for x in known if x for k in range(-1, 11)))
        if len(same) >= 2:
            return not any(same)
    return False


def read_kpi_tables(tables: Iterable[Table], statements: Iterable[BasisStatement], *,
                    issuer: str | None = None, units: Units | None = None,
                    own: Iterable[TableCandidate] = ()) -> ReadResult:
    """Every indicator table of the document. issuer: its legal name, to leave another company's tables alone. units:
    what the statements said of their figures (ReadResult.units): a table printed without a unit takes the one of the
    statements that print at least three of its figures for the same dates, and says so. own: the values read from the
    issuer's statements: a table with another revenue is another company's."""
    statements = list(statements)
    revenue: dict[str, set[Decimal]] = {}
    own = list(own)
    for c in own:
        if c.field_name == REVENUE:
            revenue.setdefault(c.period.label, set()).add(c.value)
    out = ReadResult()
    compared = None                                        # the last page of the comparison with the peers
    for t in tables:
        if _PEERS_FOLLOW.search(" ".join(t.text_above.split())):
            compared = t.page_index
        if compared is not None and 0 <= t.page_index - compared <= _PEER_REACH and issuer and _peer_named(t, issuer):
            continue
        if not another_company(t.heading, issuer) and not pro_forma(t) and not foreign_currency(t) \
                and not _another_companys_revenue(t, revenue):
            shown = unit_elsewhere(t, units) if units and not t.unit else None
            read = or_issue(partial(read_kpi_table, replace(t, unit=shown[0]) if shown else t, statements), t, ROE)
            if shown:
                note = f"unit not printed here: the same figures stand in {shown[0]} on PDF page {shown[1] + 1}"
                read.candidates = [replace(c, notes=(*c.notes, note)) if c.unit_as_printed == shown[0] else c
                                   for c in read.candidates]
            out.extend(read)
    if any(c.field_name == EBITDA and _NO_OTHER_INCOME not in c.notes for c in (*own, *out.candidates)) or any(
            i.field_name == EBITDA and _NO_OTHER_INCOME not in i.reason for i in out.issues):                # it prints an EBITDA
        out.candidates = [c for c in out.candidates if _NO_OTHER_INCOME not in c.notes]
        out.issues = [i for i in out.issues if _NO_OTHER_INCOME not in i.reason]
    roe = {(c.period.label, c.basis) for c in out.candidates
           if c.field_name == ROE and "printed as return on net worth" not in c.notes}
    if roe or any(i.field_name == ROE and i.reason.endswith(_ANOTHER_ROE) for i in out.issues):      # it prints an ROE
        out.candidates = [c for c in out.candidates if "printed as return on net worth" not in c.notes]
    return out
