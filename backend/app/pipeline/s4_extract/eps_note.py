"""
Reads the two figures behind the basic earnings per share from the restated accounts' note on earnings per share, as
cited values per period and reporting basis: the weighted average number of shares, and the profit attributable to the
owners, which many issuers print nowhere else. They are what accounting check 4 needs (profit attributable to owners /
shares = basic EPS, s5_validate/accounting_checks.py), so that the EPS a P/E rests on is checked against the profit it is
made of (added 28 Dec 2026).

- Pages: the pages of the restated financial information that print the count beside figures (share_count_pages).
- Row: a label that speaks of a weighted number of shares ("Weighted average number of equity shares outstanding during
  the year", "Weighted number of equity shares"), or of the number of shares used for basic earnings per share (Tonbo).
  A line that is only a part of the count (opening shares, options, "Add: ...") is not it.
- Basic or diluted: the label's own word, else the heading above it, else the next earnings per share line below it. Of
  several lines above one basic EPS, the one that names it is read, else the total, else the last. A heading over the
  parts ("Weighted average number of equity shares (for basic)") gives the unlabelled line that adds them up.
- Profit: in the block of that count, the first line that says "attributable to" the owners or equity holders, before it
  is adjusted for preference dividends or dilution. A part of it (continuing or discontinued operations) is not it.
- Its unit: the line's own, else the table's, else the note at the head of the page that speaks for all amounts ("All
  amounts are in INR million, unless otherwise stated"). With none of them it is an issue; check 4 tests the choice.
- Scale: the words beside the count ("in million"), else none is needed where the figure is a full count (1,00,000 or
  more). "45.74" with nothing on its scale is an issue, never multiplied by a guess.
- Column: period and basis as for the statements (table_reader.column_periods, period_basis.column_bases). A second set
  of figures restated for a bonus issue is a second candidate: the resolver raises the conflict, nothing here picks.
  Only where a table itself heads one of the two "without adjusting for bonus shares" is that count left out, wherever
  the document prints it, as the statement's earnings per share under that heading is (table_reader).

Inputs:   parsed Tables of those pages; the document's basis statements
Outputs:  table_reader.ReadResult (TableCandidate per value, ReadIssue per refused cell)
Tests:    tests/test_eps_note.py: which line is the basic count, scale never assumed, unlabelled total, Tonbo p. 378
Design:   docs/design.md §4.4, §7.3 (check 4)
Status:   done (see docs/file-ownership.md)
"""

import re
from collections.abc import Iterable, Mapping
from decimal import Decimal
from functools import partial

from app.core.errors import NormalisationError
from app.pipeline.s2_parse.tables import Row, Table, find_unit, text_lines
from app.pipeline.s4_extract.period_basis import BasisStatement, column_bases
from app.pipeline.s4_extract.statement_pages import printed_lines
from app.pipeline.s4_extract.table_reader import (
    ADJUSTED,
    UNADJUSTED,
    ReadIssue,
    ReadResult,
    TableCandidate,
    adds_up,
    another_basis,
    another_company,
    canonical_label,
    column_periods,
    or_issue,
    pro_forma,
    says_loss,
    year_ending,
)
from app.pipeline.s5_validate.normalise import NumberKind, parse_number, unit_multiplier

CODE_VERSION = "eps_note.4"
SECTION = "Restated financial information"
FIELD = "financial.weighted_average_shares_basic"
PROFIT = "financial.pat_attributable_to_owners"

_COUNT = re.compile(r"\bweighted\b(?=.*\bshare(?:s|holders)?\b)(?=.*\b(?:numbers?|nos?)\b)|\bnumbers? of (?:equity |ordinary )?"
                    r"shares (?:(?:used|considered) )?(?:for|in|as)\b.*\b(?:basic|earnings? per|eps)\b"
                    r"|\bweighted average (?:equity |ordinary )?shares (?:used|considered|outstanding)\b")
_A_PART = re.compile(r"^(?:add|less|adjust\w*|effect|impact|calculation)\b|\b(?:(?:up)?on conversion|(?:will|to) be issued)\b"
                     r"|\b(?:opening|beginning|options?|vested|rsus?|esops?|potential"
                     r"|convertible|warrants?|price|fair value|cost|share based)\b")
_EPS = re.compile(r"(?:\w{1,3} ){0,2}(?:(?:restated|basic|diluted|and|earnings?|loss|profit) )*"
                  r"(?:per (?:equity |ordinary )?share|eps)\b")      # a line that opens with the EPS, whatever notes follow
