"""
Reads the listed industry peers from the offer document's "Comparison of accounting ratios with listed industry peers"
table (Basis for offer price) into valuation.peers, from the text layer (design §6, §7.1).

- Table (s4_extract/word_table.py): the first of the section whose header names a P/E column and at least two of EPS,
  RoNW, NAV, face value, price and revenue. A section that prints the comparison twice, on standalone and on
  consolidated figures: the table whose highest and lowest P/E are the ones the section states, else the consolidated
  one; which it was is said in the note. Columns are known by their headings, in any order; a column no heading
  names is not read. Companies are the rows: the issuer's own (above the "Listed peers" line, by its name, or by the
  placeholder it prints for its P/E) is no peer, nor is a line of averages.
- Values are the printed strings parsed into Decimal, without footnote marks; "NA", "NM", "[●]" and a figure in another
  currency are None. Revenue is stored in ₹ million from the unit the table prints. Each peer keeps its own basis where
  the table prints one, and the price date the header or the notes state; the P/E is the document's, not recomputed.
  Where a P/E is printed on basic and on diluted EPS, the diluted one is read.
- Check on the reading: P/E is the closing price over the (diluted or basic) EPS, within the rounding of the three. If
  most peers fail it and the P/E column's highest and lowest are not those the section prints, the columns are not
  what they seem: an issue, nothing stored. Otherwise a peer that fails is the document's own figure: stored, named in
  the note, and flagged by s5_validate/sanity_checks.py, as is a printed average that is not the table's.
- The printed average P/E is its own cited field (valuation.peer_pe_average, from the summary sentence or the
  highest / lowest / average table); the median is calculated (calculations.yaml peer_median_pe), never read.
- "There are no listed companies in India ... comparable" with no such table: valuation.no_listed_peers, cited, which
  makes the two fields Not applicable by rule (catalogue/fields.yaml).
- A peer reported on a basis other than the rest (Tonbo: Data Patterns, standalone) is named in the table's note.
- The LLM is not involved.

Inputs:   the offer document's pages in the Basis for offer price section, with word boxes; the issuer's name
Outputs:  TextResult with a valuation.peers candidate (list of dicts, numbers as strings) and, where printed, a
          valuation.peer_pe_average candidate; or valuation.no_listed_peers; or the issues. Stored with
          text_fields.store_candidates (code version peers.4, audit action document.peers_read)
Tests:    tests/test_peers.py: tables in several layouts and the checks; the Tonbo RHP's five peers (printed page 141)
Design:   docs/design.md §6, §7.1
Status:   done (see docs/file-ownership.md)
"""

import re
from collections.abc import Iterable
from decimal import ROUND_HALF_UP, Decimal

from app.core.errors import NormalisationError
from app.pipeline.s4_extract.text_fields import TextCandidate, TextIssue, TextPage, TextResult, joined_text, reading_text
from app.pipeline.s4_extract.word_table import BASIS, MARKS, NONE, NUMBER, WordRow, WordTable, find_tables
from app.pipeline.s5_validate.normalise import DATE_PATTERN, parse_date, parse_number

CODE_VERSION = "peers.4"
SECTION = "Basis for offer price"
FIELD = "valuation.peers"
AVERAGE = "valuation.peer_pe_average"
NONE_LISTED = "valuation.no_listed_peers"
_ROLES = (                                        # on the heading without its spaces, in lower case; the first that fits
    ("basis", r"standalone.*consolidated|consolidated.*standalone"),
    ("pe", r"p/e|(?<!o)peratio|pricetoearning|price/earning|priceearning|^pe\b"),            # not in "operations"
    ("eps", r"eps|earnings?per(?:equity)?share"),
    ("ronw", r"ronw|returnon(?:average|the)?networth"),
    ("nav", r"nav|netassetvalue"),
    ("price", r"closing(?:market|share)?price|marketprice|shareprice|\bcmp"),
    ("face_value", r"facevalu"),
    ("revenue", r"^(?!.*(?:netrevenue|growth|cagr)).*(?:revenue|^sales)"),
)
_MILLION = (("crore", Decimal(10)), ("lakh", Decimal("0.1")), ("lac", Decimal("0.1")), ("million", Decimal(1)),
            ("mn", Decimal(1)))
_GROUP = re.compile(r"^\W*(?:(?:indian|global|foreign|other|domestic|international|(?:and\s*)?(?:un)?listed|industry)\s+)*"
                    r"(?:peers?(?:\s+(?:group|compan(?:y|ies)|set))?|(?:compan|entit)ies)\b[^A-Za-z]*$", re.I)
