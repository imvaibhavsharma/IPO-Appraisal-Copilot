"""
Adds up a total that a restated statement does not print, from the lines it does (design §4.4, §14).

- Only three totals, and only where the table prints none: total tax expense from the tax lines between the profit
  before tax and the profit after tax; total liabilities from the two printed section totals; other equity from the
  lines below its heading.
- Never a guess: each sum is proved, column by column, by other figures of the same statement (profit before tax less
  profit after tax; total assets less total equity; total equity less the share capital and the minority's part), to
  the rounding of its parts. A column the statement does not prove gives nothing, and so does one with a cell that is
  not a number.
- The sum is never shown as printed: its text is the printed parts ("51.99 + (4.99)"), its box is drawn round them, and
  its note opens with "added up".

Inputs:   a table's rows, the fields read from each row, the rows' canonical labels
Outputs:  AddedUp rows, which table_reader.read_table reads like printed ones
Tests:    tests/test_added_up.py
Design:   docs/design.md §4.4, §14
Status:   done (see docs/file-ownership.md)
"""

import re
from collections.abc import Collection, Iterable
from dataclasses import dataclass, replace
from decimal import Decimal

from app.core.errors import NormalisationError
from app.pipeline.s2_parse.tables import Row
from app.pipeline.s5_validate.normalise import parse_number

F = "financial."
TAX, LIABILITIES, OTHER_EQUITY = F + "total_tax_expense", F + "total_liabilities", F + "other_equity"
_TAX_LINE = re.compile(r"\btax\b|\bmat\b|^(?:current|earlier) years?$"
                       r"|\bprovision\b.*\b(?:earlier|prior|previous) (?:years?|periods?)\b")
_EQUITY_SUM = re.compile(r"\btotal\b|\battributable to\b")
_MINORITY = re.compile(r"\bnon-controlling\b|\bminority\b")
_REACH = 8                                                # rows a heading's lines, or the share capital above it, may take


@dataclass(frozen=True)
class AddedUp:
    field_name: str
    row: Row                                               # the sums, as one more row of the table
    parts: tuple[str, ...]                                 # per column, the parts as printed; "" where there is no sum
    note: str


def _figure(row: Row, c: int) -> Decimal | None:
    """The figure of a row in a column (0 for the first after the label), a dash as nil; None when there is none."""
    raw = row.cells[c].strip() if c < len(row.cells) else ""
    try:
        return parse_number(raw).value if raw else None
    except NormalisationError:
        return None


def _same(a: Decimal, b: Decimal, parts: list[Decimal]) -> bool:
    step = min((x.as_tuple().exponent for x in (*parts, a, b) if x), default=0)
    return abs(a - b) <= (len(parts) + 1) * Decimal(1).scaleb(step)


def _sum(key: str, label: str, rows: list[Row], parts: list[int], proof: str, proved) -> AddedUp | None:
    """One more row with the sum of the parts in every column where `proved(column, sum, parts)` holds."""
    cells, printed = [], []
    for c in range(max(len(rows[i].cells) for i in parts)):
        shown = [rows[i].cells[c].strip() for i in parts if c < len(rows[i].cells) and rows[i].cells[c].strip()]
        figures = [x for i in parts if (x := _figure(rows[i], c)) is not None]
        total = sum(figures, Decimal(0))
        good = bool(figures) and len(figures) == len(shown) and proved(c, total, figures)
        cells.append((f"({-total})" if total < 0 else str(total)) if good else "")
        printed.append(" + ".join(shown) if good else "")
    if not any(cells):
        return None
    page = rows[parts[-1]].page_index
    here = [rows[i] for i in parts if rows[i].page_index == page]
    boxes = []
    for c, cell in enumerate(cells):
        own = [r.boxes[c] for r in here if c < len(r.boxes) and r.boxes[c]] if cell else []
        boxes.append((min(b[0] for b in own), min(b[1] for b in own), max(b[2] for b in own), max(b[3] for b in own))
                     if own else None)
    row = Row(page, label, rows[parts[0]].indent, cells, boxes, groups=list(rows[parts[0]].groups))
    return AddedUp(key, row, tuple(printed), f"added up: no total is printed; {proof}")