_BOTH = re.compile(r"\bearnings? per (?:equity |ordinary )?share and dilut")
_BASIC_LINE = re.compile(r"(?:[a-z] )?(?:for )?basic(?: and diluted)?(?: eps)?")
_OWNERS = re.compile(r"\b(?:profit|loss|earnings?)\b.*\battributable to\b.*\b(?:owners?|share ?holders?|holders?)\b")
_NOT_ALL = re.compile(r"\b(?:dis)?continu\w*|\b(?:dilut\w*|adjust\w*|preference|comprehensive|non ?controlling|before|per)\b"
                      r"|^less\b|\brestricted (?:share|stock)")   # "Less: Profit attributable to restricted shareholders"
_USED_FOR = re.compile(r"\b(?:used|considered) (?:in|for) (?:the )?(?:calculat\w+|comput\w+|determin\w+) (?:of )?"
                       r"(basic|diluted) (?:earnings? per (?:equity )?share|eps)\b")
_ALL_AMOUNTS = re.compile(r"\b(?:amounts?|figures?)\b.*\bin\b|\b(?:unless|except|if)\b.*\b(?:stated|data)\b", re.I)
_BEFORE = "printed without the adjustment for the bonus issue"
_SCALE = re.compile(r"\bin (?:absolute )?(?:nos?\.? in )?(?P<unit>millions?|mn|lakhs?|lacs?|crores?)\b")
_SCALES = {"m": Decimal(10) ** 6, "l": Decimal(10) ** 5, "c": Decimal(10) ** 7}
_FULL_COUNT = Decimal(100000)                            # a figure this large is a number of shares, not of lakhs of them
_REACH = 3                                               # lines a wrapped label and its figures may stand apart


def _text(label: str) -> str:
    return " ".join(re.sub(r"[^\w.]+", " ", label.lower()).split())


def _is_count(text: str) -> bool:
    return _COUNT.search(text) is not None and _A_PART.search(text) is None and _EPS.match(text) is None


def share_count_pages(pages: Iterable[tuple[int, Iterable[tuple]]]) -> tuple[int, ...]:
    """The pages that print the count beside figures: a label may run over lines, with its figures on any of them."""
    out = []
    for index, words in pages:
        lines = [(_text(label), figures) for label, figures in printed_lines(words)]
        labels = [label for label, _ in lines] + [""]
        if any((_is_count(label) or "weighted" in label and _is_count(f"{label} {labels[i + 1]}"))
               and any(n > 1 for _, n in lines[max(0, i - 1):i + _REACH + 1]) for i, (label, _) in enumerate(lines)):
            out.append(index)
    return tuple(out)


def _side(text: str) -> str | None:
    """ "basic" also for "basic and diluted" and "earning per share and diluted earnings per share" (Lalithaa): the two
    are then one figure."""
    return "basic" if "basic" in text or _BOTH.search(text) else "diluted" if "dilut" in text else None


def _side_of(rows: list[Row], texts: list[str], i: int) -> str | None:
    if side := _side(texts[i]):
        return side
    for k in range(i - 1, -1, -1):
        filled = any(rows[k].cells)
        if filled and _EPS.match(texts[k]):
            break                                        # the end of the block above
        if (not filled or _COUNT.search(texts[k])) and (side := _side(texts[k])):
            return side                                  # a heading, or the count this total rests on
    return next((_side(texts[k]) for k in range(i + 1, len(rows)) if _EPS.match(texts[k]) and _side(texts[k])), None)


def _below_heading(rows: list[Row], texts: list[str], i: int) -> int | None:
    """The line a heading's figures stand on: "- Basic" right below it, or the line that adds up its parts, whatever
    words were printed beside it (Sagar Defence's total stands on the line of the next heading)."""
    if i + 1 < len(rows) and any(rows[i + 1].cells) and _BASIC_LINE.fullmatch(texts[i + 1]):
        return i + 1
    for k in range(i + 1, len(rows)):
        if not any(rows[k].cells) or _is_count(texts[k]):
            return None
        if k > i + 2 and adds_up(rows[i + 1:k], rows[k]):
            return k
    return None


def basic_counts(rows: list[Row]) -> list[tuple[int, str]]:
    """The rows that print the count for basic EPS, one per block (up to a line of EPS), each with its label."""
    texts = [_text(r.label) for r in rows]
    out: list[tuple[int, str]] = []
    block: list[tuple[int, int, str]] = []                # rank, row, label
    for i, (row, text) in enumerate(zip(rows, texts, strict=True)):
        if _is_count(text) and not another_basis(row) and _side_of(rows, texts, i) != "diluted":
            at = i if any(row.cells) else _below_heading(rows, texts, i)
            if at is not None:
                block.append((2 if _side(text) else 1 if text.startswith("total") else 0, at, row.label))
        if block and (_EPS.match(text) or i == len(rows) - 1):
            best = max(rank for rank, *_ in block)
            out.append(next((at, label) for rank, at, label in reversed(block) if rank == best))
            block = []
    return out