_OWN = re.compile(r"^(?:our|the|issuer) company\b|^company$|^issuer\b", re.I)
_TOTAL = re.compile(r"^(?:(?:industry|peers?)\s+)?(?:average|mean|median|composite|highest|lowest|high|low)\b", re.I)
_BASES = {"s": "Standalone", "c": "Consolidated"}
_PLACEHOLDER = re.compile(r"^\[\s*[●•.]\s*\]")
_N = r"(?P<{}>\d[\d,]*(?:\.\d+)?)\s?x?[*^#@$~†‡&]*"
_SUMMARY = (
    re.compile(r"highest\s+P/E\s+ratio\s+is\s+(?P<hi>[\d.]+),?\s+the\s+lowest\s+P/E\s+ratio\s+is\s+(?P<lo>[\d.]+)"
               r",?\s+and\s+the\s+average\s+P/E\s+ratio\s+is\s+(?P<avg>[\d.]+?)\.?(?=\s|$)", re.S),
    re.compile(rf"\bHighest\s+{_N.format('hi')}\s(?:[^%]{{0,120}}?\s)??Lowest\S{{0,3}}\s+{_N.format('lo')}\s"
               rf"(?:[^%]{{0,120}}?\s)??(?:Industry\s+)?(?:Average|Composite)\s+{_N.format('avg')}(?=\s|$)", re.S),
)
_NO_PEERS = re.compile(r"(?:There\s+(?:are|is)\s+no|(?:our\s+Company|we)\s+do(?:es)?\s+not\s+have\s+any)\s+"
                       r"(?:directly\s+)?(?:comparable\s+)?listed\s+(?:industry\s+)?(?:compan(?:y|ies)|peers?|entit(?:y|ies))\b"
                       r"[^.]{0,300}\.", re.I)
# A word in small letters that is none of a name's own is the rest of the word before it: "Engineer ing", "Unicommer ce"
_REST = r"(?!(?:of|and|the|for|in|de|as|known|formerly|ltd|limited|pvt|private|plc|inc|co|llp)\b)[a-z]{1,8}\b"
_PRICE_DATE = re.compile(rf"closing\s+(?:market\s+|share\s+)?price[^.]{{0,160}}?\s(?:on|at|of|dated)\s+(?P<date>{DATE_PATTERN})",
                         re.I | re.S)


def _squeezed(text: str) -> str:
    return re.sub(r"[\s\-–—]+", "", text).lower()


def _basis(cell: str) -> re.Match | None:
    return BASIS.match(re.sub(r"[^A-Za-z]", "", cell))                      # "Standalone *", "Consolidat ed"


def _roles(table: WordTable) -> dict[str, int]:
    """The column of each value, from the headings: "eps_basic", "eps_diluted", "eps" (not said which), "pe", ..."""
    out: dict[str, int] = {}
    eps_over = re.search(r"eps|earnings?per", _squeezed(table.header))         # one "EPS" over "Basic" and "Diluted"
    for c, head in enumerate(table.heads):
        text = _squeezed(head)
        role = next((name for name, pattern in _ROLES if re.search(pattern, text)), None)
        if role is None and eps_over and re.search(r"^\W*(?:basic|diluted)", text):
            role = "eps"
        if role in ("eps", "pe"):
            basic, diluted = "basic" in text, "diluted" in text
            if role == "eps" and basic and diluted:
                out.setdefault("eps_basic", c)
                out.setdefault("eps_diluted", c)
                continue
            role += "_basic" if basic and not diluted else "_diluted" if diluted and not basic else ""
        if role:
            out.setdefault(role, c)
        elif (said := [r.cells[c] for r in table.rows if r.cells[c]]) and all(map(_basis, said)):
            out.setdefault("basis", c)                                      # headed "Latest financial year"
    pe = next((out[k] for k in ("pe_diluted", "pe", "pe_basic") if k in out), None)
    if pe is not None:
        out["pe"] = pe
    return out


def _wanted(table: WordTable) -> bool:
    cols = _roles(table)
    return "pe" in cols and sum(any(k in cols for k in ks) for ks in (
        ("eps", "eps_basic", "eps_diluted"), ("ronw",), ("nav",), ("face_value",), ("price",), ("revenue",))) >= 2


def _name(raw: str) -> str:
    text = re.sub(r"\s*\([“\"][^”\"]{1,40}[”\"]\)", "", " ".join(raw.split()))
    text = re.sub(r"(?<=\w)- (?=\w)", "-", re.sub(rf"(?<=[A-Za-z]) (?={_REST})", "", text))   # words cut at a line end
    while (short := re.sub(MARKS + r"[%:]?$", "", text).strip()) != text:
        text = short
    return text


