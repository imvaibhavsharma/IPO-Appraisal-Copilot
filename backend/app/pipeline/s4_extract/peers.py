"""
Reads the listed industry peers from the RHP's "Comparison of accounting ratios with listed industry peers" table
(Basis for offer price) into valuation.peers, from the text layer (design §6, §7.1).

- Layout: the SEBI table's header names its columns in a fixed order: company, standalone/consolidated, revenue
  from operations (₹ million), face value, closing price as on <date>, P/E, EPS basic, EPS diluted, RoNW (%),
  NAV. Only that header is read; another layout gives nothing (never a guess at the columns). The issuer's own
  row ("Our Company") is not a peer.
- Values are the printed strings parsed into Decimal; "NA" is None. Each peer keeps its own basis and the price
  date the RHP prints; the P/E is the RHP's, not recomputed.
- Cross-checks, each failing one an issue and nothing stored: every peer's P/E equals its closing price divided by
  its diluted EPS, within the rounding of the three printed figures; where the section prints the peer set's
  highest, lowest and average P/E, they equal the table's (average rounded half up to two decimals).
- The printed average P/E is its own cited field (valuation.peer_pe_average, the summary sentence's figure), stored
  only when it matches the table; the median is calculated (calculations.yaml peer_median_pe), never read.
- A peer reported on a basis other than the rest (Tonbo: Data Patterns, standalone) is named in the table's note.
- The LLM is not involved.

Inputs:   the offer document's pages in the Basis for offer price section, with word boxes
Outputs:  TextResult with a valuation.peers candidate (list of dicts, numbers as strings) and, where printed, a
          valuation.peer_pe_average candidate, or the issues; stored with text_fields.store_candidates (code
          version peers.2, audit action document.peers_read)
Tests:    tests/test_peers.py: synthetic table and checks; the Tonbo RHP's five peers (printed page 141)
Design:   docs/design.md §6, §7.1
Status:   done (see docs/file-ownership.md)
"""

import re
from collections.abc import Iterable
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal

from app.core.errors import NormalisationError
from app.pipeline.s4_extract.text_fields import TextCandidate, TextIssue, TextPage, TextResult, reading_text
from app.pipeline.s5_validate.normalise import NumberKind, parse_number

CODE_VERSION = "peers.2"
SECTION = "Basis for offer price"
FIELD = "valuation.peers"
AVERAGE = "valuation.peer_pe_average"
_R = r"(?:₹|`|Rs\.?)"
_HEADER = re.compile(
    r"Comparison\s+of\s+accounting\s+ratios\s+with\s+listed\s+industry\s+peers\s+Name\s+of\s+the\s+Company\s+"
    r"Standalone\s*/\s*Consolidated\s+Revenue\s+from\s+Operations\s+\(" + _R + r"\s+in\s+million\)\s+"
    r"Face\s+Value\s+per\s+Equity\s+Share\s+\(" + _R + r"\)\s+Closing\s+price\s+as\s+on\s+"
    r"(?P<date>[A-Z][a-z]+\s+\d{1,2},\s+\d{4})\s+P/E\s+EPS\s+\(Basic\)\s+\(" + _R + r"\)\s+EPS\s+\(Diluted\)\s+\("
    + _R + r"\)\s+RoNW\s+\(%\)\s+NAV\s+\(" + _R + r"\s+per\s+share\)", re.S)
_N = r"(?:\(?-?\d[\d,]*(?:\.\d+)?\)?|NA|N\.A\.|NM|-)"
_ROW = re.compile(rf"\s*(?P<name>\S.{{1,150}}?)\s+(?P<basis>Consolidated|Standalone)\s+(?P<rev>{_N})\s+(?P<fv>{_N})\s+"
                  rf"(?P<price>{_N})\s+(?P<pe>{_N})\s+(?P<eps_b>{_N})\s+(?P<eps_d>{_N})\s+(?P<ronw>{_N})\s+"
                  rf"(?P<nav>{_N})(?=\s|$)", re.S)
_SUMMARY = re.compile(r"highest\s+P/E\s+ratio\s+is\s+(?P<hi>[\d.]+),?\s+the\s+lowest\s+P/E\s+ratio\s+is\s+(?P<lo>[\d.]+)"
                      r",?\s+and\s+the\s+average\s+P/E\s+ratio\s+is\s+(?P<avg>[\d.]+?)\.?(?=\s|$)", re.S)