def owners_profit(rows: list[Row], at: int) -> int | None:
    """The line of the profit attributable to the owners in the block of the count at `at`, up to its earnings per share."""
    texts = [_text(r.label) for r in rows]
    start = next((k + 1 for k in range(at - 1, -1, -1) if any(rows[k].cells) and _EPS.match(texts[k])), 0)
    end = next((k for k in range(at + 1, len(rows)) if any(rows[k].cells) and _EPS.match(texts[k])), len(rows))
    return next((k for k in range(start, end) if any(rows[k].cells) and _OWNERS.search(texts[k])
                 and not _NOT_ALL.search(texts[k]) and not _is_count(texts[k]) and not _under_diluted(rows, texts, k)), None)


def _under_diluted(rows: list[Row], texts: list[str], k: int) -> bool:
    """Whether the nearest heading above that speaks of earnings per share is the diluted one's: the profit below it may
    be adjusted for what is to be converted (Zinka)."""
    return next((_side(texts[i]) == "diluted" for i in range(k - 1, -1, -1)
                 if not any(rows[i].cells) and _EPS.match(texts[i])), False)


def _profit_of_both(rows: list[Row], at: int) -> tuple[int, int] | None:
    """The two lines "Profit attributable to ... used in calculating basic / diluted earnings per share" of the block
    (Inventurus): where they are equal nothing was adjusted, and the figure is the owners' profit."""
    texts = [_text(r.label) for r in rows]
    lines = {side: k for k in range(at - 1, max(at - 8, -1), -1) if any(rows[k].cells) and _OWNERS.search(texts[k])
             and (m := _USED_FOR.search(texts[k])) and not _NOT_ALL.search(texts[k][:m.start()]) and (side := m.group(1))}
    return (lines["basic"], lines["diluted"]) if len(lines) == 2 else None


def page_units(pages: Iterable[tuple[int, Iterable[tuple]]]) -> dict[int, str]:
    """The unit a page's note for all amounts names ("(All amounts are in INR million, unless otherwise stated)"), where
    its notes name one unit only."""
    out = {}
    for index, words in pages:
        units = {find_unit(text) for *_, text in text_lines(list(words)) if len(text) < 160 and _ALL_AMOUNTS.search(text)}
        if len(units := units - {None}) == 1:
            out[index] = units.pop()
    return out


def _right_above(heading: str) -> str:
    """The line right above a table, the unit note and the label column's own heading aside."""
    return next((line.lower() for line in reversed(heading.split("\n")) if line.strip() and not find_unit(line)
                 and not re.fullmatch(r"particulars?", line.strip(), re.I)), "")


def _unadjusted(rows: list[Row], at: int, above: str = "") -> bool:
    """Whether the nearest line above that speaks of earnings per share, or the line right above the table ("(a) Before
    giving effect of sub-division and bonus issue:", R K Swamy), says it is before the bonus issue."""
    texts = (canonical_label(rows[k].label) for k in range(at - 1, -1, -1))
    said = next((t for t in texts if re.search(r"\bper share\b|\beps\b", t) and not _is_count(_text(t))
                 and "weighted" not in t), "")
    return bool(UNADJUSTED.search(said) or UNADJUSTED.search(_right_above(above)))