def _same_company(name: str, issuer: str | None) -> bool:
    def key(s: str) -> str:
        return re.sub(r"[^a-z0-9]", "", re.sub(r"\b(?:limited|ltd)\b", "", s.lower()))
    return bool(issuer) and key(name) == key(issuer)


def _peers(table: WordTable, cols: dict[str, int], issuer: str | None) -> list[tuple[str, WordRow]]:
    grouped = any(r.group for r in table.rows)
    out = []
    for row in table.rows:
        name = _name(row.name)
        if grouped and not row.group or not name or _OWN.match(name) or _TOTAL.match(name) or _same_company(name, issuer) \
                or any(_PLACEHOLDER.match(row.cells[cols[k]]) for k in ("pe", "price") if k in cols):
            continue
        out.append((name, row))
    return out


def _half(value: Decimal) -> Decimal:
    return Decimal(1).scaleb(value.as_tuple().exponent) / 2      # half the last printed digit


def pe_agrees(pe: Decimal, price: Decimal, eps: Decimal) -> bool:
    """Whether a printed P/E is the printed price over the printed EPS, within the rounding of the three."""
    if eps == 0:
        return False
    tolerance = _half(pe) + (_half(price) + abs(pe) * _half(eps)) / abs(eps)
    return abs(pe - price / eps) <= tolerance


def _price_date(head: str, notes: str) -> str | None:
    """The date the closing prices are of: in the price column's heading, else in the notes; None if they give two."""
    head = re.sub(r"\b([A-Z][a-z]{1,8})\s([a-z]{1,3})\b(?=\s\d)", r"\1\2", head)     # "Septembe r 17, 2026"
    for text, pattern in ((head, re.compile(rf"(?P<date>{DATE_PATTERN})", re.I)), (notes, _PRICE_DATE)):
        dates = set()
        for m in pattern.finditer(text):
            try:
                dates.add(parse_date(m["date"]))
            except NormalisationError:
                continue
        if len(dates) == 1:
            return dates.pop().isoformat()
    return None


def extract_peers(pages: Iterable[TextPage], *, issuer: str | None = None) -> TextResult:
    out = TextResult()
    pages = sorted((p for p in pages if p.section == SECTION), key=lambda p: p.page_index)
    tables = [(t, peers) for t in find_tables(pages, _wanted, group=_GROUP) if (peers := _peers(t, _roles(t), issuer))]
    if tables:
        stated = _summary(joined_text(pages).text)
        table, peers = max(tables, key=lambda tp: (_ends(*tp) == stated[:2] if stated else False, tp[0].basis == "Consolidated"))
        _read_table(out, table, peers, pages, len(tables))
        return out
    for page in pages:
        rt = reading_text(page.words)
        if m := _NO_PEERS.search(rt.text):
            out.candidates.append(TextCandidate(NONE_LISTED, "yes", " ".join(m.group().split())[:400], None, None,
                                                page.page_index, rt.box([m.span()]), "peers.none_listed"))
            break
    return out


def _summary(text: str) -> tuple[Decimal, Decimal, Decimal] | None:
    """The highest, lowest and average P/E of the peers as the section states them."""
    m = next((m for pattern in _SUMMARY if (m := pattern.search(text))), None)
    return m and tuple(Decimal(m[k].replace(",", "")) for k in ("hi", "lo", "avg"))


def _ends(table: WordTable, companies: list[tuple[str, WordRow]]) -> tuple[Decimal, Decimal] | None:
    """The highest and the lowest P/E in the table."""
    pes = []
    for _, row in companies:
        text = row.cells[_roles(table)["pe"]].strip()
        if (m := NUMBER.match(text)) and not NONE.match(text):
            try:
                pes.append(parse_number(m["n"].replace("%", "")).value)
            except NormalisationError:
                continue
    return (max(pes), min(pes)) if pes else None


