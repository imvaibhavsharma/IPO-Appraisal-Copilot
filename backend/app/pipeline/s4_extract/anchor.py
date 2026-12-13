"""
Parses the anchor allocation letter (the issuer's filing to the exchanges) into per-investor rows, the totals and the
mutual fund and insurer subtotals, from the text layer, and cross-checks them (design §6, §7.2).

- Layout: the letter prints one table of every anchor investor, then a schedule of the mutual fund schemes and one
  of the life insurers and pension funds, each with a TOTAL row. Each table is known by its header ("Name of the
  Anchor Investor", "Name of the Mutual Fund scheme", "Name of the Life Insurance Company"), repeated on every
  page. A row is a serial number ("12.") with its shares, % of the anchor portion, price and amount printed on
  the serial's line; the investor's name is the name-column text nearest that serial (names wrap and are centred
  on the row). Headers, TOTAL rows and sentences bound a row's name.
- Values are parsed from the printed strings into Decimal (Indian digit grouping), never computed from each other.
- Cross-checks, each a TextIssue when it fails (a Low confidence exception later, never a silent fix):
  every row's shares x price equals its amount; the rows of each table sum to its TOTAL row (shares and amount);
  the main TOTAL equals the aggregate stated in the opening paragraph; the mutual fund and insurer TOTALs equal
  the shares and % stated in the sentences above their schedules; every schedule row is one row of the main table
  (same name and shares).
- Candidates: anchor.total_shares and anchor.total_amount from the main TOTAL row (always: they are printed),
  and anchor.allocations ({name, category, shares, price, amount}) only when the rows sum to the TOTAL. A row's
  category is "Mutual fund" or "Life insurance" only when the letter's own schedule lists it (same shares and the
  same name, or a name NAME_SIMILARITY alike for OCR misreads) and that schedule's rows sum to its TOTAL; otherwise
  None, which anchor_metrics counts as Other. The category is never guessed from the name.
- OCR'd letters (s2_parse/ocr.py) read the same way: a serial's full stop may read as a comma, the "S. No." header
  may share the table header's line, digit-less marks in the value columns are ignored, and a wrapped name's words
  are put in reading order line by line, and a name line goes whole to its nearest serial (_line_groups).
- The LLM is not involved. A scanned letter is read from its OCR words (s2_parse/ocr.py).

Inputs:   the anchor filing's pages with word boxes (text_fields.load_pages)
Outputs:  TextResult of Field Candidates for the anchor group; stored with text_fields.store_candidates
          (code version anchor.1, audit action document.anchor_read)
Tests:    tests/test_anchor.py: synthetic rows and checks; the Tonbo letter's totals, subtotals and 43 rows
Design:   docs/design.md §6, §7.2
Status:   done (see docs/file-ownership.md)
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal
from difflib import SequenceMatcher

from app.core.errors import NormalisationError
from app.pipeline.s4_extract.text_fields import Box, TextCandidate, TextIssue, TextPage, TextResult
from app.pipeline.s5_validate.normalise import parse_number

CODE_VERSION = "anchor.1"
RULE = "anchor.letter"
_SERIAL = re.compile(r"^(\d{1,3})[.,]$")            # OCR may read the serial's full stop as a comma
_COUNT = re.compile(r"^\d{1,3}(?:,\d{2})*(?:,\d{3})?$|^\d{1,3}(?:,\d{3})*$")
_PCT = re.compile(r"^\d{1,3}\.\d{1,2}%$")
_AMOUNT = re.compile(r"^[\d,]+\.\d{2}$")
_KINDS = [("main", "name of the anchor investor"), ("mf", "name of the mutual fund scheme"),
          ("insurer", "name of the life insurance company")]
_HEADER_LEAD = re.compile(r"^(?:s\.?\s+)?(?:no\.?\s+)?")   # OCR may read the "S. No." column onto the line
_HEADER_END = re.compile(r"\(.\)$")   # the header's last "(₹)"; OCR may read the ₹ as "%", "®" or "¥"
NAME_SIMILARITY = 0.9            # OCR'd names: "05" read "0S", "AIA" read "AJA"; shares must also be equal
CATEGORY = {"mf": "Mutual fund", "insurer": "Life insurance"}
_NAME_X = (88.0, 255.0)          # name column: word starts between the serial column and the shares column
_VALUE_X = 255.0                 # shares, %, price and amount start right of this
_SAME_LINE = 3.5                 # pt between a serial's and its values' vertical centres
_SENTENCE = re.compile(r"([\d,]+)\s+Equity\s+Shares\s+\(i\.e\.\s+([\d.]+)%\s+of\s+the\s+total\s+allocation\s+to\s+"
                       r"Anchor\s+Investors\)\s+were\s+allocated\s+to\s+\d+\s+(domestic\s+Mutual\s+Funds|Life\s+"
                       r"Insurance\s+Companies)", re.I)
_AGGREGATE = re.compile(r"allocation\s+of\s+([\d,]+)\s+Equity\s+Shares\s+in\s+aggregate", re.I)


@dataclass
class AnchorRow:
    table: str                   # main | mf | insurer
    serial: int
    name: str
    shares: Decimal
    pct: str
    price: Decimal
    amount: Decimal
    page_index: int
    bbox: Box


@dataclass
class Total:
    table: str
    shares: Decimal
    pct: str | None
    amount: Decimal
    page_index: int
    shares_box: Box
    amount_box: Box


def _yc(w: tuple) -> float:
    return (w[1] + w[3]) / 2


def _box(words: Iterable[tuple]) -> Box:
    ws = list(words)
    return (round(min(w[0] for w in ws), 1), round(min(w[1] for w in ws), 1),
            round(max(w[2] for w in ws), 1), round(max(w[3] for w in ws), 1))


def _num(raw: str) -> Decimal:
    n = parse_number(raw)
    if n.value is None:
        raise NormalisationError(f"no number in {raw!r}")
    return n.value


def _lines(words: list[tuple]) -> list[list[tuple]]:
    """Words grouped by the text layer's (block, line), each line left to right."""
    out: dict[tuple, list[tuple]] = {}
    for w in words:
        out.setdefault((w[5], w[6]), []).append(w)
    return [sorted(ws, key=lambda w: w[0]) for ws in out.values()]