HALF = Decimal("0.005")
COLUMNS = (("revenue_inr_mn", "rev"), ("face_value", "fv"), ("price", "price"), ("pe", "pe"), ("eps_basic", "eps_b"),
           ("eps_diluted", "eps_d"), ("ronw_pct", "ronw"), ("nav", "nav"))


def _num(raw: str) -> Decimal | None:
    if raw.strip().upper() in {"NM", "-"}:
        return None
    n = parse_number(raw)
    return None if n.kind == NumberKind.NOT_AVAILABLE else n.value


def _pe_check(name: str, row: dict) -> str | None:
    price, pe, eps = row["price"], row["pe"], row["eps_diluted"]
    if price is None or pe is None or eps is None or eps == 0:
        return None
    tolerance = HALF + (HALF + abs(pe) * HALF) / abs(eps)          # rounding of P/E, price and EPS
    if abs(pe - price / eps) > tolerance:
        return f"{name}: P/E {pe} is not the closing price {price} / diluted EPS {eps} = {price / eps:.2f}"
    return None


def extract_peers(pages: Iterable[TextPage]) -> TextResult:
    out = TextResult()
    pages = [p for p in pages if p.section == SECTION]
    summary, summary_at = None, None
    for page in pages:
        rt = reading_text(page.words)
        if summary is None and (s := _SUMMARY.search(rt.text)):
            summary, summary_at = s, (page.page_index, rt)
    for page in pages:
        rt = reading_text(page.words)
        head = _HEADER.search(rt.text)
        if head is None:
            continue
        price_date = datetime.strptime(" ".join(head.group("date").split()), "%B %d, %Y").date()
        end = re.search(r"\s(?:Source|Notes?)\s*:", rt.text[head.end():])
        body_end = head.end() + (end.start() if end else len(rt.text) - head.end())
        peers, spans, problems = [], [], []
        pos = head.end()
        while (m := _ROW.match(rt.text, pos, body_end)) is not None:
            pos = m.end()
            name = " ".join(m.group("name").split())
            if name.casefold() in {"our company", "the company"}:
                continue
            try:
                row = {key: _num(m.group(g)) for key, g in COLUMNS}
            except NormalisationError as e:
                problems.append(f"{name}: {e}")
                continue
            if (why := _pe_check(name, row)) is not None:
                problems.append(why)
            spans.append((m.start("name"), m.end()))
            peers.append({"name": name, "basis": m.group("basis"), **{k: None if v is None else str(v)
                          for k, v in row.items()}, "price_as_on": price_date.isoformat()})
        box = rt.box([(head.start(), head.end()), *spans])
        if not peers or box is None:
            out.issues.append(TextIssue(FIELD, page.page_index, box or (0, 0, 0, 0), rt.text[head.start():pos][:200],
                                        "peer table header found but no peer row read"))
            return out
        pes = [Decimal(p["pe"]) for p in peers if p["pe"] is not None]
        note = "no printed highest/lowest/average P/E to check against"
        if summary is not None and pes:
            avg = (sum(pes, Decimal(0)) / len(pes)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            for label, printed, mine in (("highest", summary.group("hi"), max(pes)),
                                         ("lowest", summary.group("lo"), min(pes)), ("average", summary.group("avg"), avg)):
                if Decimal(printed) != mine:
                    problems.append(f"the section prints the {label} P/E as {printed}; the table gives {mine}")
            note = "highest, lowest and average P/E match the section's summary"
        raw = (f"{len(peers)} listed peers as printed ({'; '.join(p['name'] for p in peers)}); P/E on closing prices "
               f"as on {head.group('date')}; {note}")
        bases = {p["basis"] for p in peers}
        if len(bases) > 1:
            for basis in sorted(bases):
                if (odd := [p["name"] for p in peers if p["basis"] == basis]) and len(odd) < len(peers) / 2:
                    raw += f"; reported on a {basis.lower()} basis: {', '.join(odd)}"
        if problems:
            out.issues.append(TextIssue(FIELD, page.page_index, box, raw[:200], "; ".join(problems)))
            return out
        out.candidates.append(TextCandidate(FIELD, peers, raw, None, None, page.page_index, box, "peers.table"))
        if summary is not None and pes:
            at, srt = summary_at
            if (avg_box := srt.box([summary.span("avg")])) is not None:
                out.candidates.append(TextCandidate(AVERAGE, Decimal(summary.group("avg")), summary.group("avg"), "x",
                                                    "x", at, avg_box, "peers.summary_average"))
        return out
    return out