def _read_table(out: TextResult, table: WordTable, companies: list[tuple[str, WordRow]], pages: list[TextPage],
                tables: int = 1) -> None:
    cols = _roles(table)
    problems, unread, remarks, checked, peers = [], [], [], 0, []

    def cell(row: WordRow, key: str) -> str:
        return row.cells[cols[key]].strip() if key in cols else ""

    def number(name: str, row: WordRow, key: str) -> Decimal | None:
        text = cell(row, key)
        if not text or NONE.match(text):
            return None
        try:
            return parse_number(NUMBER.match(text)["n"].replace("%", "")).value
        except (NormalisationError, TypeError):                  # a misprint ("1,4110.85") or another currency
            unread.append(f"{name}: {key.replace('_', ' ')} {text!r} is no plain figure, not read")
            return None

    after = " ".join(reading_text(p.words).text for p in pages if table.page_index <= p.page_index <= table.pages[-1] + 1)
    price_as_on = _price_date(table.heads[cols["price"]] if "price" in cols else "", after)
    unit = _squeezed(table.heads[cols["revenue"]]) if "revenue" in cols else ""
    factor = next((f for word, f in _MILLION if word in unit), None)
    for name, row in companies:
        n = {k: number(name, row, k) for k in ("face_value", "price", "pe", "eps", "eps_basic", "eps_diluted", "ronw", "nav",
                                               "revenue")}
        basis = _basis(cell(row, "basis"))
        revenue = None if n["revenue"] is None or factor is None else n["revenue"] * factor
        peers.append({"name": name, "basis": _BASES[basis[0][0].lower()] if basis else None, **{
            k: None if v is None else str(v) for k, v in (
                ("revenue_inr_mn", revenue), ("face_value", n["face_value"]), ("price", n["price"]), ("pe", n["pe"]),
                ("eps_basic", n["eps_basic"]), ("eps_diluted", n["eps_diluted"]), ("ronw_pct", n["ronw"]),
                ("nav", n["nav"]))}, "price_as_on": price_as_on})
        eps = [v for v in (n["eps_diluted"], n["eps_basic"], n["eps"]) if v]
        if n["pe"] and n["price"] and eps:
            checked += 1
            if not any(pe_agrees(n["pe"], n["price"], e) for e in eps):
                problems.append(f"{name}: P/E {n['pe']} is not the closing price {n['price']} / EPS {eps[0]} = "
                                f"{n['price'] / eps[0]:.2f}")
    if "eps" in cols and "eps_diluted" not in cols and "eps_basic" not in cols:
        remarks.append("the table does not say whether its EPS is basic or diluted")
    if tables > 1:
        on = f", on {table.basis.lower()} figures" if table.basis else ""
        remarks.append(f"one of {tables} such tables in the section{on}")

    pes = [Decimal(p["pe"]) for p in peers if p["pe"] is not None]
    text = joined_text(pages)
    summary = next((m for pattern in _SUMMARY if (m := pattern.search(text.text))), None)
    note, ends_match = "no printed highest/lowest/average P/E to check against", False
    if summary is not None and pes:
        printed = {k: Decimal(summary[k].replace(",", "")) for k in ("hi", "lo", "avg")}
        ends_match = (max(pes), min(pes)) == (printed["hi"], printed["lo"])
        last = Decimal(1).scaleb(printed["avg"].as_tuple().exponent)
        avg = (sum(pes, Decimal(0)) / len(pes)).quantize(last, rounding=ROUND_HALF_UP)
        wrong = [f"the section prints the {label} P/E as {printed[k]}; the table gives {mine}" for label, k, mine, by in
                 (("highest", "hi", max(pes), 0), ("lowest", "lo", min(pes), 0), ("average", "avg", avg, last))
                 if abs(printed[k] - mine) > by]
        note = "; ".join(wrong) or "highest, lowest and average P/E match the section's summary"
    if not pes or len(problems) * 2 > checked and not ends_match:
        out.issues.append(TextIssue(FIELD, table.page_index, table.bbox, "; ".join(p["name"] for p in peers)[:200],
                                    "; ".join(problems) or "peer table found but no P/E read in it"))
        return
    raw = f"{len(peers)} listed peers as printed ({'; '.join(p['name'] for p in peers)})"
    if price_as_on is not None and "price" in cols:
        d = parse_date(price_as_on)
        raw += f"; P/E on closing prices as on {d:%B} {d.day}, {d.year}"
    raw += "; " + "; ".join([note, *problems, *unread, *remarks])
    bases = {p["basis"] for p in peers if p["basis"]}
    if len(bases) > 1:
        for basis in sorted(bases):
            if (odd := [p["name"] for p in peers if p["basis"] == basis]) and len(odd) < len(peers) / 2:
                raw += f"; reported on a {basis.lower()} basis: {', '.join(odd)}"
    out.candidates.append(TextCandidate(FIELD, peers, raw, None, None, table.page_index, table.bbox, "peers.table"))
    if summary is not None:
        page_index, box = text.cite([summary.span("avg")])
        if box is not None:
            out.candidates.append(TextCandidate(AVERAGE, Decimal(summary["avg"].replace(",", "")), summary["avg"], "x", "x",
                                                page_index, box, "peers.summary_average"))