def read_share_counts(table: Table, statements: Iterable[BasisStatement], units: Mapping[int, str] | None = None) -> ReadResult:
    """The count and the profit of each block. units: page index -> the unit its note for all amounts names."""
    out = ReadResult()
    counts = basic_counts(table.rows)
    if not counts:
        return out
    printed = column_periods(table.columns, statement="flow")
    periods = {c: period for c, p in printed.items() if p and (period := year_ending(p))}
    bases = {cb.col: cb for cb in column_bases(table, list(statements), {c: p.end for c, p in periods.items()})}
    profits = {k: k for at, _ in counts if (k := owners_profit(table.rows, at)) is not None}
    profits = profits or {b: d for at, _ in counts if (both := _profit_of_both(table.rows, at)) for b, d in [both]}
    for k, twin in profits.items():
        row = table.rows[k]
        unit = find_unit(row.label) or table.unit or (units or {}).get(row.page_index)
        for c, period in sorted(periods.items()):
            raw = row.cells[c - 1].strip() if 0 < c <= len(row.cells) else ""
            box = tuple(row.boxes[c - 1]) if 0 < c <= len(row.boxes) and row.boxes[c - 1] else None
            if twin != k and raw != "".join(table.rows[twin].cells[c - 1:c]).strip():
                out.issues.append(ReadIssue(PROFIT, row.page_index, box, raw, f"{row.label!r}: another profit is used for the "
                                            "diluted earnings per share: which of them is the owners' is not printed"))
                continue
            try:
                n = parse_number(raw) if raw else None
            except NormalisationError:
                n = None                                   # a letter or a figure run together: the statement's line, if any
            if n is None or n.value is None or n.kind in (NumberKind.NOT_AVAILABLE, NumberKind.PERCENT):
                continue
            cb, mult = bases.get(c), unit_multiplier(unit)
            reason = (f"reporting basis of {period.label} unknown: {cb.reason if cb else 'no evidence'}"
                      if cb is None or cb.basis is None else
                      "no currency unit on the line, the table or the page; never assumed" if mult is None else
                      f"the label says a loss but the figure is positive ({raw!r})"
                      if n.value > 0 and says_loss(row.label) else None)
            if reason:
                out.issues.append(ReadIssue(PROFIT, row.page_index, box, raw, f"{row.label!r}: {reason}"))
                continue
            out.candidates.append(TableCandidate(
                PROFIT, n.value * mult, raw, unit, "₹", period, cb.basis, row.page_index, box,
                (*row.groups, row.label, *table.columns[c]), cb.source, tuple(cb.evidence_pages), tuple(n.notes)))
    for at, label in counts:
        row = table.rows[at]
        before = (_BEFORE,) if _unadjusted(table.rows, at, table.heading) else ()
        said = _SCALE.search(_text(" ".join([*row.groups, label])))
        scale = _SCALES[said.group("unit")[0]] if said else Decimal(1)
        if not periods:
            out.issues.append(ReadIssue(FIELD, row.page_index, row.label_bbox, label, "the periods of the columns are not read"))
        for c, period in sorted(periods.items()):
            raw = row.cells[c - 1].strip() if 0 < c <= len(row.cells) else ""
            box = row.boxes[c - 1] if 0 < c <= len(row.boxes) else None
            box = tuple(box) if box else None
            if not raw:
                continue
            try:
                n = parse_number(raw)
            except NormalisationError:
                out.issues.append(ReadIssue(FIELD, row.page_index, box, raw, f"not one number ({raw!r})"))
                continue
            if n.value is None or n.kind in (NumberKind.NIL, NumberKind.NOT_AVAILABLE):
                continue
            cb = bases.get(c)
            reason = (f"reporting basis of {period.label} unknown: {cb.reason if cb else 'no evidence'}"
                      if cb is None or cb.basis is None else
                      f"{raw!r}: the scale of the count is not printed (lakhs or millions?); never assumed"
                      if not said and n.value < _FULL_COUNT else None)
            if reason:
                out.issues.append(ReadIssue(FIELD, row.page_index, box, raw, reason))
                continue
            out.candidates.append(TableCandidate(
                FIELD, n.value * scale, raw, said.group("unit") if said else None, "shares", period, cb.basis, row.page_index,
                box, (*row.groups, label, *table.columns[c]), cb.source, tuple(cb.evidence_pages), (*n.notes, *before)))
    return out


def read_eps_notes(tables: Iterable[Table], statements: Iterable[BasisStatement], *, issuer: str | None = None,
                   units: Mapping[int, str] | None = None) -> ReadResult:
    """Every such table of the document. issuer: its legal name, to leave another company's tables alone. units: page_units."""
    statements = list(statements)
    out = ReadResult()
    before: dict[tuple, set[Decimal]] = {}                # period and basis -> counts a table heads as unadjusted
    beside: dict[tuple, set[Decimal]] = {}                #                  -> the counts it prints beside them
    for t in tables:
        if another_company(t.heading, issuer) or pro_forma(t):
            continue
        read = or_issue(partial(read_share_counts, t, statements, units), t, FIELD)
        for c in read.candidates:
            if c.field_name != FIELD:
                continue
            key = (c.period.label, c.basis)
            other = any(_BEFORE in o.notes for o in read.candidates) or ADJUSTED.search(_right_above(t.heading))
            (before if _BEFORE in c.notes else beside if other else {}).setdefault(key, set()).add(c.value)
        out.extend(read)

    def left_out(c: TableCandidate) -> bool:
        key = (c.period.label, c.basis)
        return c.field_name == FIELD and key in beside and (_BEFORE in c.notes or c.value in before.get(key, set()) - beside[key])

    out.candidates = [c for c in out.candidates if not left_out(c)]
    return out