def _line_groups(words: list[tuple]) -> list[list[tuple]]:
    """Lines top to bottom, each left to right: a word within _SAME_LINE of a line's first centre is on it (OCR
    boxes of one line differ in height)."""
    lines: list[list[tuple]] = []
    for w in sorted(words, key=_yc):
        if lines and abs(_yc(w) - _yc(lines[-1][0])) < _SAME_LINE:
            lines[-1].append(w)
        else:
            lines.append([w])
    return [sorted(line, key=lambda w: w[0]) for line in lines]


def _reading_order(words: list[tuple]) -> list[tuple]:
    return [w for line in _line_groups(words) for w in line]


def _matches(name: str, shares: Decimal, rows: Iterable["AnchorRow"]) -> list["AnchorRow"]:
    """Rows with these shares and this name: identical letters and digits if any; otherwise (OCR misreads) the most
    alike names, at least NAME_SIMILARITY alike."""
    same = [r for r in rows if r.shares == shares]
    n = _norm_name(name)
    exact = [r for r in same if _norm_name(r.name) == n]
    if exact:
        return exact
    scored = [(SequenceMatcher(None, n, _norm_name(r.name)).ratio(), r) for r in same]
    best = max((s for s, _ in scored), default=0.0)
    return [r for s, r in scored if s == best] if best >= NAME_SIMILARITY else []