def added_up(rows: list[Row], fields: dict[int, tuple[str, ...]], statement: str, texts: list[str],
             notes: Collection[int] = ()) -> list[AddedUp]:
    """The totals this statement leaves out and proves. `texts`: the rows' canonical labels. `notes`: the columns (from 1)
    of note numbers, so that "Tax expenses | 29" over its parts is a heading and not a printed total."""
    rows = [replace(r, cells=["" if c in notes else x for c, x in enumerate(r.cells, start=1)]) for r in rows] if notes else rows

    def having(key: str) -> list[int]:
        return [i for i, keys in sorted(fields.items()) if key in keys and any(rows[i].cells)]

    found: Iterable[AddedUp | None] = ()
    if statement == "profit_and_loss" and not having(TAX):
        found = [_tax(rows, texts, having(F + "pbt"), having(F + "pat"))]
    elif statement == "balance_sheet":
        found = [None if having(LIABILITIES) else _liabilities(rows, having), _other_equity(rows, fields, texts)]
    return [x for x in found if x is not None]


def _adds_up(rows: list[Row], parts: list[int], total: int) -> bool:
    """Whether a row is the sum of others in every column where it has a figure, and has one."""
    seen = 0
    for c in range(len(rows[total].cells)):
        whole = _figure(rows[total], c)
        figures = [x for i in parts if (x := _figure(rows[i], c)) is not None]
        if whole is None:
            continue
        if not figures or not _same(sum(figures, Decimal(0)), whole, figures):
            return False
        seen += bool(whole)
    return seen > 0


def _tax(rows: list[Row], texts: list[str], before: list[int], after: list[int]) -> AddedUp | None:
    pat = after[0] if after else 0
    pbt = max((i for i in before if i < pat), default=None)
    if pbt is None:
        return None
    parts = [i for i in range(pbt + 1, pat) if any(rows[i].cells)]
    if len(parts) < 2 or not all(_TAX_LINE.search(texts[i]) for i in parts):
        return None
    whole = parts[-1] if len(parts) > 2 and _adds_up(rows, parts[:-1], parts[-1]) else None

    def proved(c: int, total: Decimal, figures: list[Decimal]) -> bool:
        a, b = _figure(rows[pbt], c), _figure(rows[pat], c)
        return a is not None and b is not None and _same(a - total, b, figures)

    if whole is not None:                                  # their sum under a name of its own ("Net Current Tax Expenses")
        got = _sum(TAX, rows[whole].label, rows, [whole], "", proved)
        return got and replace(got, note=f"printed as “{' '.join(rows[whole].label.split())}”: the sum of the tax lines above it")
    return _sum(TAX, "Tax expense", rows, parts, "the profit before tax less the profit after tax gives the same", proved)


def _liabilities(rows: list[Row], having) -> AddedUp | None:
    parts = [*having(F + "total_non_current_liabilities")[:1], *having(F + "total_current_liabilities")[:1]]
    equity, assets = having(F + "total_equity")[:1], having(F + "total_assets")[:1]
    if len(parts) != 2 or not equity or not assets:
        return None

    def proved(c: int, total: Decimal, figures: list[Decimal]) -> bool:
        a, b = _figure(rows[assets[0]], c), _figure(rows[equity[0]], c)
        return len(figures) == 2 and a is not None and b is not None and _same(a - b, total, figures)

    return _sum(LIABILITIES, "Total liabilities", rows, parts, "the total assets less the total equity give the same", proved)


def _other_equity(rows: list[Row], fields: dict[int, tuple[str, ...]], texts: list[str]) -> AddedUp | None:
    top = next((i for i, text in enumerate(texts) if text == "other equity" and not any(rows[i].cells)), None)
    if top is None:
        return None
    end = next((i for i in range(top + 1, min(top + _REACH + 1, len(rows)))
                if any(rows[i].cells) and (not rows[i].label or _EQUITY_SUM.search(texts[i]) or _MINORITY.search(texts[i])
                                           or set(fields.get(i, ())) - {OTHER_EQUITY})), None)
    parts = [i for i in range(top + 1, end or top) if any(rows[i].cells)]
    capital = []                                           # the lines above the heading, up to their own heading
    for i in range(top - 1, max(top - _REACH, -1), -1):
        if not any(rows[i].cells) or _EQUITY_SUM.search(texts[i]):
            break
        capital.append(i)
    if not parts or not capital:
        return None

    def proved(c: int, total: Decimal, figures: list[Decimal]) -> bool:
        above = [x for i in capital if (x := _figure(rows[i], c)) is not None]
        so_far = total + sum(above, Decimal(0))
        for i in range(end, min(end + 4, len(rows))):
            x = _figure(rows[i], c)
            if x is None:
                continue
            if _MINORITY.search(texts[i]):
                so_far += x
            elif not rows[i].label or _EQUITY_SUM.search(texts[i]):
                return bool(above) and _same(so_far, x, [*figures, *above])
            else:
                return False
        return False

    return _sum(OTHER_EQUITY, rows[top].label, rows, parts, "with the share capital it gives the total equity printed", proved)