def _norm_name(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def read_rows(pages: list[TextPage]) -> tuple[list[AnchorRow], list[Total], list[TextIssue]]:
    rows: list[AnchorRow] = []
    totals: list[Total] = []
    issues: list[TextIssue] = []
    kind: str | None = None
    for page in pages:
        lines = _lines(page.words)
        barriers: list[float] = []                       # y of header, TOTAL and sentence lines: names stop there
        serials: list[tuple[tuple, str | None]] = []
        page_kinds: list[tuple[float, str]] = []
        for ws in lines:
            text = " ".join(w[4] for w in ws).lower()
            first = ws[0]
            for k, phrase in _KINDS:
                if re.sub(_HEADER_LEAD, "", text).startswith(phrase):
                    page_kinds.append((first[1], k))
            if any(w[4] == "TOTAL" and w[0] < _VALUE_X for w in ws):     # printed in capitals; "total" is prose
                barriers.append(_yc(first))
            elif _SERIAL.match(first[4]) and first[0] < _NAME_X[0] + 4:
                serials.append((first, None))
            elif first[0] < _NAME_X[0] + 4 and not _SERIAL.match(first[4]):
                barriers.append(_yc(first))              # a sentence, "S." / "No." header or the letterhead
        page_kinds.sort()
        headers = []                                     # (top, bottom) of each header block: to its "(₹)" line
        for y, _ in page_kinds:
            ends = [w[3] for w in page.words if _HEADER_END.search(w[4]) and y - 40 <= w[1] <= y + 60]
            headers.append((y - 2, max(ends, default=y + 12)))
            barriers.append(headers[-1][1])
        barriers.sort()

        def kind_at(y: float, _kinds=page_kinds, _carried=kind) -> str | None:
            found = [k for ky, k in _kinds if ky < y]
            return found[-1] if found else _carried       # the table carried over from the page before

        values = [w for w in page.words if w[0] >= _VALUE_X and any(c.isdigit() for c in w[4])]   # not OCR's stray "-"
        names = [w for w in page.words if _NAME_X[0] <= w[0] < _NAME_X[1]
                 and not _SERIAL.match(w[4]) and w[4] != "TOTAL"]

        def region(y: float, _b=barriers) -> tuple[float, float]:
            above = [b for b in _b if b <= y]
            below = [b for b in _b if b > y]
            return (above[-1] if above else -1.0, below[0] if below else 1e9)

        serial_words = [s for s, _ in serials]
        owner: dict[int, list[tuple]] = {i: [] for i in range(len(serial_words))}
        body = [w for w in names if not any(top <= _yc(w) <= bottom for top, bottom in headers)]   # not the
        for line in _line_groups(body):                   # header's own "Name of the ..." words; whole lines
            y = sum(_yc(w) for w in line) / len(line)
            lo, hi = region(y)
            near = [(abs(_yc(s) - y), i) for i, s in enumerate(serial_words) if lo < _yc(s) < hi]
            if near:
                owner[min(near)[1]].extend(line)
        for i, s in enumerate(serial_words):
            line_vals = sorted((w for w in values if abs(_yc(w) - _yc(s)) < _SAME_LINE), key=lambda w: w[0])
            texts = [w[4] for w in line_vals]
            name_words = _reading_order(owner[i])
            name = " ".join(w[4] for w in name_words)
            table = kind_at(_yc(s))
            if (len(texts) != 4 or not _COUNT.match(texts[0]) or not _PCT.match(texts[1])
                    or not _AMOUNT.match(texts[2]) or not _AMOUNT.match(texts[3]) or table is None):
                issues.append(TextIssue("anchor.allocations", page.page_index, _box([s, *line_vals]),
                                        " ".join(texts), f"row {s[4]} {name!r}: not shares, %, price and amount"))
                continue
            rows.append(AnchorRow(table, int(_SERIAL.match(s[4]).group(1)), name, _num(texts[0]), texts[1],
                                  _num(texts[2]), _num(texts[3]), page.page_index,
                                  _box([s, *name_words, *line_vals])))
        for ws in lines:
            tot = [w for w in ws if w[4] == "TOTAL" and w[0] < _VALUE_X]
            if not tot:
                continue
            vals = sorted((w for w in values if abs(_yc(w) - _yc(tot[0])) < _SAME_LINE), key=lambda w: w[0])
            counts = [w for w in vals if _COUNT.match(w[4])]
            pcts = [w for w in vals if _PCT.match(w[4])]
            amounts = [w for w in vals if _AMOUNT.match(w[4])]
            table = kind_at(_yc(tot[0]))
            if len(counts) != 1 or not amounts or table is None:
                issues.append(TextIssue("anchor.total_amount", page.page_index, _box(tot + vals),
                                        " ".join(w[4] for w in vals), "TOTAL row is not shares and amount"))
                continue
            totals.append(Total(table, _num(counts[0][4]), pcts[0][4] if pcts else None, _num(amounts[-1][4]),
                                page.page_index, _box(counts), _box(amounts[-1:])))
        if page_kinds:
            kind = page_kinds[-1][1]
    return rows, totals, issues


def check(rows: list[AnchorRow], totals: list[Total], text: str) -> list[str]:
    """The cross-checks; each failure is one sentence."""
    out: list[str] = []
    for r in rows:
        if r.shares * r.price != r.amount:
            out.append(f"{r.table} row {r.serial} {r.name!r}: {r.shares} x {r.price} is not the printed {r.amount}")
    by_table = {t.table: t for t in totals}
    for table in ("main", "mf", "insurer"):
        part = [r for r in rows if r.table == table]
        t = by_table.get(table)
        if t is None:
            if part:
                out.append(f"{table} table: no TOTAL row")
            continue
        if sum((r.shares for r in part), Decimal(0)) != t.shares:
            out.append(f"{table} table: rows sum to {sum(r.shares for r in part)} shares, TOTAL prints {t.shares}")
        if sum((r.amount for r in part), Decimal(0)) != t.amount:
            out.append(f"{table} table: rows sum to ₹{sum(r.amount for r in part)}, TOTAL prints ₹{t.amount}")
    if (m := _AGGREGATE.search(text)) and "main" in by_table and _num(m.group(1)) != by_table["main"].shares:
        out.append(f"opening paragraph states {m.group(1)} shares, TOTAL prints {by_table['main'].shares}")
    for m in _SENTENCE.finditer(text):
        table = "mf" if "mutual" in m.group(3).lower() else "insurer"
        t = by_table.get(table)
        if t is None:
            out.append(f"{m.group(3)}: stated, but no schedule TOTAL row read")
        elif _num(m.group(1)) != t.shares or (t.pct and t.pct.rstrip("%") != m.group(2)):
            out.append(f"{m.group(3)}: stated {m.group(1)} shares ({m.group(2)}%), "
                       f"schedule TOTAL prints {t.shares} ({t.pct})")
    main = [r for r in rows if r.table == "main"]
    for r in rows:
        if r.table == "main":
            continue
        hits = _matches(r.name, r.shares, main)
        if len(hits) != 1:
            out.append(f"{r.table} schedule row {r.serial} {r.name!r} ({r.shares} shares) is "
                       f"{'not' if not hits else 'more than once'} in the main table")
    return out


def extract_anchor(pages: list[TextPage]) -> TextResult:
    pages = [p for p in pages if p.words]
    out = TextResult()
    if not pages:
        return out
    rows, totals, out.issues = read_rows(pages)
    text = " ".join(w[4] for p in pages for w in p.words)
    problems = check(rows, totals, text)
    main_total = next((t for t in totals if t.table == "main"), None)
    first = pages[0].page_index
    if main_total is None:
        out.issues.append(TextIssue("anchor.total_amount", first, None, None, "no TOTAL row in the anchor table"))
        return out
    out.candidates.append(TextCandidate("anchor.total_shares", main_total.shares, f"{main_total.shares}", None,
                                        "shares", main_total.page_index, main_total.shares_box, RULE))
    out.candidates.append(TextCandidate("anchor.total_amount", main_total.amount, f"{main_total.amount}", "₹", "INR",
                                        main_total.page_index, main_total.amount_box, RULE))
    for p in problems:
        out.issues.append(TextIssue("anchor.allocations", main_total.page_index, None, None, p))
    main = [r for r in rows if r.table == "main"]
    if any(p.startswith(("main", "opening")) for p in problems):
        return out                                   # rows that do not sum to the TOTAL are not a list to rely on
    if not main:
        return out
    # a schedule names categories only when its rows sum to its TOTAL (else a misread header may have mixed them)
    trusted = [k for k in ("mf", "insurer") if not any(p.startswith(f"{k} table") for p in problems)]
    listed = [r for r in rows if r.table in trusted]
    allocations = []
    for r in main:
        cats = sorted({CATEGORY[x.table] for x in _matches(r.name, r.shares, listed)})
        allocations.append({"name": r.name, "category": cats[0] if len(cats) == 1 else None, "shares": str(r.shares),
                            "price": str(r.price), "amount": str(r.amount), "page_index": r.page_index,
                            "bbox": list(r.bbox)})
    first_rows = [r for r in main if r.page_index == main[0].page_index]
    box = (min(r.bbox[0] for r in first_rows), min(r.bbox[1] for r in first_rows),
           max(r.bbox[2] for r in first_rows), max(r.bbox[3] for r in first_rows))
    out.candidates.append(TextCandidate("anchor.allocations", allocations, f"{len(main)} anchor investors", "₹",
                                        None, main[0].page_index, box, RULE))
    return out
