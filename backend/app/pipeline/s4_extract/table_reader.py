"""
Method A: maps parsed table cells to catalogue fields by row label and column header (design §4.4).

- Statement: each table is a balance sheet, P&L, cash flow or other financial information (accounting ratios,
  non-GAAP reconciliations, capitalisation statement). The nearest title printed above it decides: a line that is a
  title from end to end ("Annexure II - Restated Consolidated Statement of Profit and Loss for the year ended ..."),
  never a sentence that mentions one. Without a title it is decided by its marker rows (catalogue/row_labels.yaml).
  A field is read only from a table of its own statement, so the cash flow's "Finance costs" adjustment is never the
  P&L line. A caller may read only some statements from a section (MD&A gives only other financial information,
  never a second P&L).
- Reading order (read_tables): a table with no title of its own carries on the statement before it. Once the notes
  start, untitled tables are notes, whatever their rows say (a segment note prints revenue, finance costs, profit
  before tax and total assets too), until the next statement title.
- Row: the printed label (catalogue/row_labels.yaml), compared in one canonical form: numbering ("XIV.", "(a)"),
  "restated", "(loss)" beside profit and the period/year wording are dropped, then the label must be equal, or
  followed only by a bracket (a unit, a note, a formula). Never across words: "Total equity" is not "Total equity
  and liabilities". A bracket that changes the line ("before exceptional items", "discontinued") is not accepted.
  "Basic" and "Diluted" are read only under a heading that says earnings per share.
- Lines worded alike, or freely, are told apart by where they stand: "Borrowings" by the nearest heading above it
  (non-current or current liabilities), "Trade payables" lines by their own heading, an exchange difference or cash
  acquired only between the financing total and the closing cash, a bare "Total" only right below the taxes, and the
  closing cash printed as a heading by the line that adds up its parts. "Exceptional items" printed as a heading
  gives the one line below it that has a figure. Where one table prints a field under several wordings, the first of
  them in the catalogue is read. Nothing below the signatures is read.
- The capitalisation statement counts the current maturities of long-term loans with the non-current borrowings; the
  balance sheet has them in the current ones. A table that says so gives no current borrowings: two splits of one
  total are not a contradiction.
- Another company's or a pro forma statement, and figures "as per Indian GAAP" beside the restated ones, are not read.
- A total the statement leaves out (taxes, liabilities, other equity) is added up from its printed parts only where the
  same statement proves the sum (added_up.py), and a line whose wording is not the field's own name (row_labels.yaml
  `another_name`) is read where the table prints none under it. Both say so in the candidate's note.
- Column: the period from the column's header path ("For the year ended March 31, 2026" and "Fiscal ended March 31,
  2026" are FY26; "For the period ended June 30, 2026" is a stub counted from the fiscal year start; "As at ..." is an
  as-on date; a date alone is an as-on date in a balance sheet and a period ended then in a P&L or cash flow), and the
  reporting basis from s4_extract/period_basis.py (the header's own word, else the document's statements). A header
  that says anything beyond a period, a basis and a unit ("... Trading", "% of total income", "Ind AS adjustments")
  gives no period. A bare year takes the banner beside it ("Fiscal", "As at") only when the banner's column and the
  bare years next to it run in consecutive years ("2026 | Fiscal 2025 | 2024"). Note columns are skipped.
  A stock line (a balance sheet line, or a line row_labels.yaml marks stock) in an "as at and for the year" or a
  fiscal column is read as at the period's end; a flow line in a column that is only "as at" is refused.
- Value: parsed from the printed string into Decimal; currency through the table's unit note into ₹. Per-share
  values stay in ₹ per share.
- A balance sheet that prints only "Total" on both sides: the assets total is read only where it equals the other.
- Never a guess. A cell that is not one number (two values run together where a column rule was missed), a column
  whose period or basis is unknown, cash "used in" printed as a positive figure, or a currency table with no unit
  note gives a ReadIssue (a Low confidence exception later), not a candidate. NA cells give nothing; a dash is nil
  (zero), as printed.
- A field matched twice in one column gives two candidates; the resolver raises the conflict.
- The LLM is not involved. Candidates carry page index, cell box, row groups and column header as the header path.

Inputs:   parsed Tables (s2_parse/tables.py), basis statements (period_basis), field types (catalogue/fields.yaml)
Outputs:  TableCandidate and ReadIssue lists; store_candidates writes Field Candidates (method Parser),
          once each (dedupe key), with the page's printed label and section, and audits the read
Tests:    tests/test_table_reader.py: synthetic tables; Tonbo RHP restated figures match the gold set with boxes
Design:   docs/design.md §4.4, §4.5
Status:   done (see docs/file-ownership.md)
"""

import calendar
import hashlib
import logging
import re
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal
from difflib import SequenceMatcher
from functools import lru_cache, partial
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.audit_chain import append_event
from app.core.errors import NormalisationError
from app.models.document import Document
from app.models.enums import ExtractionMethod, PeriodType, ReportingBasis
from app.models.field_candidate import FieldCandidate
from app.models.page import Page
from app.pipeline.s2_parse.tables import HEADER_WORDS, SIGNED, Row, Table, find_unit, is_value, without_unit
from app.pipeline.s4_extract.added_up import added_up
from app.pipeline.s4_extract.period_basis import BasisStatement, column_bases, header_period_end
from app.pipeline.s5_validate.normalise import (
    DATE_PATTERN,
    MONTH_PATTERN,
    NumberKind,
    Period,
    parse_date,
    parse_number,
    parse_period,
    unit_multiplier,
)

CODE_VERSION = "table_reader.10"
log = logging.getLogger(__name__)
ACTOR = "system:s4_extract"
_CATALOGUE = Path(__file__).resolve().parents[2] / "catalogue"
_BASE_UNIT = {"currency": "INR", "per_share": "INR_per_share"}
_SPACES = re.compile(r"\s+")


@dataclass(frozen=True)
class TableCandidate:
    field_name: str
    value: Decimal
    raw_text: str
    unit_as_printed: str | None
    base_unit: str
    period: Period
    basis: ReportingBasis
    page_index: int
    bbox: tuple[float, float, float, float] | None
    header_path: tuple[str, ...]           # row groups, row label, column header
    basis_source: str                      # header | document | header+document | title | table
    basis_pages: tuple[int, ...] = ()
    notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class ReadIssue:
    field_name: str
    page_index: int
    bbox: tuple[float, float, float, float] | None
    raw_text: str | None
    reason: str


Units = dict[tuple[date, str], dict[str, int]]            # (period end, a printed figure) -> {unit: page index}


@dataclass
class ReadResult:
    candidates: list[TableCandidate] = field(default_factory=list)
    issues: list[ReadIssue] = field(default_factory=list)
    units: Units = field(default_factory=dict)

    def extend(self, other: "ReadResult") -> None:
        self.candidates += other.candidates
        self.issues += other.issues


# --- row labels ---------------------------------------------------------------------------------------------
def normalise_label(label: str) -> str:
    """Lower case, no leading dash, single spaces, none around a slash: "Profit / (Loss) for the period / year"
    reads as "profit/(loss) for the period/year"."""
    text = _SPACES.sub(" ", label.lstrip("-–— ").strip().lower())
    return re.sub(r"\s*/\s*", "/", text)


_NUMBERING = re.compile(r"^\d{1,2}(?:\.\d{1,2})+\s+(?=[a-z])"
                        r"|^(?:\(?(?:[ivxlc]{1,6}|[a-z]|\d{1,2}(?:\.\d{1,2})*)\s*[.)]+\s*)+(?:[ivx]{1,5}\s+(?=[a-z]))?"
                        r"|^\d{1,2}\s+(?=[a-z])")                  # "2.1 Liabilities", "XIV.", "(a)", "I. I Revenue ..."
_LETTERED = re.compile(r"^(?:[A-Z]|[IVX]{2,5})\s+(?=[A-Z][A-Za-z]{2,})")        # "C Profit Before Tax", "IX Other income"
# "Current Assets (a) Inventories"; "and small enterprises (b) total outstanding dues of creditors other than ..."
_ITEM_START = re.compile(r"(?<=[\s:])(?=\(?(?:(?:[ivx]{1,5}|[a-z]|\d{1,2})[.)]\s*(?:[A-Z][a-z]|total outstanding dues)"
                         r"|[A-Z]\)\s*total outstanding dues))")
_GROUP_LEAD = re.compile(r"^(?:(?:(?:non\s?-?\s?)?current|financial)\s+assets\s+)+(?=trade receivable|inventor|cash and)")
_FORMULA_TAIL = re.compile(r"(?:\s+\(?(?:[a-z]|[ivx]{1,5})\)?)?\s*=\s*[ivxlca-h\d\s+()–-]+$"
                           r"|\s[-–—]\s*\(?[a-z]\)?$")                  # "(a) = i+ii+iii", "c=(a+b)", "Total Equity – D"
_CANONICAL = [(re.compile(pattern), to) for pattern, to in (
    (r"\*[\s*]*adjusted for (?:the )?effects? of .*$", " "),           # the footnote, run into the line (Indiqube)
    (r"[*#^†‡~]+", " "),
    (r"^di(?=(?:profit|share)\b)", ""),                               # an ornament read as letters (Travel Food)
    (r"\bdecease\b", "decrease"),
    (r"\bact[iv]{1,3}t[ie]{1,4}s\b", "activities"),                       # "OPERATING ACTIVITES" (Indo Farm)
    (r"\boustanding\b", "outstanding"),
    (r"\bother then\b", "other than"),
    (r"^(revenue|income)s?\s*:\s*(?=\1)", ""),                           # a heading run into its first line (Gopal)
    (r"\(including (?:bank )?(?:balance )?(?:bank )?overdrafts?\)", " "),
    (r"\b(?:three|six|nine|twelve|\d{1,2})[\s-]*months?(?: periods?)?(?: ended)?\s*/\s*(?:financial )?(?:period|year)\b", "year"),
    (r"\)(?=[a-z])", ") "),                                           # "Profit/(Loss)for the year"
    (r"&", " and "),
    (r"\(\s*(?:see|refer)\s+(?:to\s+)?notes?\b[^()]*(?:\([a-z\d]{1,3}\)[^()]*)*\)", " "),      # "(see Note (c) below)"
    (r"(?<=\S)\s+(?:(?:material|significant|summary(?: of)?)\s+)*accounting polic.*$", ""),     # the line below the last one
    (r"\btotal\s*[-–:]\s*(?=[a-z])", "total "),                          # "Total - non-current liabilities"
    (r"\bre\s?-\s?(?=stated\b)", "re"),                                # "Re-stated Profit" (Bharti Hexacom)
    (r"/\s*\(\s*(increase|decrease)(?=\s+in\b)", r"/(\1)"),             # a bracket never closed (Vraj)
    (r"\s\d{1,2}\s?\([a-z]\)\s+to\s+\d{1,2}\s?\([a-z]\)$", ""),         # "Total Expenses 4(a) to 4(g)" (Karbonsteel)
    (r"\b(?:restated|the)\b", " "),
    (r"\(?\bloss(?:es)?\)?\s*/\s*\(?(profit|earnings?|gain|income)s?\b\)?", r"\1"),
    (r"\b(profit|earnings?|gain|income)s?\s*/?\s*\(\s*loss(?:es)?\s*\)", r"\1"),
    (r"\b(profit|earnings?|gain|income)s?\s*/\s*loss(?:es)?\b", r"\1"),
    (r"\bearning\b|(?:\bloss(?:es)?|\(\s*loss(?:es)?\s*\))(?= per (?:equity |ordinary )?share\b)", "earnings"),
    (r"\bper\s+(?:equity\s+|ordinary\s+)?(?:and\s+preference\s+)?shares?\b", "per share"),
    (r"\b(?:financial\s+|fiscal\s+)?(?:period|year)\s*/\s*(?:financial\s+|fiscal\s+)?(?:period|year)\b", "year"),
    (r"\bperiod\b|\b(?:financial|fiscal)\s+year\b", "year"),
    (r"\bincome[\s-]*tax(?:es)?\b|\btax(?:es|ation)\b", "tax"),
    (r"\btax expenses\b", "tax expense"),
    (r"^(profit before tax(?: \([^()]*\))?) tax expense$", r"\1"),      # the heading of the next lines, run into it
    (r"\bcash\s*/\s*cash equivalent", "cash and cash equivalent"),
    (r"^(total expenses?) profit .*$", r"\1"),                         # the next line's label, run into it (NTPC Green)
    (r"\bcontinued operation", "continuing operation"),
    (r"\bsub[\s-]*total \((equity|(?:non-)?current liabilities|(?:non-)?current assets)\)", r"total \1"),
    (r"\bnon\s*[-–]?\s*current\b", "non-current"),
    (r"\bnon\s*[-–]?\s*controlling\b", "non-controlling"),
    (r"\bcash[\s-]?((?:in|out)?flow)s?\b", r"cash \1"),               # "Net cashflows generated from"
    (r"\b(income|revenue|profit)s\b", r"\1"),
    (r"\bothers than\b", "other than"),
    (r"\b(long|short)[\s-]+term\b", r"\1-term"),
    (r"\b(flow|cost|equivalent)s\b", r"\1"),
    (r"\bequities\b", "equity"),
)]
_CURRENCY_TAIL = re.compile(r"[\s,–-]*(?:\bin\s+)?(?:₹|`|\brs\b\.?|\binr\b|\brupees?\b)$")
# what a bracket after a label may not say: it would be another line
_OTHER_LINE = re.compile(r"\b(?:before|pre(?!-?\s?tax)|excluding|excl|attributable|discontinu\w+|non-?\s?controlling|share of"
                         r"|owners|pro\s?-?forma|opening|average|operational|gross)\b")
_LOSS = re.compile(r"^(?:net )?loss(?:es)? (?=(?:before|after|for|from|attributable)\b)")   # "Loss before tax": the same line
_LEAD = re.compile(r"^(?:(?:add|less|adj(?:ustments?)?|and|or)\b[\s.:/()–-]*)+(?:for\s+)?")      # "Add / (Less): Share of ..."


@lru_cache(maxsize=20000)
def canonical_label(label: str) -> str:
    """The label without what issuers vary: numbering, "restated", "/(loss)", "period / year", plurals."""
    text = normalise_label(_LETTERED.sub("", _ITEM_START.split(label)[-1].strip()))
    for pattern, to in _CANONICAL:
        text = pattern.sub(to, text)
    text = _LOSS.sub("profit ", _NUMBERING.sub("", _SPACES.sub(" ", text).strip(" -–—:;,.")))
    return _GROUP_LEAD.sub("", _FORMULA_TAIL.sub("", text)).strip(" -–—:;,.")


_MATURITIES_HERE = re.compile(r"\binclud\w+ (?:current maturit|[\w ,]{0,30}\bcurrent maturit)"
                              r"|^current maturit\w+ of (?:non-current|long[- ]term)\b")
CURRENT_BORROWINGS = "financial.current_borrowings"
_LOSS_IS_POSITIVE = re.compile(r"\bloss(?:es)?\s*/\s*\(\s*(?:profit|earnings?|gain|income)")       # "Loss/(profit)"


def says_loss(label: str) -> bool:
    """Whether a label names only a loss ("Restated loss before tax"): a figure below it printed without brackets may
    be a loss too, so its direction is not known."""
    text = _NUMBERING.sub("", _SPACES.sub(" ", re.sub(r"\b(?:restated|the)\b", " ", normalise_label(label))).strip())
    return bool(re.match(r"(?:(?:basic|diluted|and|/|net)\s*)*loss(?:es)?\b", text)) and not re.search(
        r"^[^()]*\b(?:profit|income|earnings?|gain)", text)


@lru_cache(maxsize=20000)
def split_label(text: str) -> tuple[str, str]:
    """(the label, what follows it): trailing brackets, formulas, note numbers and a currency word are not part of
    the label. "total equity and liabilities (a)+(b)" gives ("total equity and liabilities", "(a)+(b)")."""
    end = len(text)
    while True:
        head = _CURRENCY_TAIL.sub("", text[:end].rstrip(" +-–=:;,./0123456789"))
        if not head.endswith((")", "]")):
            break
        depth, at = 0, None
        for i in range(len(head) - 1, -1, -1):
            depth += (head[i] in ")]") - (head[i] in "([")
            if depth == 0:
                at = i
                break
        if not at:
            break                                          # not balanced, or nothing but a bracket
        end = at
    opened = [i for i, ch in enumerate(head) if ch in "([" and i and not re.search(r"[)\]]", head[i:])]
    if opened:
        head = head[:opened[0]].rstrip()                   # a bracket cut off before it closes
    return (head, text[len(head):].strip()) if head else (text, "")


@dataclass(frozen=True)
class RowLabels:
    labels: dict[str, list[str]]                       # field -> canonical printed labels
    statement_of: dict[str, tuple[str, ...]]           # field -> the statements that print it
    titles: dict[str, list[str]]                       # statement -> title phrases
    markers: dict[str, list[str | tuple[str, ...]]]    # statement -> marker row labels, or labels that only mark it together
    suffixes: tuple[str, ...] = ()                     # words that may follow a label ("of face value ...")
    stocks: frozenset[str] = frozenset()               # fields read as at a date: balance sheet or marked stock
    patterns: dict[str, re.Pattern] = field(default_factory=dict)       # field -> wording that varies in order
    under: dict[str, tuple[str, list[str]]] = field(default_factory=dict)  # field -> (heading words, labels below it)
    prose: frozenset[str] = frozenset()                # statements named in a sentence above the table, not a title
    dated_markers: dict[str, list[str]] = field(default_factory=dict)   # statement -> rows that mark it only in a table
    #                                                    whose every column names a period end
    sections: dict[str, dict[str, re.Pattern]] = field(default_factory=dict)   # statement -> its headings, by name
    subsections: dict[str, dict[str, re.Pattern]] = field(default_factory=dict)  # headings inside a section, by name
    in_section: dict[str, tuple[str, list[str]]] = field(default_factory=dict)  # field -> (heading's name, labels below it)
    above: dict[str, str] = field(default_factory=dict)  # field -> the field whose row ends its reach in one table
    fallback: dict[str, tuple[tuple[str, ...], ...]] = field(default_factory=dict)  # field -> wordings read only where
    #                                                    the table prints none of those before them ("~": a pattern)
    not_in: dict[str, frozenset[str]] = field(default_factory=dict)    # field -> headings it is never read below
    unless: dict[str, re.Pattern] = field(default_factory=dict)        # field -> words that make it another line
    lead: frozenset[str] = frozenset()                                 # fields that may open with "Add:", "Less:"
    between: dict[str, tuple[re.Pattern, str, re.Pattern]] = field(default_factory=dict)
    #                                                    field -> (row above, field of the row below, wording between)
    right_below: dict[str, tuple[re.Pattern, list[str]]] = field(default_factory=dict)  # field -> (row above, labels)
    headed_total: frozenset[str] = frozenset()                         # fields printed as a heading over their parts
    one_part: dict[str, str] = field(default_factory=dict)             # field -> the field whose row ends its parts
    sum_of: dict[str, str] = field(default_factory=dict)               # field -> the section whose lines it adds up
    sum_above: dict[str, tuple[re.Pattern, re.Pattern]] = field(default_factory=dict)
    #                                                    field -> (its first part's line, the heading right below it)
    # -> (heading, fields among its parts)
    sum_below: dict[str, tuple[re.Pattern, frozenset[str]]] = field(default_factory=dict)
    sum_after: dict[str, tuple[str, re.Pattern]] = field(default_factory=dict)
    #                                                    field -> (the field its parts stand right below, their wording)
    below: dict[str, re.Pattern] = field(default_factory=dict)         # field -> a row that must stand above it
    deducted: frozenset[str] = frozenset()                             # fields a reconciliation prints in brackets
    another_name: dict[str, re.Pattern] = field(default_factory=dict)  # field -> wording that is not its own name


def _statements(f: dict) -> tuple[str, ...]:
    """A field's `statement`: one name, or a list when issuers print the line in more than one place."""
    s = f["statement"]
    return tuple(s) if isinstance(s, list) else (s,)


def load_row_labels(path: Path | None = None) -> RowLabels:
    data = yaml.safe_load((path or _CATALOGUE / "row_labels.yaml").read_text(encoding="utf-8"))
    fields, statements = data["fields"], data["statements"]
    fallback = {k: tuple(tuple(x if x.startswith("~") else canonical_label(x) for x in tier) for tier in f["fallback"])
                for k, f in fields.items() if "fallback" in f}
    return RowLabels(
        labels={k: [canonical_label(x) for x in f["labels"]] for k, f in fields.items()},
        statement_of={k: _statements(f) for k, f in fields.items()},
        titles={k: [x.lower() for x in s["titles"]] for k, s in statements.items()},
        markers={k: [canonical_label(x) if isinstance(x, str) else tuple(canonical_label(y) for y in x) for x in s["markers"]]
                 for k, s in statements.items()},
        suffixes=tuple(canonical_label(x) for x in data.get("suffixes", [])),
        stocks=frozenset(k for k, f in fields.items() if "balance_sheet" in _statements(f) or f.get("stock")),
        patterns={k: re.compile(f["pattern"]) for k, f in fields.items() if "pattern" in f},
        under={k: (f["under"]["heading"], [canonical_label(x) for x in f["under"]["labels"]])
               for k, f in fields.items() if "under" in f},
        prose=frozenset(k for k, s in statements.items() if s.get("prose")),
        dated_markers={k: [canonical_label(x) for x in s["dated_markers"]] for k, s in statements.items()
                       if "dated_markers" in s},
        sections={k: {name: re.compile(p) for name, p in s["sections"].items()}
                  for k, s in statements.items() if "sections" in s},
        subsections={k: {name: re.compile(p) for name, p in s["subsections"].items()}
                     for k, s in statements.items() if "subsections" in s},
        in_section={k: (f["in_section"]["section"], [canonical_label(x) for x in f["in_section"]["labels"]])
                    for k, f in fields.items() if "in_section" in f},
        above={k: f["above"] for k, f in fields.items() if "above" in f},
        fallback=fallback,
        not_in={k: frozenset(f["not_in"]) for k, f in fields.items() if "not_in" in f},
        unless={k: re.compile(f["unless"]) for k, f in fields.items() if "unless" in f},
        lead=frozenset(k for k, f in fields.items() if f.get("lead")),
        between={k: (re.compile(f["between"]["from"]), f["between"]["to"], re.compile(f["between"]["wording"]))
                 for k, f in fields.items() if "between" in f},
        right_below={k: (re.compile(f["right_below"]["row"]), [canonical_label(x) for x in f["right_below"]["labels"]])
                     for k, f in fields.items() if "right_below" in f},
        headed_total=frozenset(k for k, f in fields.items() if f.get("headed_total")),
        one_part={k: f["one_part"] for k, f in fields.items() if "one_part" in f},
        sum_of={k: f["sum_of"] for k, f in fields.items() if "sum_of" in f},
        sum_above={k: (re.compile(f["sum_above"]["since"]), re.compile(f["sum_above"]["heading"]))
                   for k, f in fields.items() if "sum_above" in f},
        sum_below={k: (re.compile(f["sum_below"]["heading"]), frozenset(f["sum_below"].get("over", ())))
                   for k, f in fields.items() if "sum_below" in f},
        sum_after={k: (f["sum_below"]["after"], re.compile(f["sum_below"]["lines"]))
                   for k, f in fields.items() if "after" in f.get("sum_below", {})},
        below={k: re.compile(f["below"]) for k, f in fields.items() if "below" in f},
        deducted=frozenset(k for k, f in fields.items() if f.get("deducted")),
        another_name={k: re.compile(f["another_name"]) for k, f in fields.items() if "another_name" in f})


def _without_suffix(head: str, suffixes: Iterable[str]) -> str:
    for s in suffixes:
        head = head.split(f" {s}")[0]
    return head.rstrip(" ,:;-–")


def _is(label: str, options: Iterable[str], suffixes: Iterable[str]) -> bool:
    """Whether a printed label is one of the options, alone or followed only by brackets or a listed suffix."""
    text, options = canonical_label(label), list(options)
    if text in options:
        return True                                        # "Cash and cash equivalents (Opening)" is listed as such
    head, tail = split_label(text)
    return not _OTHER_LINE.search(tail) and _without_suffix(head, suffixes) in options


def match_fields(label: str, labels: dict[str, list[str]], suffixes: Iterable[str] = (),
                 patterns: dict[str, re.Pattern] | None = None) -> tuple[str, ...]:
    """The fields a printed row label carries: none, one, or two for "Basic and diluted earnings per share"."""
    hits = {key for key, options in labels.items() if _is(label, options, suffixes)}
    if patterns:
        head, tail = split_label(canonical_label(label))
        flat = _flat(head)
        if not _OTHER_LINE.search(tail):
            hits |= {key for key, p in patterns.items() if key in labels and p.fullmatch(flat)}
    return tuple(sorted(hits))


def _flat(text: str) -> str:
    return _SPACES.sub(" ", re.sub(r"[()\[\]/,–-]", " ", text)).strip()


_CASH_BALANCES = {"financial.cash_opening", "financial.cash_closing"}      # "Cash and Cash Equivalents (beginning of year)"


def _tier(label: str, key: str, row_labels: RowLabels) -> int | None:
    """The place of a label among a field's fallback wordings (1, 2, ...), or None."""
    text = canonical_label(label)
    head, tail = split_label(text)
    for n, options in enumerate(row_labels.fallback.get(key, ()), start=1):
        if _is(label, [o for o in options if not o.startswith("~")], row_labels.suffixes):
            return n
        words = _flat(text) if key in _CASH_BALANCES else "" if _OTHER_LINE.search(tail) else _flat(head)
        if any(re.fullmatch(o[1:], words) for o in options if o.startswith("~")):
            return n
    return None


def ranked_fields(label: str, row_labels: RowLabels, statement: str | None = None) -> dict[str, int]:
    """The fields a label carries on its own, with the place of its wording: 0 for a field's usual labels, 1 and up
    for its fallbacks."""
    labels = {k: v for k, v in row_labels.labels.items() if statement is None or statement in row_labels.statement_of[k]}
    out = dict.fromkeys(match_fields(label, labels, row_labels.suffixes, row_labels.patterns), 0)
    text = canonical_label(label)
    if (led := _LEAD.sub("", text)) != text:
        out.update(dict.fromkeys(match_fields(led, {k: v for k, v in labels.items() if k in row_labels.lead},
                                              row_labels.suffixes, row_labels.patterns), 0))
    for key in row_labels.fallback.keys() & labels.keys() - out.keys():
        if tier := _tier(label, key, row_labels):
            out[key] = tier
    return {k: n for k, n in out.items() if not (k in row_labels.unless and row_labels.unless[k].search(text))}


def match_field(label: str, labels: dict[str, list[str]], suffixes: Iterable[str] = ()) -> str | None:
    """The one field a printed row label carries, or None. Two fields matching is a catalogue error."""
    hits = match_fields(label, labels, suffixes)
    if len(hits) > 1:
        raise ValueError(f"row label {label!r} matches several fields: {sorted(hits)}")
    return hits[0] if hits else None


_HEADING_REACH = 8                                      # rows a heading may stand above the line it heads
# the two headings of an earnings per share note: "before giving effect of the bonus issue", "after ..."
UNADJUSTED = re.compile(r"\b(?:without|before|prior to)\b(?: \w+){0,3} (?:adjust\w*|bonus|split|sub-?division)")
ADJUSTED = re.compile(r"\b(?:adjusted|after|post)\b(?: \w+){0,4} (?:bonus|split|sub-?division)")


def _under_heading(rows: list[Row], i: int, row_labels: RowLabels, statement: str) -> dict[str, int]:
    """Fields whose own label says little ("Basic", "Diluted (in ₹)"): read by the nearest heading above that speaks
    of shares, which must be the listed one ("Earnings per equity share"), not "Weighted average number of shares".
    A heading for continuing operations is a fallback, and so is one "without adjusting for bonus shares" (Behari Lal
    prints both); one for discontinued operations alone gives nothing."""
    head = _without_suffix(split_label(canonical_label(rows[i].label))[0], row_labels.suffixes)
    wanted = {k: h for k, (h, options) in row_labels.under.items()
              if statement in row_labels.statement_of[k] and head in options}
    if not wanted:
        return {}
    beside = {x for _, options in row_labels.under.values() for x in options}     # "Basic (in ₹ per share)" heads nothing
    for row in reversed(rows[max(0, i - _HEADING_REACH):i]):
        text = canonical_label(row.label)
        if any(row.cells) and _without_suffix(split_label(text)[0], row_labels.suffixes) in beside:
            continue
        if re.search(r"\bnumber of\b|\bno\. of\b|\bweighted\b", text):
            return {}
        found = [k for k, h in wanted.items() if h in text
                 or h == "per share" and not any(row.cells) and re.search(r"\beps\b", text)]
        if found:
            only, stopped = re.search(r"\bcontinuing\b", text), re.search(r"\bdiscontinu", text)
            tier = 2 if UNADJUSTED.search(text) else 1 if only and not stopped else 0
            return {} if stopped and not only else dict.fromkeys(found, tier)
    return {}


EPS_FIELDS = {"basic": "financial.basic_eps", "diluted": "financial.diluted_eps"}
_EPS_LINE = re.compile(r"\b(?:earnings|profit)\b.*\bper share\b|\beps\b")
_EPS_WHICH = re.compile(r"\bbasic (?:and |or )?diluted\b|\bbasic\b|\bdiluted\b")
_EPS_OTHER = re.compile(
    r"\b(?:weighted|number of|average|asset value|book value|dividend|cash (?:eps|earnings)|pro ?forma|excluding"
    r"|exceptional|annuali[sz]ed|dilutive|preference)\b"
)
_NOT_ANNUALISED = re.compile(r"\bnot annuali[sz]ed\b(?: for (?:the )?(?:year|months?)s?(?: ended)?(?: \d{1,2}(?:st|nd|rd|th)?)?"
                             r"(?: [a-z]{3,9})?(?: \d{1,2})?(?: \d{4})?)?")
_EPS_WORDS = re.compile(
    r"(?:(?:continuing|discontinued?|operations?|total|and|basic|diluted|earnings|eps|per|share|for|from|of|in|on"
    r"|rs|inr|₹|rupees|year|profit|limited|ltd|not annualised)\b[\s.:]*|[₹\d.:\s])+"
)


def _eps_lines(rows: list[Row], found: list[dict[str, int]], row_labels: RowLabels) -> None:
    """Earnings per share by the parts of the label, whatever their order: basic, diluted or both; of all operations,
    of continuing ones only (a fallback) or of discontinued ones (never read). A line that names no operations takes
    them from the line above it: LG prints "... from discontinued operations ... Basic", then "Diluted earnings per
    share". "(Basic and Diluted)" may be printed on a line of its own below the figures (Aequs)."""
    scope, block, both = None, False, []
    for i, row in enumerate(rows):
        text = _NOT_ANNUALISED.sub(" ", _flat(canonical_label(row.label))).strip()
        own = bool(_EPS_LINE.search(text))
        if not own and not (block and _EPS_WORDS.fullmatch(text)):
            if any(row.cells) or _EPS_OTHER.search(text):  # "Weighted average number of equity shares": Basic, Diluted
                scope, block = None, False
            continue
        if _EPS_OTHER.search(text):
            scope, block = None, False
            continue
        which = _EPS_WHICH.findall(text)
        if own and not which and any(row.cells) and i + 1 < len(rows) and rows[i + 1].label_only:
            which = re.findall(r"\(\s*(basic and diluted)\b", canonical_label(rows[i + 1].label))
        if own and not which and any(row.cells) and block:
            which = both                                   # "(Basic and Diluted)" is printed below the first line only
        both = which if len(which) == 1 and which[0] not in EPS_FIELDS else both if block else []
        on, off = "continuing" in re.sub(r"discontinu\w*", "", text), "discontinu" in text
        if on or off:
            scope = "total" if on and off else "continuing" if on else "discontinued"
        elif own and row.label_only:
            scope = None
        block = True
        if not any(row.cells):
            continue
        if scope == "discontinued":
            for k in EPS_FIELDS.values():
                found[i].pop(k, None)
            continue
        kinds = {"basic", "diluted"} if len(which) == 1 and which[0] not in EPS_FIELDS else set(which)
        if len(which) != 1 or not set(found[i]) <= set(EPS_FIELDS.values()):
            continue
        for k in (EPS_FIELDS[w] for w in kinds):
            if k in row_labels.labels:
                found[i][k] = max(found[i].get(k, 0), 1 if scope == "continuing" else 0)


def _adjusted_first(rows: list[Row], found: list[dict[str, int]], row_labels: RowLabels) -> None:
    """Earnings per share printed twice, "Basic" and "Basic (Adjusted with Bonus Share)" (Advit Jewels): the adjusted
    figure is the one on today's number of shares, so it is preferred and the other kept only where it stands alone."""
    for i, keys in enumerate(found):
        for k in keys.keys() & row_labels.under.keys():
            text = _flat(canonical_label(rows[i].label))
            if UNADJUSTED.search(text):
                keys[k] = max(keys[k], 2)
            elif ADJUSTED.search(text) and keys[k] == 0:
                keys[k] = -1


_OPENING_TOTAL = re.compile(r"^opening (?:capital employed|net worth|shareholders|total equity|equity|balance)")


def _opening_lines(rows: list[Row]) -> int:
    """How many of a ratio's first rows make up last year's closing figures: "Opening Capital Employed (B)" adds up the
    lines above it, under this year's heading (Alpine Texworld). 0 where nothing is averaged."""
    return next((i + 1 for i, row in enumerate(rows) if any(row.cells) and _OPENING_TOTAL.match(canonical_label(row.label))), 0)


def _is_heading(row: Row, text: str) -> bool:
    """A heading prints no amounts (a note number at most, or a dash in every column where its whole section is nil,
    Saraswati); a total closes what stands above it. A line that ends in
    "attributable to:" heads those who share in it whatever stands beside it (iValue sets the total there)."""
    return text.startswith("total") or sum(is_value(t) and any(ch.isdigit() for ch in t) for t in row.cells) < 2 \
        or bool(_ATTRIBUTED.search(text))


_ATTRIBUTED = re.compile(r"\battribut(?:able|ed|e)(?: to)?$")


def _heading_text(rows: list[Row], k: int, sharers: set[str]) -> str:
    """A row's words as a heading. "Attributable to:" on a line of its own goes on from the label above it, and a label
    without figures right above one of those who share in it ("Profit for the year", then "(a) Owners of the parent")
    says what is attributable to them."""
    text = split_label(canonical_label(rows[k].label))[0]
    if _ATTRIBUTED.fullmatch(text) and k and not any(rows[k - 1].cells):
        return f"{split_label(canonical_label(rows[k - 1].label))[0]} {text}"
    if text and "attribut" not in text and k + 1 < len(rows) and not any(rows[k].cells) \
            and split_label(canonical_label(rows[k + 1].label))[0] in sharers:
        return f"{text} attributable to"
    return text


# a total whose figures stand elsewhere, and the next heading: "Total non-current liabilities Current liabilities" (Highway)
_RUN_TOGETHER = re.compile(r"^total (?:non-current|current) (?:liabilities|assets) (?=(?:non-)?current (?:liabilities|assets)$)")


def _section_above(rows: list[Row], i: int, row_labels: RowLabels, statement: str, *, within: bool = False) -> str | None:
    """The nearest of the statement's own headings above a row, by name; `within`: the nearest heading inside it
    ("Trade payables" below "Current liabilities"), if one stands between them. "Attributable to" of anything else than
    the headings listed ends the search."""
    inner = row_labels.subsections.get(statement, {})
    sharers = {x for name, options in row_labels.in_section.values() if name == "profit_to" for x in options}
    for k in range(i, -1, -1):
        text = _heading_text(rows, k, sharers)
        lead = _ITEM_START.split(rows[k].label)[0]         # "Profit for the year attributable to (1) Owners"
        texts = [text] if k < i and _is_heading(rows[k], text) else []
        if texts and not any(rows[k].cells) and (own := _RUN_TOGETHER.sub("", text)) != text:
            texts = [own]
        if lead != rows[k].label and lead.strip():
            texts.append(split_label(canonical_label(lead))[0])
        for text in texts:
            for name, pattern in row_labels.sections.get(statement, {}).items():
                if pattern.fullmatch(text):
                    return None if within else name
            if within and (name := next((n for n, p in inner.items() if p.fullmatch(text)), None)):
                return name
            if _ATTRIBUTED.search(text):
                return None
    return None


_BY_NAME = re.compile(r"(?<=\bof )\S.*? (?:limited|ltd)$")      # "Owners of ESDS Software Solution Limited"


def _in_section(rows: list[Row], i: int, row_labels: RowLabels, statement: str) -> tuple[str, ...]:
    """Fields printed under the same words in two places ("Borrowings", "Owners of the Company"): the nearest of the
    statement's own headings above ("Non-current liabilities", "Current liabilities") says which one this is. A row
    below no such heading, or below the total that closes one, is not read."""
    head, tail = split_label(canonical_label(rows[i].label))
    head = _BY_NAME.sub("company", head)
    wanted = {k: name for k, (name, options) in row_labels.in_section.items()
              if statement in row_labels.statement_of[k] and head in options}
    if not wanted or _OTHER_LINE.search(tail):
        return ()
    name = _section_above(rows, i, row_labels, statement)
    return tuple(sorted(k for k, s in wanted.items() if s == name))


_ACTIVITY_TOTAL = re.compile(r"\bnet cash\b.*\b(?:operating|investing|financing) activit")


def _printed(key: str, held: list[bool], found: list[dict[str, int]]) -> bool:
    """Whether a row already read as the field has figures; "Tax expense:" alone over its parts has none, nor has one
    with nothing but the number of its note beside it (Fujiyama)."""
    return any(key in keys and has for has, keys in zip(held, found, strict=True))


def _placed_lines(rows: list[Row], found: list[dict[str, int]], row_labels: RowLabels, statement: str,
                  held: list[bool]) -> None:
    """Lines issuers word freely, known by where they stand: an exchange difference on cash is any line that speaks of
    exchange between the financing total and the closing cash, and never one above an activity's total ("Effect of
    exchange rate change" among the operating adjustments); the "Total" right below the deferred tax is the tax."""
    texts = [canonical_label(row.label) for row in rows]
    for key, (above, below, wording) in row_labels.between.items():
        here = statement in row_labels.statement_of[key]
        total = max((i for i, t in enumerate(texts) if here and _ACTIVITY_TOTAL.search(t)), default=0)
        for keys in found[:total]:
            keys.pop(key, None)
        starts = [i for i, t in enumerate(texts)
                  if above.search(t) and (any(rows[i].cells) or t.startswith("net "))] if here else []
        if not starts:
            continue
        end = next((i for i in range(starts[-1] + 1, len(rows)) if below in found[i]), 0)
        inside = [i for i in range(starts[-1] + 1, end)
                  if key in found[i] or (not found[i] and any(rows[i].cells) and wording.search(texts[i]))]
        if inside:
            for i, keys in enumerate(found):
                keys.pop(key, None)
                if i in inside:
                    keys[key] = 0
    for key, (above, labels) in row_labels.right_below.items():
        if statement in row_labels.statement_of[key] and not _printed(key, held, found):
            for i in range(1, len(rows)):
                if split_label(texts[i])[0] in labels and above.search(texts[i - 1]) and any(rows[i - 1].cells):
                    found[i][key] = 0


def adds_up(parts: list[Row], total: Row) -> bool:
    """Whether every figure of the total is the sum of the figures above it, to their rounding."""
    seen, unread = 0, 0
    for c, printed in enumerate(total.cells):
        if not printed:
            continue
        try:
            whole = parse_number(printed).value
        except NormalisationError:
            unread += 1                                    # "2.310.88": the other columns say what the line is (RBZ)
            continue
        try:
            lines = [parse_number(p.cells[c]).value or Decimal(0) for p in parts if c < len(p.cells) and p.cells[c]]
        except NormalisationError:
            return False
        if whole is None or not lines or abs(sum(lines) - whole) > (len(lines) + 1) * Decimal(1).scaleb(
                whole.as_tuple().exponent):
            return False
        seen += bool(whole)
    return seen > (1 if unread else 0) and unread < 2


def _headed_totals(rows: list[Row], found: list[dict[str, int]], row_labels: RowLabels) -> None:
    """"Cash and cash equivalents at the end of the year" printed as a heading over its parts (cash on hand, balances
    with banks): the line below that adds them up, and names nothing else, carries the figure."""
    for i, keys in enumerate(found):
        wanted = [k for k in keys if k in row_labels.headed_total]
        if not wanted or any(rows[i].cells):
            continue
        parts: list[Row] = []
        for j in range(i + 1, len(rows)):
            if found[j]:
                break
            if not any(rows[j].cells):
                continue
            text = split_label(canonical_label(rows[j].label))[0]
            if parts and re.fullmatch(r"(?:total)?(?: ?cash and cash equivalent)?", text) and adds_up(parts, rows[j]):
                found[j].update(dict.fromkeys(wanted, 1))
                break
            parts.append(rows[j])


def _only_parts(rows: list[Row], fields: dict[int, tuple[str, ...]], row_labels: RowLabels) -> dict[int, tuple[str, set[int]]]:
    """"Exceptional items" printed as a heading with no figures over what they are ("Gain on sale of associate",
    "Statutory impact of new Labour Code", Sunshine): {row: (field, the columns where it is the only one of these
    lines with a figure)}. Where none has one, the first dash says nil."""
    out: dict[int, tuple[str, set[int]]] = {}
    for i, key in [(i, k) for i, keys in fields.items() for k in keys if k in row_labels.one_part and not any(rows[i].cells)]:
        profit = {j for j in range(i + 1, len(rows)) if canonical_label(rows[j].label).startswith("profit before ")}
        above = {k for j in range(i) if any(rows[j].cells) for k in fields.get(j, ())}
        inner = [j for j in range(i + 1, len(rows)) if j in fields and above.issuperset(fields[j])]
        end = next((j for j in range(i + 1, len(rows)) if j in fields and j not in inner or j in profit), i)
        ends = end in profit or row_labels.one_part[key] in fields.get(end, ())
        parts = [j for j in range(i + 1, end) if any(rows[j].cells)] if ends else []
        for j in inner:
            if (ends or key in fields.get(end, ())) and j < end:
                del fields[j]                              # "Share of loss in joint venture" again, as one of them (Aditya)
        for c in range(max((len(rows[j].cells) for j in parts), default=0)):
            printed = [j for j in parts if c < len(rows[j].cells) and is_value(rows[j].cells[c])]
            held = [j for j in printed if re.search(r"[1-9]", rows[j].cells[c])]
            if len(held) == 1 or printed and not held:
                out.setdefault((held or printed)[0], (key, set()))[1].add(c + 1)
    return out


_ATTRIBUTABLE = re.compile(r"\battributable to\b")
_MINORITY_LINE = re.compile(r"\bnon-controlling\b|\bminority\b")
_PLAIN_TOTAL = re.compile(r"(?:sub[\s-]?)?total(?: \(?[a-e]\)?)?")     # "Total A" (Indo Farm)


def _closes_section(rows: list[Row], i: int) -> bool:
    """Whether a row that says only "Sub total (D)", "Total" or "(B)" (Concord) ends its section: what follows is a
    heading, another total or nothing, never one more line of it."""
    if not _PLAIN_TOTAL.fullmatch(split_label(canonical_label(rows[i].label))[0]) \
            and not re.fullmatch(r"\([A-Z]\)", rows[i].label.strip()):
        return False
    after = next((row for row in rows[i + 1:] if row.label), None)
    return after is None or not any(after.cells) or bool(re.match(r"(?:sub[\s-]?)?total\b", canonical_label(after.label)))


def _before_unheaded(rows: list[Row], found: list[dict[str, int]], after: str, lines: re.Pattern) -> int | None:
    """The row above lines that no heading names: right below the field `after` every line up to one without any words
    is one of `lines` (Jyoti prints current and deferred tax under the profit before tax, then their sum)."""
    at = max((i for i, keys in enumerate(found) if after in keys and any(rows[i].cells)), default=None)
    if at is None:
        return None
    end = next((i for i in range(at + 1, len(rows)) if any(rows[i].cells) and not rows[i].label), at)
    between = rows[at + 1:end]
    return at if between and all(lines.search(canonical_label(r.label)) for r in between) else None


_OPERATING_TOTAL = re.compile(r"cash (?:(?:(?:in|out)?flow|generated|provided|used|from|in|by|and|or|to) )+"
                              r"operating activit(?:y|ies)")


def _wordless_totals(rows: list[Row], found: list[dict[str, int]], row_labels: RowLabels, statement: str,
                     held: list[bool]) -> None:
    """A subtotal printed without any words (Gujarat Victory, below the last line of "Current Liabilities"), or only as
    "Sub total (D)" (Juniper Green): the first such row, if every figure is the sum of the lines since the section's
    heading. So is the one right
    above the next part's heading (Hy-Tech, "Net Cash Generated from Operations", less the tax paid), if it is the sum
    of the lines since its first part; and so is one below the parts of a line that heads them ("Tax expense", Shree
    Ram), if it is their sum."""
    for key, name in row_labels.sum_of.items():
        if statement not in row_labels.statement_of[key] or any(key in keys for keys in found):
            continue
        heading = row_labels.sections[statement][name]
        top = next((i for i, row in enumerate(rows) if not any(row.cells)
                    and heading.fullmatch(split_label(canonical_label(row.label))[0])), None)
        i = next((i for i in range(top + 1, len(rows)) if any(rows[i].cells) and (not rows[i].label or _closes_section(rows, i))),
                 0) if top is not None else 0
        if i and _section_above(rows, i, row_labels, statement) == name and adds_up(rows[top + 1:i], rows[i]):
            found[i][key] = 0
    for key, (since, heading) in row_labels.sum_above.items():
        if statement not in row_labels.statement_of[key] or any(key in keys for keys in found):
            continue
        texts = [canonical_label(row.label) for row in rows]
        end = next((i for i, row in enumerate(rows) if (m := heading.search(texts[i])) and (
            not any(row.cells) or re.match(r"\w* (?!net\b)[a-z]{3}", texts[i][m.end():]))), 0)     # or its first line run into it
        start = max((i for i in range(end) if any(rows[i].cells) and since.search(texts[i])), default=end)
        if end - start > 2 and (not rows[end - 1].label or _OPERATING_TOTAL.fullmatch(split_label(texts[end - 1])[0])) \
                and any(rows[end - 1].cells) \
                and adds_up(rows[start:end - 1], rows[end - 1]):
            found[end - 1][key] = 0
    for key, (heading, over) in row_labels.sum_below.items():
        if statement not in row_labels.statement_of[key] or _printed(key, held, found):
            continue
        top = next((i for i, row in enumerate(rows) if heading.search(canonical_label(row.label))), None)
        if top is None and key in row_labels.sum_after:
            top = _before_unheaded(rows, found, *row_labels.sum_after[key])
        if top is None:
            continue
        i = next((i for i in range(top + 1, len(rows)) if any(rows[i].cells) and (
            not rows[i].label or _PLAIN_TOTAL.fullmatch(split_label(canonical_label(rows[i].label))[0]))), 0)
        first = top if held[top] and heading.search(canonical_label(rows[top].label)) else top + 1
        inner = next((k for k in range(first + 2, i) if not found[k] and any(rows[k].cells) and adds_up(rows[first:k], rows[k])
                      and _ATTRIBUTABLE.search(canonical_label(rows[k].label))), None)
        if inner:                                          # "Equity attributable to owners" before the minority's line (Rashi)
            if not any(keys.keys() & over for keys in found[i + 1:]) and adds_up(rows[inner:i], rows[i]) \
                    and all(_MINORITY_LINE.search(canonical_label(r.label)) for r in rows[inner + 1:i] if any(r.cells)):
                found[i][key] = 0
            continue
        if any(keys.keys() & over for keys in found[i + 1:]):
            continue                                       # one of its parts stands below it: a part of the whole only
        if i and all(keys.keys() <= over for keys in found[first + 1:i]) and adds_up(rows[first:i], rows[i]):
            found[i][key] = 0                              # first = top: "Tax expenses Current tax 444.10"


def _printed_blank(rows: list[Row], found: list[dict[str, int]], held: list[bool]) -> None:
    """One line printed twice under the same words, once with nothing but dashes ("Cash and cash equivalents at the
    beginning of the period", then "... of the year", Rays of Belief): the row of dashes says nothing."""
    figures = [any(is_value(t) and any(ch.isdigit() for ch in t) for t in row.cells) for row in rows]
    said = {(k, canonical_label(rows[i].label)) for i, keys in enumerate(found) if figures[i] for k in keys}
    for i, keys in enumerate(found):
        if held[i] and not figures[i]:
            for k in [k for k in keys if (k, canonical_label(rows[i].label)) in said]:
                del keys[k]


def _not_the_whole(rows: list[Row], found: list[dict[str, int]], held: list[bool]) -> None:
    """"TOTAL LIABILITIES" with the figures of the total assets is the total of equity and liabilities (Shanti Gold)."""
    def printed(key: str) -> list[list[str]]:
        return [[c.replace(",", "") for c in row.cells if any(ch.isdigit() for ch in c)]
                for row, keys, has in zip(rows, found, held, strict=True) if has and key in keys]

    whole = printed("financial.total_assets")
    if any(x in whole for x in printed("financial.total_liabilities")):
        for keys in found:
            keys.pop("financial.total_liabilities", None)


_TAX_PAID = re.compile(r"\btax(?:es)?\b.*\b(?:paid|refund\w*)\b|\b(?:paid|refund\w*)\b.*\btax(?:es)?\b")


def _before_tax_paid(rows: list[Row], found: list[dict[str, int]]) -> None:
    """Sai Life prints "Net cash generated from operating activities" twice, with the tax paid between: the first is the
    cash generated from operations, the second the statement's net cash flow."""
    lines = [i for i, keys in enumerate(found) if "financial.cfo" in keys and any(is_value(t) for t in rows[i].cells)]
    for a, b in zip(lines, lines[1:], strict=False):
        if b - a <= 4 and any(_TAX_PAID.search(canonical_label(r.label)) for r in rows[a + 1:b]):
            del found[a]["financial.cfo"]


def _before_associates(rows: list[Row], found: list[dict[str, int]]) -> None:
    """Krystal prints "Profit for the year" twice, with "Share of profit of joint venture" between: where the second is the
    first plus that share, the second is the year's profit."""
    lines = [i for i, keys in enumerate(found) if "financial.pat" in keys and any(rows[i].cells)]
    for a, b in zip(lines, lines[1:], strict=False):
        between = [i for i in range(a + 1, b) if any(rows[i].cells)]
        if between and all("financial.share_of_associates" in found[i] for i in between) and adds_up(rows[a:b], rows[b]):
            del found[a]["financial.pat"]


def _owners_take_all(rows: list[Row], found: list[dict[str, int]]) -> None:
    """Gopal prints one profit line only, "Profit after tax is attributable to owners of the company": where every figure
    is the profit before tax less the tax, nobody else has a share in it, and it is the year's profit too."""
    at = {k: [i for i, keys in enumerate(found) if k in keys and any(is_value(t) for t in rows[i].cells)]
          for k in ("financial.pbt", "financial.total_tax_expense", "financial.pat", "financial.pat_attributable_to_owners")}
    pbt, tax, pat, owners = at.values()
    if pat or not (len(pbt) == len(tax) == len(owners) == 1) or not pbt[0] < tax[0] < owners[0]:
        return
    if adds_up([rows[owners[0]], rows[tax[0]]], rows[pbt[0]]):
        found[owners[0]]["financial.pat"] = 0


_NET_OF_OVERDRAFT = re.compile(r"\bexclud\w+\b.{0,30}\bbank overdrafts?\b")


def row_fields(rows: list[Row], row_labels: RowLabels, statement: str, note_columns: Collection[int] = ()
               ) -> dict[int, tuple[str, ...]]:
    """The fields each row of a statement carries: by its label, by the heading above it or by its place. Where a
    table prints a field under several wordings, only the rows with the first of them are kept. Nothing below the
    signatures belongs to the statement."""
    end = next((i for i, row in enumerate(rows) if i and SIGNED.match(row.label)), len(rows))
    rows = rows[:end]
    found = [ranked_fields(row.label, row_labels, statement) or _under_heading(rows, i, row_labels, statement)
             or dict.fromkeys(_in_section(rows, i, row_labels, statement), 0) for i, row in enumerate(rows)]
    if statement == "profit_and_loss":
        _eps_lines(rows, found, row_labels)
        _before_associates(rows, found)
    if statement == "other_financial_information" and any(_NET_OF_OVERDRAFT.search(canonical_label(r.label)) for r in rows):
        for keys in found:                                 # its borrowings leave the overdraft out: its cash is net of it (Zinka)
            keys.pop("financial.cash_and_equivalents", None)
    if statement == "cash_flow":
        _before_tax_paid(rows, found)
    held = [any(is_value(t) for c, t in enumerate(row.cells, start=1) if c not in note_columns) for row in rows]
    _placed_lines(rows, found, row_labels, statement, held)
    _headed_totals(rows, found, row_labels)
    _wordless_totals(rows, found, row_labels, statement, held)
    if statement == "profit_and_loss":
        _owners_take_all(rows, found)
    _printed_blank(rows, found, held)
    _adjusted_first(rows, found, row_labels)
    if statement == "other_financial_information":
        for keys in found[:_opening_lines(rows)]:
            for k in [k for k in keys if k in row_labels.stocks]:
                del keys[k]
    for key, needed in row_labels.below.items():
        if any(key in keys for keys in found):
            runs_on = any("financial.cash_opening" in keys for keys in found)  # the end of a statement, on its next page
            top = next(
                (i for i, row in enumerate(rows) if needed.search(canonical_label(row.label))), 0 if runs_on else len(rows)
            )
            for keys in found[:top]:
                keys.pop(key, None)
    for i, keys in enumerate(found):
        barred = [k for k in keys if k in row_labels.not_in]
        if barred:
            names = {_section_above(rows, i, row_labels, statement, within=w) for w in (False, True)}
            for k in barred:
                if names & row_labels.not_in[k]:
                    del keys[k]
    for key, limit in (*row_labels.above.items(), *row_labels.one_part.items()):
        # printed again after an adjustment, the one above it is read; one_part: a line below it is never the field
        at = {k: [i for i, keys in enumerate(found) if held[i] and k in keys] for k in (key, limit)}
        if at[key] and at[limit] and (at[key][0] < at[limit][0] or key in row_labels.one_part):
            for keys in found[at[limit][0]:]:
                keys.pop(key, None)
    _not_the_whole(rows, found, held)
    first: dict[str, int] = {}
    for i, keys in enumerate(found):
        for k, n in keys.items():
            if held[i]:
                first[k] = min(n, first.get(k, n))
    kept = {i: tuple(sorted(k for k, n in keys.items() if n == first.get(k, n))) for i, keys in enumerate(found)}
    return {i: keys for i, keys in kept.items() if keys}


# --- which statement a table is -----------------------------------------------------------------------------
_TITLE_LEAD = re.compile(
    r"^(?:(?:annexure|appendix|schedule|exhibit)\s*[-–:]?\s*(?:[ivxlc]+|\d+)?\s*[a-z]?\b"
    r"|summary|statements?|of|our|consolidated|standalone|ind\s?as|audited|unaudited|special\s+purpose|interim|condensed"
    r"|financial\s+information|derived|from|and|[ivxlc]+[.)]|\d+(?:\.\d+)*[.)]?|\(?[a-z][.)]|[-–—:.,()\s]+)\s*")
_TITLE_TAIL = HEADER_WORDS | frozenset("""account accounts statement statements including other comprehensive income contd
    continued cont summary information financial data company group its subsidiary subsidiaries associate associates joint
    venture ventures all are unless otherwise stated except share per oci limited ltd""".split())
_NOTES_TITLE = re.compile(r"^(?:notes?\s+(?:to|forming|on|no\b|\d)|(?:material|significant)\s+accounting|accounting\s+polic"
                          r"|basis\s+of\s+(?:preparation|measurement)|corporate\s+information|company\s+(?:information|overview))")
_NOTE_HEADING = re.compile(r"^(?:note\s*)?\d{1,2}(?:\.\d{1,2})?(?:\s*\([a-z]\))?\s*[.):–-]?\s+[A-Z(]")
_SUB_HEADING = re.compile(r"^\(?(?:[A-Za-z]|[ivx]{1,4})[.)]?\s.*:\s*$")     # "A Statement of Profit and Loss:"
_OTHER_TITLES = {"changes_in_equity": ["changes in equity"]}
_COMPANY = re.compile(r"^.{0,80}?\b(?:limited|ltd)\b[\s.:,–-]*(?=\S)")
_AFTER_CIN = re.compile(
    r"^.*\bCIN\b[\s.:–-]*(?:No\.?\s*)?[LU]\d{5}[A-Z]{2}\d{4}[A-Z]{3}\d{6}\s*(?=\S)"
)  # the company's address and number


def _line_kind(line: str, titles: dict[str, list[str]]) -> str | None:
    """The statement a printed line is the title of, "notes" for a heading of the notes, or None for anything else.
    The whole line must read as a title: prose that names a statement is not one."""
    line = _AFTER_CIN.sub("", line)
    first = next((ch for ch in line if ch.isalpha()), "")
    if not first.isupper() or len(line) > 220:
        return None
    text = re.sub(
        r"(?:\bfinancial )?(?:statement|information) of", " ", canonical_label(line)
    ).strip()  # "Financial Statement of ..."
    if text.startswith("summari"):                          # "Summarised balance sheet" of an associate or venture
        return "notes"
    for candidate in (text, _COMPANY.sub("", text)):
        rest = candidate
        while (m := _TITLE_LEAD.match(rest)) and m.end():
            rest = rest[m.end():]
        for kind, phrases in {**titles, **_OTHER_TITLES}.items():
            for p in phrases:
                if rest.startswith(p):
                    words = re.findall(r"[^\W\d_]+", re.sub(DATE_PATTERN, " ", without_unit(rest[len(p):]) or ""))
                    if all(w in _TITLE_TAIL or len(w) == 1 for w in words):
                        return kind
        if _NOTES_TITLE.match(rest):
            return "notes"
    return "notes" if _NOTE_HEADING.match(line) else None


def _title_phrases(row_labels: RowLabels) -> dict[str, list[str]]:
    return {k: [canonical_label(p).replace("statement of", "").strip() for p in v]
            for k, v in row_labels.titles.items() if k not in row_labels.prose}


def line_kind(line: str, row_labels: RowLabels) -> str | None:
    """The statement one printed line is the title of, "notes" for a heading of the notes, or None."""
    return _line_kind(line, _title_phrases(row_labels))


def title_kind(text_above: str, row_labels: RowLabels) -> str | None:
    """The nearest title in the lines printed above a table: a statement of row_labels, "changes_in_equity", "notes",
    or None. A title may run over up to three lines. A lettered line with a colon under a note's own heading ("31 Tax
    expense", then "A Statement of Profit and Loss:", Gaja) heads a part of that note."""
    titles = _title_phrases(row_labels)
    lines = [x for x in text_above.split("\n") if x.strip()]
    for i in range(len(lines) - 1, -1, -1):
        for span in (1, 2, 3):
            if i - span + 1 >= 0 and (kind := _line_kind(" ".join(lines[i - span + 1:i + 1]), titles)):
                part = _SUB_HEADING.match(lines[i]) and any(_line_kind(x, titles) == "notes" for x in lines[:i])
                return "notes" if part else kind
    return None


def table_title(table: Table, row_labels: RowLabels) -> str | None:
    """title_kind of the lines above the table, or of a title printed inside its frame, over the row labels (where
    "Notes" is only the header of the note numbers)."""
    inside = title_kind("\n".join(table.columns[0]), row_labels) if table.columns else None
    return title_kind(table.text_above, row_labels) if inside in (None, "notes") else inside


def _label_count(table: Table, row_labels: RowLabels, statement: str) -> int:
    """How many different fields of a statement the table's rows carry."""
    return len({k for r in table.rows for k in ranked_fields(r.label, row_labels, statement)})


def _marked(table: Table, row_labels: RowLabels, statement: str) -> bool:
    def printed(options: Iterable[str]) -> bool:
        return any(_is(r.label, options, row_labels.suffixes) for r in table.rows)

    markers = row_labels.markers[statement]
    return printed([m for m in markers if isinstance(m, str)]) or any(
        all(printed([one]) for one in m) for m in markers if not isinstance(m, str))


_FACILITY = re.compile(r"\bfund[\s-]*based\b|\bguarantees?\b|\bletters?\s+of\s+credit\b", re.I)


def _all_dated(table: Table) -> bool:
    """Whether every column of figures names one period ("Sanctioned | Outstanding as on May 31, 2026" does not)."""
    periods = column_periods(table.columns)
    held = [c for c in range(1, len(table.columns)) if not _is_note_column(table, c)]
    return bool(held) and all(periods.get(c) for c in held)


_MISTITLED = 5                                          # lines of another statement that prove a title wrong


def _by_its_rows(table: Table, titled: str, allowed: set[str], row_labels: RowLabels) -> str:
    """The titled statement, unless the title is a misprint: none of the table's lines is one of that statement and many
    are another's (Baazar's profit and loss account is headed "Restated Statement of Assets and Liabilities")."""
    if titled in row_labels.prose or _label_count(table, row_labels, titled):
        return titled
    others = [k for k in allowed - row_labels.prose - {titled} if _label_count(table, row_labels, k) >= _MISTITLED
              and _marked(table, row_labels, k)]
    return others[0] if len(others) == 1 else titled


def table_statement(table: Table, row_labels: RowLabels, only: Iterable[str] | None = None) -> str | None:
    """The table's statement, among `only` if given: by the title above the table, else by its marker rows; None
    if neither or if the rows name more than one."""
    allowed = set(row_labels.titles) if only is None else set(only)
    kind = table_title(table, row_labels)
    if kind in allowed:
        return _by_its_rows(table, kind, allowed, row_labels)
    above = _SPACES.sub(" ", table.heading.lower())
    named = {k for k in allowed & row_labels.prose if any(p in above for p in row_labels.titles[k])}
    if not named and (kind is None or allowed & row_labels.prose):
        named = {k for k in allowed if _marked(table, row_labels, k) and (kind is None or k in row_labels.prose)}
        if not named and _all_dated(table) and not any(_FACILITY.search(r.label) for r in table.rows):
            named = {k for k in allowed & row_labels.dated_markers.keys()
                     if any(_is(r.label, row_labels.dated_markers[k], row_labels.suffixes) for r in table.rows)}
    return named.pop() if len(named) == 1 else None


def load_field_types(path: Path | None = None) -> dict[str, str]:
    data = yaml.safe_load((path or _CATALOGUE / "fields.yaml").read_text(encoding="utf-8"))
    return {f["key"]: f["type"] for f in data["fields"]}


# --- column periods -----------------------------------------------------------------------------------------
_D = DATE_PATTERN
_FY = r"(?:fiscals?(?:\s+years?)?|f\.?\s?y\.?|financial\s+years?)"
_WORD_LENGTHS = {"quarter": 3, "half": 6}
_MONTHS_IN_WORDS = "one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve"


def _fiscal(first: str, last: str | None) -> str:
    """The input for a fiscal year written with one year or two; two that don't follow each other ("2025-27") are a
    range of years, which no reader of one period accepts."""
    if last is None:
        return "fy" + first
    return f"fy{first}-{last}" if (int(last) - int(first)) % 100 == 1 else f"years {first} to {last}"


_PERIOD_PHRASES = [  # (pattern, how the match becomes a parse_period input)
    # "nine-months period/fiscal ended March 31, 2025": the date says which of the two it is
    (
        re.compile(
            rf"\b(three|six|nine)[\s-]*months?\s+periods?\s*/\s*(?:fiscals?|(?:financial\s+|fiscal\s+)?years?)\s+end(?:ed|ing)\s*,?\s*({_D})"
        ),
        lambda m: (
            f"year ended {m.group(2)}"
            if re.search(r"\bmar|\bmarch|[./-]0?3[./-]", m.group(2))
            else f"{m.group(1)} months ended {m.group(2)}",
            None,
        ),
    ),
    (re.compile(r"\byears?\s*,?\s*ended\s*,?\s+((?:19|20)\d{2})(?![\d,])"), lambda m: ("fy" + m.group(1), None)),
    (
        re.compile(
            rf"\b({_MONTHS_IN_WORDS}|\d{{1,2}})[\s-]*months?(?:['’]s?)?(?:[\s-]+periods?)?\s*,?\s*(?:end(?:ed|ing)\s*,?\s*(?:on\s+)?)?({_D})"
        ),
        lambda m: (f"{m.group(1)} months ended {m.group(2)}", None),
    ),
    (
        re.compile(rf"\b(quarter|half)s?(?:[\s-]+year)?(?:ly)?(?:\s+period)?\s+ended\s*,?\s*(?:on\s+)?({_D})"),
        lambda m: (f"{_WORD_LENGTHS[m.group(1)]} months ended {m.group(2)}", None),
    ),
    (re.compile(rf"\b(?:from\s+)?({_D})\s+(?:to|till|until)\s+({_D})"), lambda m: (m.group(0), "range")),
    # "period/year ended", "for the period ended / for the year ended": the date says which of the two it is
    (
        re.compile(
            rf"\bperiods?(?:\s*(?:ended\s*)?(?:/|or|and)?\s*(?:for\s+)?(?:the\s+)?(?:financial\s+|fiscal\s+)?years?)?\s*,?"
            rf"\s*end(?:ed|ing)\s*,?\s*(?:on\s+)?({_D})"
        ),
        lambda m: (m.group(1), "flow"),
    ),
    (
        re.compile(rf"\b(?:(?:financial\s+|fiscal\s+)?years?|fiscals?)\s*,?\s*(?:end(?:ed|ing)\s*)?,?\s*(?:on\s+)?({_D})"),
        lambda m: (f"year ended {m.group(1)}", None),
    ),
    (re.compile(rf"\b(?:as\s+(?:at|on|of)|at)\s*,?\s*({_D})"), lambda m: (f"as at {m.group(1)}", None)),
    (
        re.compile(
            rf"\b{_FY}\s*(?:,?\s*ended\s+)?['’]?\s*((?:19|20)\d{{2}}|\d{{2}})(?:\s*[-–/]\s*((?:19|20)\d{{2}}|\d{{2}}))?(?![\d,])"
        ),
        lambda m: (_fiscal(m.group(1), m.group(2)), None),
    ),
    # "For the Fiscal / period 2024"; "2023-24" by itself is how a fiscal year is written (Transrail)
    (re.compile(rf"\b{_FY}\s*/\s*periods?\s+((?:19|20)\d{{2}})(?![\d,])"), lambda m: ("fy" + m.group(1), None)),
    (
        re.compile(r"(?<![\d.,/-])((?:19|20)\d{2})\s?[-–]\s?(\d{2})(?![\d.,/-])"),
        lambda m: (_fiscal(m.group(1), m.group(2)), None),
    ),
]
_TWO_YEARS = re.compile(rf"(\byears? ended (?:{MONTH_PATTERN})\.? \d{{1,2}})(?:st|nd|rd|th)?,? "
                        r"(20\d{2}) ?[-–] ?(?:20)?(\d{2})\b")
_SHORT_RANGE = re.compile(rf"\b({MONTH_PATTERN})\.?\s?['’]\s?(\d{{2}})\s*(?:[-–]|to)\s*"
                          rf"({MONTH_PATTERN})\.?\s?['’]\s?(\d{{2}})(?!\d)")
_ONLY_DATE = re.compile(rf"({_D})")
_MONTH_YEAR = re.compile(rf"\b({MONTH_PATTERN})\.?[\s,]+((?:19|20)\d{{2}})\b")
_BOILERPLATE = re.compile(
    r"\bpre[\s-]*(?:offer|issue|ipo)\b|\b(?:unless|except\s+(?:as\s+)?)\s*(?:otherwise|stated|indicated|specified|mentioned|\s)+"
    r"|\bexcept\s+(?:for\s+)?(?:(?:the\s+)?(?:percentages?|ratios?|%|eps|(?:nav\s+)?per\s+(?:equity\s+)?share(?:\s+(?:data|amounts?|values?))?"
    r"|(?:share|per\s+share)\s+data|number\s+of\s+(?:equity\s+)?shares|and|or|/|,)\s*)+|[*#^†‡]")
# What a unit note leaves behind once its unit is taken out: "(₹ in million, other than share data)", "expect" for except.
_REST_OF_NOTE = re.compile(
    r"\(\s*,?\s*(?:(?:unless|otherwise|stated|indicated|other|than|except|expect|excluding|per|share|shares|equity|number"
    r"|of|data|amounts?|values?|nav|eps|ratios?|percentages?|or|and|as|for|the|if|any|where)\b[\s,/&-]*)+\)"
)
_FILLER = HEADER_WORDS | {
    "reviewed",
    "ending",
    "metrics",
    "operational",
    "key",
    "performance",
    "indicators",
    "data",
    "information",
    "statement",
    "statements",
    "pertaining",
    "or",
    "quarters",
    "stub",
    *_MONTHS_IN_WORDS.split("|"),
}
# A column of another set of figures: after the offer, pro forma, a growth rate, or the unit of measure.
_ANOTHER_BASIS = re.compile(r"\bas\s+adjusted\b|\bpost[\s-]*(?:offer|issue|ipo)\b|\bpro\s?-?\s?forma\b|\bcagr\b"
                            r"|^(?:units?|uom)(?:\s+of\s+measure(?:ment)?)?$")


# "JNK India Limited (Formerly known as ...) Restated Consolidated Statement of Assets and Liabilities | As at ...": the
# statement's title, printed inside the frame over the headings of its columns
_TITLE_IN_HEAD = re.compile(
    r"(?:^[^()]{0,80}?\b(?:limited|ltd)\b\.?\s*)?(?:\(\s*(?:formerly|previously|earlier) known as [^()]*\)\s*)?"
    r"(?:(?:restated|consolidated|standalone|summary(?: of)?|the) )*"
    r"(?:statements? of (?:(?:restated|consolidated|standalone) )*(?:assets (?:and|&) liabilities"
    r"|profits? (?:and|&) loss|cash ?flows?)"
    r"|cash ?flow statements?(?: for the year ended(?= as at))?)(?= |$)")


def header_text(header: Iterable[str]) -> str:
    """The header path as one lower-case line, without unit notes; "June 2026" reads as the month's last day."""
    text = _SPACES.sub(" ", " ".join(x for h in header if (x := without_unit(h)))).lower()
    text = re.sub(r"\basat\b", "as at", text)               # "Asat March 31, 2022" (Belrise)
    text = _TWO_YEARS.sub(lambda m: f"{m.group(1)}, 20{m.group(3)}" if int(m.group(3)) == int(m.group(2)) % 100 + 1
                          else m.group(0), text)            # "For the year ended March 31st 2022-2023" (Vibhor)
    text = _SHORT_RANGE.sub(r"1 \1 20\2 to \3 20\4", text)  # "April’25 - December’ 25" (Recode)
    text = " ".join(_TITLE_IN_HEAD.sub(" ", text).split())

    def last_day(m: re.Match) -> str:
        if re.search(r"\d(?:st|nd|rd|th)?\s*$", text[:m.start()]):
            return m.group(0)                              # "30 June 2026" names its day
        month = parse_date(f"1 {m.group(1)} {m.group(2)}")
        return f"{m.group(1)} {calendar.monthrange(month.year, month.month)[1]}, {m.group(2)}"

    text = re.sub(r"\(\s*[,/]?\s*\)", " ", _BOILERPLATE.sub(" ", _REST_OF_NOTE.sub(" ", text)))
    return _SPACES.sub(" ", _MONTH_YEAR.sub(last_day, text)).strip(" ,")


def _range_period(raw: str) -> Period:
    first, last = (parse_date(m.group(0)) for m in re.finditer(DATE_PATTERN, raw))
    months = (last.year - first.year) * 12 + last.month - first.month + 1
    if months == 12 and (first.month, last.month, last.day) == (4, 3, 31):
        return parse_period(f"fy{last.year}")              # a first year from the day of incorporation: "07 April 2022 to ..."
    if first.day != 1 or last.day != calendar.monthrange(last.year, last.month)[1] or not 1 <= months <= 12:
        raise NormalisationError(f"not a period of whole months: {raw!r}")
    return parse_period(f"{months} months ended {last:%d %B %Y}")


def _only_filler(text: str) -> bool:
    return "%" not in text and all(w in _FILLER for w in re.findall(r"[^\W\d_]+", text))


def column_period(header: Iterable[str], fy_end_month: int = 3, statement: str | None = None) -> Period | None:
    """The period a column header names, or None when it names none, more than one, or anything besides a period, a
    basis and a unit. A period ended on a date with no length printed is counted from the fiscal year start.
    `statement` ("flow" or "stock") reads a date printed alone."""
    low = header_text(header)
    for pattern, to_input in _PERIOD_PHRASES:
        matches = list(pattern.finditer(low))
        if not matches:
            continue
        rest = pattern.sub(" ", low)
        if re.search(r"\b(?:19|20)\d{2}\b", rest) or not _only_filler(rest):
            return None                                # two columns run together, or another kind of column
        found: dict[str, Period] = {}
        for m in matches:
            raw, kind = to_input(m)
            try:
                p = _range_period(raw) if kind == "range" else parse_period(raw, statement=kind, fy_end_month=fy_end_month)
            except NormalisationError:
                return None
            if p.type == PeriodType.FULL_YEAR and p.end.month != fy_end_month:
                return None                                # "year ended June 30" beside March years: not what it says
            found[p.label] = p
        return found.popitem()[1] if len(found) == 1 else None     # the most specific phrase present decides
    dates = {m.group(1) for m in _ONLY_DATE.finditer(low)}
    if statement and len(dates) == 1 and _only_filler(_ONLY_DATE.sub(" ", low)):
        try:
            return parse_period(dates.pop(), statement=statement, fy_end_month=fy_end_month)
        except NormalisationError:
            return None
    return None


_ANY_DATE = re.compile(DATE_PATTERN, re.I)
_BASIS_WORD = re.compile(r"\(?\b(?:consolidated|standalone)\b\)?")
_BARE_YEAR = re.compile(r"^((?:19|20)\d{2})$")
_ENDS_IN_YEAR = re.compile(r"^(.*\D)((?:19|20)\d{2})$")
_BANNER_YEAR = re.compile(rf"^(?:(as\s+(?:at|on|of))|(?:as\s+(?:at|on|of)\s*(?:/|and|&|or)\s*)?(?:for\s+)?(?:the\s+)?"
                          rf"(?:(?:financial\s+|fiscal\s+)?years?\s+ended|{_FY}(?:\s+ended)?))\s*,?\s*((?:19|20)\d{{2}})$")


def _in_step(run: list[tuple[int, int]], c: int) -> list[tuple[int, int]]:
    """The part of a run of (column, year) around column c in which the years go one by one the same way: the words
    over "As of March 31, 2024 | 2023" reach the 2025 on its left, not the June 2024 beyond it."""
    at = min((i for i, (k, _) in enumerate(run) if k >= c), default=0)
    parts = [[run[0]]] if run else []
    for before, here in zip(run, run[1:], strict=False):
        step = here[1] - before[1]
        last = parts[-1]
        if step in (1, -1) and (len(last) == 1 or last[1][1] - last[0][1] == step):
            last.append(here)
        else:
            parts.append([before, here] if step in (1, -1) else [here])
    held = [p for p in parts if run[at] in p]
    return held[0] if len(held) == 1 else []


def column_periods(columns: list[tuple[str, ...]], fy_end_month: int = 3,
                   statement: str | None = None) -> dict[int, Period | None]:
    """The period of each data column. A bare year (unit notes aside) takes the words printed over its neighbours
    ("Fiscal", "As at", "For the year ended March 31,") only when that column and the bare-year columns next to it run
    in consecutive years. The words may stand in a narrow column of their own between them ("2026 | Fiscals | 2025 |
    2024"). A year two neighbours claim for different periods gets the one no other column prints, else none ("... June
    30, 2026 | 2025 | 2026 | Fiscal 2025 | 2024": the second 2026 is the fiscal year). A date alone beside dates of the
    same day that all say one thing ("As at March 31, 2026 | As at March 31, 2025 | March 31, 2024") says it too."""
    if len(columns) > 2:                                  # a title over every column names all of their dates
        over_all = {x for x in columns[1] if all(x in h for h in columns[1:]) and len(set(_ANY_DATE.findall(x))) > 1}
        columns = [tuple(x for x in h if x not in over_all) for h in columns]
    periods = {c: column_period(h, fy_end_month, statement) for c, h in enumerate(columns) if c}
    texts = {c: " ".join(_BASIS_WORD.sub(" ", header_text(h)).split()) for c, h in enumerate(columns)}

    def read(words: str, year: int) -> Period | None:
        if m := _BANNER_YEAR.match(f"{words} {year}"):
            fy = parse_period(f"fy{year}", fy_end_month=fy_end_month)
            return parse_period(f"as at {fy.end:%d %B %Y}") if m.group(1) else fy
        return column_period([f"{words} {year}"], fy_end_month, statement)

    def bare(k: int) -> int | None:
        m = _BARE_YEAR.match(texts[k])
        return int(m.group(1)) if m and periods[k] is None and k not in disputed else None

    def run_from(c: int, year: int | None) -> list[tuple[int, int]]:
        run = [(c, year)] if year else []
        for step in (-1, 1):
            k = c + step
            while 0 < k < len(columns) and (not columns[k] or bare(k) is not None):
                if columns[k]:                            # an empty one is a spacer column
                    run.append((k, bare(k)))
                k += step
        return sorted(run)

    disputed: set[int] = set()
    while True:
        claims: dict[int, dict[str, Period]] = {}
        for c in range(1, len(columns)):
            banner = _ENDS_IN_YEAR.match(texts[c])
            words, year = (banner.group(1).strip(" ,"), int(banner.group(2))) if banner else (texts[c], None)
            if not words or (year is None and (periods[c] or bare(c))) or read(words, year or 2000) is None:
                continue
            run = run_from(c, year)
            run = _in_step(run, c) if year else run        # words in a column of their own reach the whole run
            years = [y for _, y in run]
            if {b - a for a, b in zip(years, years[1:], strict=False)} in ({1}, {-1}):
                for k, y in run:
                    if periods[k] is None and (p := read(words, y)):
                        claims.setdefault(k, {})[p.label] = p
        printed = {p.label for p in periods.values() if p}
        for k, found in claims.items():
            fresh = {label: p for label, p in found.items() if label not in printed}
            if len(found) > 1 and len(fresh) == 1:
                claims[k] = fresh
            elif not fresh:                                # another column prints the only period claimed for this one
                disputed.add(k)
                claims[k] = {}
        disputed |= {k for k, found in claims.items() if len(found) > 1}
        settled = {k: found.popitem()[1] for k, found in claims.items() if len(found) == 1}
        if not settled:
            break
        periods.update(settled)
    named = {(p.type, p.end.day, p.end.month) for p in periods.values() if p}
    if len(named) == 1 and named <= {(t, *rest) for t in (PeriodType.AS_ON, PeriodType.FULL_YEAR) for _, *rest in named}:
        (kind, day, month), = named
        for k in periods:
            if periods[k] is None and _ONLY_DATE.fullmatch(texts[k]):
                try:
                    on = parse_date(texts[k])
                except NormalisationError:
                    continue                               # "June 31, 2025": no such day
                if (on.day, on.month) == (day, month):
                    periods[k] = parse_period(f"{'as at' if kind == PeriodType.AS_ON else 'year ended'} {on:%d %B %Y}")
    return periods


def year_ending(period: Period) -> Period | None:
    """The period that ends on an as-on date, for an amount over a period in a column headed "As at March 31, 2025";
    any other period unchanged. None when none ends then."""
    if period.type != PeriodType.AS_ON:
        return period
    try:
        return parse_period(f"{period.end:%d %B %Y}", statement="flow")
    except NormalisationError:
        return None


# --- reading ------------------------------------------------------------------------------------------------
_NOTE_COLUMN = re.compile(
    r"^(?:annexure\s*[ivxlc\d]*\s*)?(?:notes?(?:\s*(?:nos?|ref|reference|annexure))?|ref(?:erence|er)?|annexure|schedule)"
    r"\.?\s*(?:nos?\.?)?\s*[ivxlc]*$")
_NOTE_REF = re.compile(r"^(?:note\s*)?\d{1,3}(?:\s*[.,&/]\s*\d{1,3})*(?:\s*\(?[a-z]{1,3}\)?)*$", re.I)
_LETTER = r"\(?\s*(?:[A-Z]|[IVX]{2,5})\s*\)?"
_FORMULA_REF = re.compile(rf"^{_LETTER}(?:\s*[=+/–-]\s*{_LETTER})*$", re.I)              # "(A)", "(C)=(A)+(B)"
_UNIT_COLUMN = re.compile(r"^(?:units?(?:\s+of\s+measure(?:ment)?)?|uom|currency)$", re.I)


def _is_note_column(table: Table, c: int) -> bool:
    """A column of note numbers: headed "Note", or with no heading and nothing but small whole numbers or the letters
    of a formula."""
    header = header_text(table.columns[c]) if c < len(table.columns) else ""
    if header:
        return bool(_NOTE_COLUMN.match(header))
    held = [r.cells[c - 1] for r in table.rows if r.cells[c - 1]]
    return bool(held) and all(_NOTE_REF.match(t) or _FORMULA_REF.match(t) for t in held)


def _outflow_only(label: str) -> bool:
    text = canonical_label(label)
    return "used in" in text and not re.search(r"\b(?:from|generated|provided|by)\b", text)


def _maturities_moved(table: Table, fields: dict[int, tuple[str, ...]]) -> bool:
    """SEBI's capitalisation statement counts the current maturities of long-term loans with the non-current
    borrowings, or prints them on a line of their own (Krishna Buildspace), where the balance sheet (Schedule III) has
    them in the current borrowings: two splits of one total.
    The current borrowings of such a table are not the balance sheet's line."""
    return any(_MATURITIES_HERE.search(canonical_label(row.label)) and CURRENT_BORROWINGS not in fields.get(i, ())
               for i, row in enumerate(table.rows))


def _plain_total(table: Table) -> dict[int, tuple[Row, int]]:
    """Balance sheets that print "Total" for total assets: value column -> (row of the assets side's total, column),
    only where it equals the total of equity and liabilities, to the rounding of the printed figures (APPL's two
    sides print 9,659.39 and 9,659.38)."""
    totals, other = [], None
    for i, row in enumerate(table.rows):
        head, _ = split_label(canonical_label(row.label))
        if head == "total assets":
            return {}
        if head == "total" and any(row.cells):
            totals.append(i)
        elif head in ("total equity and liabilities", "total liabilities and equity"):
            other = i
    side = None
    for n, i in enumerate(totals):
        above = " ".join(canonical_label(r.label) for r in table.rows[(totals[n - 1] + 1 if n else 0):i])
        if "assets" in above and "equity share capital" not in above:
            side = i
    others = [i for i in (*totals, *([other] if other is not None else [])) if i != side]
    if side is None or len(others) != 1:
        return {}
    out = {}
    for c, (a, b) in enumerate(zip(table.rows[side].cells, table.rows[others[0]].cells, strict=False), start=1):
        try:
            if a and b and is_value(a):
                x, y = parse_number(a).value, parse_number(b).value
                if x is not None and y is not None and abs(x - y) <= 5 * Decimal(1).scaleb(x.as_tuple().exponent):
                    out[c] = (table.rows[side], c)
        except NormalisationError:
            continue
    return out


def _headings_apart(rows: list[Row], row_labels: RowLabels, statement: str) -> list[Row]:
    """The heading of the next section run into the total above it ("Total non-current liabilities Current liabilities",
    Swara Baby) as a line of its own again: without it the next section's lines would belong to the one before."""
    headings = list(row_labels.sections.get(statement, {}).values())
    labels = {k: v for k, v in row_labels.labels.items() if statement in row_labels.statement_of[k]}
    out = []
    for row in rows:
        words = row.label.split() if any(row.cells) and re.match(r"(?:sub[\s-]?)?total\b", canonical_label(row.label)) else []
        for k in range(2, len(words)):
            total, heading = " ".join(words[:k]), split_label(canonical_label(" ".join(words[k:])))[0]
            if any(h.fullmatch(heading) for h in headings) and match_fields(total, labels, row_labels.suffixes):
                out += [replace(row, label=total), replace(row, label=" ".join(words[k:]), cells=[""] * len(row.cells),
                                                           boxes=[None] * len(row.boxes))]
                break
        else:
            out.append(row)
    return out


def _one_period_twice(out: ReadResult, where: list[tuple[int, int]]) -> None:
    """A header misprinted so that two columns name one period over different figures ("Fiscal 2023 | Fiscal 2024 | Fiscal
    2023", Zinka): which year any of the years' columns shows is not known, so none of them is read."""
    seen: dict[tuple, tuple[int, TableCandidate]] = {}
    twice = set()
    for (i, c), cand in zip(where, out.candidates, strict=True):
        k, other = seen.setdefault((i, cand.field_name, cand.period, cand.basis), (c, cand))
        if k != c and other.value != cand.value:
            twice.add((cand.period.label, cand.period.end - cand.period.start if cand.period.start else None))
    if not twice:
        return
    lengths, names = {length for _, length in twice}, ", ".join(sorted({label for label, _ in twice}))
    keep = []
    for cand in out.candidates:
        length = cand.period.end - cand.period.start if cand.period.start else None
        if length in lengths or any(length and x and abs((length - x).days) < 3 for x in lengths):
            out.issues.append(ReadIssue(cand.field_name, cand.page_index, cand.bbox, cand.raw_text,
                                        f"two columns of this table are headed {names} over different figures: "
                                        "which year each shows is not known"))
        else:
            keep.append(cand)
    out.candidates = keep


def read_table(table: Table, statements: Iterable[BasisStatement], *, row_labels: RowLabels | None = None,
               field_types: dict[str, str] | None = None, only: Iterable[str] | None = None,
               statement: str | None = None) -> ReadResult:
    """`only`: the statements to read from this table (others give nothing, not even issues). `statement`: the
    table's statement when the caller knows it from the reading order."""
    row_labels = load_row_labels() if row_labels is None else row_labels
    field_types = load_field_types() if field_types is None else field_types
    statement = statement or table_statement(table, row_labels, only)
    if statement is None:
        out = ReadResult()
        if table_title(table, row_labels) is not None:
            return out                                     # another statement, or a note
        wanted = {k: v for k, v in row_labels.labels.items()
                  if only is None or set(row_labels.statement_of[k]) & set(only)}
        for row in table.rows:
            if any(row.cells):
                for key in match_fields(row.label, wanted, row_labels.suffixes, row_labels.patterns):
                    out.issues.append(ReadIssue(
                        key, row.page_index, row.label_bbox, row.label,
                        f"{row.label!r}: the table's statement (balance sheet, P&L, cash flow or other financial "
                        "information) is not known from its title or rows; not read"))
        return out
    table = replace(table, rows=_headings_apart(table.rows, row_labels, statement))
    kind_of_date = {"balance_sheet": "stock", "profit_and_loss": "flow", "cash_flow": "flow"}.get(statement)
    periods = column_periods(table.columns, statement=kind_of_date)
    ends = {c: p.end for c, p in periods.items() if p is not None}
    bases = {cb.col: cb for cb in column_bases(table, list(statements), ends)}
    unit_column = next((c for c in range(1, len(table.columns)) if _UNIT_COLUMN.match(header_text(table.columns[c]))), None)
    skipped = {c for c in range(1, len(table.columns)) if c == unit_column or _is_note_column(table, c)}
    out = ReadResult()
    plain = _plain_total(table) if statement == "balance_sheet" else {}
    fields = row_fields(table.rows, row_labels, statement, skipped)
    if statement == "other_financial_information" and _maturities_moved(table, fields):
        fields = {i: left for i, keys in fields.items() if (left := tuple(k for k in keys if k != CURRENT_BORROWINGS))}
    only_parts = _only_parts(table.rows, fields, row_labels)
    silent = {c for c, h in enumerate(table.columns) if c and _ANOTHER_BASIS.search(header_text(h))}
    if not any(p for c, p in periods.items() if c not in skipped | silent):
        first = next(((i, k[0]) for i, k in fields.items() if field_types.get(k[0]) in _BASE_UNIT
                      and any(table.rows[i].cells)), None)
        if first and any(c not in skipped | silent for c in periods):
            row = table.rows[first[0]]
            heads = "; ".join(" ".join(h) or "-" for h in table.columns[1:])
            out.issues.append(ReadIssue(first[1], row.page_index, row.label_bbox, row.label,
                                        f"no column of this table names a period ({heads}); none of its lines is read"))
        return out
    sums = added_up(table.rows, fields, statement, [canonical_label(r.label) for r in table.rows], skipped)
    summed = {(a.field_name, c) for a in sums for c, x in enumerate(a.parts, start=1) if x}
    where: list[tuple[int, int]] = []                      # the row and column of each candidate
    for i, (row, whole) in enumerate([*((r, None) for r in table.rows), *((a.row, a) for a in sums)]):
        keys = fields.get(i, ()) if whole is None else (whole.field_name,)
        only_columns = None
        if not keys and any(r is row for r, _ in plain.values()):
            keys, only_columns = ("financial.total_assets",), set(plain)
        elif not keys and i in only_parts:
            keys, only_columns = (only_parts[i][0],), only_parts[i][1]
        if another_basis(row) or statement == "other_financial_information" and any(_OPENING_GROUP.search(g) for g in row.groups):
            continue
        printed_unit = find_unit(row.label) or (unit_column and find_unit(row.cells[unit_column - 1])) or table.unit
        for key in keys:
            kind = field_types.get(key)
            if kind not in _BASE_UNIT:
                continue
            for c, raw in enumerate(row.cells, start=1):
                if not raw or c in skipped or c in silent or (only_columns is not None and c not in only_columns):
                    continue
                box = row.boxes[c - 1] if c - 1 < len(row.boxes) else None
                box = tuple(box) if box else None

                def issue(reason: str, *, _key: str = key, _row=row, _raw: str = raw, _box=box) -> None:
                    out.issues.append(ReadIssue(_key, _row.page_index, _box, _raw, f"{_row.label!r}: {reason}"))

                header = table.columns[c] if c < len(table.columns) else ()
                period, noted = periods.get(c), ()
                if period is None:
                    if raw.rstrip(") ").endswith("%"):
                        continue                           # a "percentage of total income" column: never an amount
                    issue(f"no single period in the column header {' '.join(header)!r}")
                    continue
                if key in row_labels.stocks and period.type != PeriodType.AS_ON:
                    period = parse_period(f"as at {period.end:%d %B %Y}")
                elif key not in row_labels.stocks and period.type == PeriodType.AS_ON:
                    if (period := year_ending(period)) is None:
                        issue(f"an amount over a period under {' '.join(header)!r}, which ends no period")
                        continue
                    noted = ("the column is headed as at the last day of the period",)
                cb = bases.get(c)
                if cb is None or cb.basis is None:
                    issue(f"reporting basis of {period.label} unknown: {cb.reason if cb else 'no evidence'}")
                    continue
                try:
                    number = parse_number(raw)
                except NormalisationError:
                    issue(f"cell is not one number ({raw!r}): a column rule may be missing")
                    continue
                if number.kind == NumberKind.NOT_AVAILABLE or (key in EPS_FIELDS.values() and raw.strip(" ()") in _DASHES):
                    continue                               # a dash for a share's earnings: none is given (PNGS Reva)
                if whole is not None and any((d.field_name, d.period, d.basis) == (key, period, cb.basis)
                                             for d in out.candidates):
                    continue                               # a line of this table gives the whole of it already
                if whole is None and key == OTHER_EQUITY and (part := _beside_reserves(table.rows, i, c)):
                    if (key, c) in summed:
                        continue                           # added up with that line, below
                    issue(f"{part!r} stands beside it under 'Other equity': not the whole of it")
                    continue
                if number.kind == NumberKind.PERCENT:
                    issue("a percentage where an amount is expected")
                    continue
                if number.value > 0 and _outflow_only(row.label) and not any(t.startswith("(") for t in row.cells):
                    issue(f"the label says cash was used but the figure is positive ({raw!r})")
                    continue
                if number.value and _LOSS_IS_POSITIVE.search(normalise_label(row.label)):
                    issue(f"the label prints losses as positive figures ({raw!r}); its sign is not turned round here")
                    continue
                if number.value > 0 and says_loss(row.label):
                    issue(f"the label says a loss but the figure is positive ({raw!r})")
                    continue
                value, unit = number.value, None
                if value < 0 and key in row_labels.deducted and statement == "other_financial_information":
                    value = -value                       # taken off in a reconciliation, not a negative balance
                if kind == "currency":
                    mult = unit_multiplier(printed_unit)
                    if mult is None:
                        issue("no currency unit note on the row or the table; never assumed")
                        continue
                    value, unit = value * mult, printed_unit
                else:
                    unit = "₹"
                if whole is not None:
                    raw, noted = whole.parts[c - 1], (*noted, whole.note)
                elif key in row_labels.another_name and row_labels.another_name[key].search(canonical_label(row.label)):
                    noted = (*noted, f"printed as “{' '.join(row.label.split())}”")
                where.append((i, c))
                out.candidates.append(TableCandidate(
                    key, value, raw, unit, _BASE_UNIT[kind], period, cb.basis, row.page_index, box,
                    (*row.groups, row.label, *header), cb.source, tuple(cb.evidence_pages), (*number.notes, *noted)))
    _one_period_twice(out, where)
    made = {(c.period, c.basis) for c in out.candidates if c.field_name == "financial.pat" and c.value}
    out.candidates = [c for c in out.candidates
                      if not (c.field_name == "financial.pat_attributable_to_owners" and (c.period, c.basis) in made
                              and c.raw_text.strip() in _DASHES)]
    return out


OTHER_EQUITY = "financial.other_equity"
_EQUITY_SUM = re.compile(r"\btotal\b|\battributable to\b|\bnon[ -]?controlling\b", re.I)     # the lines that end "Other equity"


def _beside_reserves(rows: list[Row], i: int, column: int) -> str | None:
    """The label of a line with a figure in this column that shares a heading "Other equity" with the "Reserves and
    surplus" of rows[i]: SEDEMAC prints the equity part of its preference shares there. None: the line is the whole."""
    if canonical_label(rows[i].label) != "reserves and surplus":
        return None
    top = next((j for j in range(i - 1, max(i - 8, -1), -1) if canonical_label(rows[j].label) == "other equity"), None)
    if top is None or any(rows[top].cells):
        return None
    end = next((j for j in range(i + 1, min(i + 8, len(rows))) if not rows[j].label or _EQUITY_SUM.search(rows[j].label)), i + 1)
    for j in (*range(top + 1, i), *range(i + 1, end)):
        cell = rows[j].cells[column - 1] if column - 1 < len(rows[j].cells) else ""
        if re.search(r"[1-9]", cell):
            return rows[j].label
    return None


_DASHES = frozenset("-–—")                             # under a profit, "-" for the owners says it was not split (Jinkushal)
_LOOKS_LIKE = 3                                        # different lines of one statement an untitled table must print


def _carried_on(table: Table, before: str | None, row_labels: RowLabels, allowed: set[str]) -> str | None:
    """The statement of a table with no title of its own, from what was printed before it and from its rows."""
    if before == "notes":
        return None
    counts = {k: _label_count(table, row_labels, k) for k in allowed}
    best = max(counts, key=counts.get, default=None)
    if best is None or not counts[best] or sum(v == counts[best] for v in counts.values()) > 1:
        return None
    if best == before:
        return best
    return best if counts[best] >= _LOOKS_LIKE and _marked(table, row_labels, best) else None


_COMPANY_LINE = re.compile(
    r"^(?:\(?(?:\d{1,2}|[a-z]|[ivx]{1,4})[.)]+\s*)?(?:(?:m/s\.?|for)\s+)?"
    r"([a-z][\w&.,'’() -]{1,90}?)\s+(?:(?:private|pvt\.?)\s+)?(?:limited|ltd)\b\.?"
    r"\s*(?:[(\[][^()\[\]]*[)\]]?)?\s*[.:]?$",
    re.I,
)
_NAME_WORD = re.compile(r"(?:[^a-z].*|of|and|the|for|in|de|&)$")       # how a word of a printed name starts
_HEAD_WORD = re.compile(r"particulars?", re.I)
_COMMON_NAME_WORDS = frozenset("private pvt limited ltd india the and of company companies co industries".split())


def another_basis(row: Row) -> bool:
    """Whether the row stands under a heading such as "KPIs based on the Pro Forma Financial Information"."""
    return any(_ANOTHER_BASIS.search(g.lower()) for g in row.groups)


# "Net debt (opening)": the year before's figures (Bharti Hexacom)
_OPENING_GROUP = re.compile(r"\(\s*opening\s*\)|^opening\b", re.I)
_CARVED_OUT = re.compile(r"\bcarved?[\s-]*out\b[^.]{0,60}\b(?:statements?|balance\s+sheet|assets\s+and\s+liabilities)\b", re.I)


def pro_forma(table: Table) -> bool:
    """Whether the heading right above the table, unit notes aside, says that its figures are pro forma: as if a later
    acquisition had been there from the start, so not the issuer's own results. Nor are the "special purpose carved-out
    combined" accounts of a business bought since (NTPC Green)."""
    if _CARVED_OUT.search(table.text_above):
        return True
    said = re.split(r"\bsets?\s+(?:forth|out)\b", " ".join(table.text_above.split()), flags=re.I)
    if len(said) > 1 and re.search(r"\bpro\s?-?\s?forma\b", said[-1], re.I) and not re.search(r"\brestated\b", said[-1], re.I):
        return True                                        # "The following table sets forth our Pro Forma ..." (Innova)
    for line in reversed(table.text_above.split("\n")):
        if re.search(r"\bpro\s?-?\s?forma\b", line, re.I) and not line.rstrip().endswith("."):
            return True
        if line.strip() and not find_unit(line):
            return False
    return False


_FOREIGN = re.compile(                                      # "(U.S. dollars in millions, except percentages)" (Hexaware)
    r"(?:\bdollars?|\$|\busd|\beuros?|€|£|\bgbp|\baed)\s*\)?\s*(?:\(?in\s+)?(?:millions?|mn|billions?|bn|thousands?|lakhs?|crores?)\b"
    r"|\bin\s+(?:millions?|thousands?|billions?)\s+of\s+(?:u\.?\s?s\.?\s*)?(?:dollars|euros)\b", re.I)


def foreign_currency(table: Table) -> bool:
    """Whether the nearest line that names the table's unit names dollars or another currency: the issuer's figures
    translated for the reader's convenience, never amounts in rupees."""
    for line in (" ".join(" ".join(h) for h in table.columns), *reversed(table.heading.split("\n"))):
        if _FOREIGN.search(line):
            return True
        if find_unit(line):
            return False
    return False


def _name_words(name: str) -> set[str]:
    return {w for w in re.findall(r"[^\W_]{2,}", name.lower())} - _COMMON_NAME_WORDS


# "Summary of selected Financial Information of Pace Renewable Energies Private Limited" (Pace Digitek, on a subsidiary)
_FIGURES_OF = re.compile(
    r"\bfinancial (?:information|statements?|data|results|performance) of "
    r"(?:our (?:[\w-]+ ){0,4}?subsidiar(?:y|ies),? )?"
    r"((?:(?!(?:and|of|for|as|our|the)\b)[^\W_][\w&.’'()-]* ){1,7}?)(?:private |pvt\.? )?(?:limited|ltd)\b", re.I)


# "The financial details of TCIL for the financial years ... are as follows" (Bharti Hexacom, on a shareholder);
# "For MPHPL: Reconciliation of Equity Share Capital to Net worth for MPHPL" (Ventive, on a subsidiary)
_SHORT_NAME = re.compile(r"\b(?i:financial\s+(?:details|information|performance|results)|net\s?worth|ebitda"
                         r"|for\s+\w[\w&. ]{1,12}:.{0,120}?)"
                         r"\s+(?i:of|for)\s+([A-Z][A-Z&]{2,9})\b(?!\s+(?:Limited|LIMITED|Ltd))")
_NOT_A_NAME = frozenset("EBITDA EBIT EBITDAM PAT PBT ROE ROCE RONW NAV EPS KPI KPIS IPO INR USD GAAP IND CAGR MSME OUR THE RHP "
                        "DRHP SEBI ICDR FYE".split())


def _short_named(text_above: str, issuer: str | None) -> str | None:
    """The short name in capitals the lines right above a table say its figures are of, when it cannot be the issuer's: one
    that opens with the issuer's own first letter, or is a word of its name, may be."""
    lines = [line.strip() for line in text_above.split("\n") if line.strip()][-4:]
    names = [n for n in _SHORT_NAME.findall(" ".join(lines)) if n not in _NOT_A_NAME]
    if not names or not issuer:
        return None
    return names[-1] if names[-1][0] != issuer.strip()[:1].upper() and names[-1].lower() not in issuer.lower() else None


def another_company(text_above: str, issuer: str | None) -> str | None:
    """The company named in the lines above a table when it is not the issuer: a prospectus may also print the accounts
    of a subsidiary, or a listed peer's indicators. Only a line that is nothing but one company's name counts, not a
    sentence that mentions one, and only a name that shares no word of its own with the issuer's; or the company whose
    financial information the lines say it is, whatever words the two names share. A line that opens with "of" is the end
    of a sentence: Central Mine is a subsidiary "of Coal India Limited"."""
    own = _name_words(issuer or "")
    of = [m.group(1).strip() for m in _FIGURES_OF.finditer(" ".join(text_above.split()))]
    if own and of and (named := _name_words(of[-1])) and named - own and own - named:
        return of[-1]
    names = [m.group(1) for line in text_above.split("\n") if (m := _COMPANY_LINE.match(line.strip()))
             and not m.group(1).startswith("of ") and all(_NAME_WORD.match(w) for w in m.group(1).split())
             and not re.search(r"\b(?:limited|ltd)\b", m.group(1), re.I)]
    if not (own and names and (named := _name_words(names[-1]))):
        return _short_named(text_above, issuer)
    if not named & own:
        return names[-1]
    # "Stanley Retail Limited" right above the table, in the prospectus of Stanley Lifestyles Limited: a subsidiary. A name
    # that only spells the issuer's another way is the issuer's.
    above = next((line.strip() for line in reversed(text_above.split("\n")) if line.strip() and not find_unit(line)
                  and not _HEAD_WORD.fullmatch(line.strip())), "")
    theirs, ours = named - own, own - named
    alike = any(SequenceMatcher(None, a, b).ratio() > 0.7 for a in theirs for b in ours)
    right_above = _COMPANY_LINE.match(above)
    return names[-1] if right_above and right_above.group(1) == names[-1] and theirs and ours and not alike else None


# "Financial information relating to the discontinued operations i.e. transferred businesses ... is set out below:"
_PART_OF_IT = re.compile(
    r"\b(?:discontinued (?:operations?|business(?:es)?)|(?:transferred|demerged) (?:business(?:es)?|undertakings?"
    r"|divisions?|units?)|disposal groups?)\b[^.]{0,400}?\b(?:below|as follows|as under)\s*[:.–-]*\s*(?P<title>.{0,160})$", re.I)


def part_of_it(text_above: str) -> bool:
    """Whether the sentence right above a table says that it shows only a business given up: a second "Statement of Profit
    and Loss", among the notes, of the operations demerged or held for sale (Krystal)."""
    m = _PART_OF_IT.search(" ".join(text_above.split()))
    return m is not None and not re.search(r"\b(?:consolidated|restated)\b", m.group("title"), re.I)


_STATEMENTS = ("balance_sheet", "profit_and_loss", "cash_flow")
_SAME_FIGURES = 3                                        # figures a statement must share with one whose unit is printed


def _figures(table: Table) -> set[tuple[date, str]]:
    """The table's figures of five digits and more, each with its column's period end."""
    ends = {c: header_period_end(h) for c, h in enumerate(table.columns) if c}
    return {(ends[c], digits) for row in table.rows for c, raw in enumerate(row.cells, start=1)
            if ends.get(c) and len(re.sub(r"\D", "", digits := raw.strip(" ()-–*#^"))) >= 5 and is_value(raw)}


def _printed_units(todo: list[tuple[Table, str | None]], known: Units) -> Units:
    """Every figure of the tables that name their unit, with the unit and the page, on top of those already known."""
    printed = {f: dict(units) for f, units in known.items()}
    for t, kind in todo:
        if t.unit and (kind is None or kind in _STATEMENTS):
            for f in _figures(t):
                printed.setdefault(f, {}).setdefault(t.unit, t.page_index)
    return printed


def unit_elsewhere(table: Table, printed: Units) -> tuple[str, int] | None:
    """The unit, and the page that names it, of the statements that print the same figures for the same dates. None
    with fewer than three figures in common, or figures in common with statements in two units."""
    shared = [units for f in _figures(table) if (units := printed.get(f))]
    if len(shared) < _SAME_FIGURES or len({u for units in shared for u in units}) != 1:
        return None
    return next(iter(shared[0].items()))


def _units_shown_elsewhere(todo: list[tuple[Table, str | None]], printed: Units) -> list[tuple[Table, str | None, str | None]]:
    """A statement printed without a unit note takes the unit of the statements that print the same figures for the
    same dates (the profit a cash flow starts from is the profit and loss account's), or of the page it runs on from.
    Each with where its unit comes from (None: it is printed). A unit is never assumed: with fewer than three figures
    in common, or figures in common with statements in two units, the table stays without one."""
    out: list[tuple[Table, str | None, str | None]] = []
    for t, kind in todo:
        source = None
        if (kind is None or kind in _STATEMENTS) and not t.unit:
            prev = out[-1] if out else None
            if shown := unit_elsewhere(t, printed):
                unit, page = shown
                t, source = (
                    replace(t, unit=unit),
                    f"unit not printed here: the same figures stand in {unit} on PDF page {page + 1}",
                )
            elif (prev and prev[1] == kind is not None and prev[0].unit and 0 <= t.page_index - prev[0].pages[-1] <= 1
                    and [header_text(h) for h in t.columns[1:]] == [header_text(h) for h in prev[0].columns[1:]]):
                t = replace(t, unit=prev[0].unit)
                source = f"unit not printed here: the statement runs on from PDF page {prev[0].pages[-1] + 1}, in {t.unit}"
        out.append((t, kind, source))
    return out


def or_issue(read: Callable[[], ReadResult], table: Table, field_name: str) -> ReadResult:
    """What a reader makes of one table. A table printed in a way that breaks it is an issue to look at by hand: it never
    costs the rest of the document."""
    try:
        return read()
    except (ArithmeticError, AttributeError, LookupError, TypeError, ValueError) as err:
        log.exception("table on page index %s could not be read", table.page_index)
        return ReadResult(issues=[ReadIssue(field_name, table.page_index, table.bbox, table.heading,
                                            f"the table could not be read ({type(err).__name__}); none of its lines is")])


def read_tables(tables: Iterable[Table], statements: Iterable[BasisStatement], *,
                notes_before: Collection[int] = (), issuer: str | None = None, units: Units | None = None,
                **kw: Any) -> ReadResult:
    """Every table read in document order, with one load of the catalogue files (parsing them per table took half of
    a whole run). notes_before: pages the notes had begun before, on pages that were not parsed (statement_pages).
    issuer: its legal name, so that a table headed with another company's name is left alone. units: what the statements
    read before said of their figures (ReadResult.units), for a table that prints the same ones without a unit."""
    statements = list(statements)
    kw = {"row_labels": load_row_labels(), "field_types": load_field_types(), **kw}
    row_labels, only = kw["row_labels"], kw.get("only")
    allowed = set(row_labels.titles) if only is None else set(only)
    todo: list[tuple[Table, str | None]] = []
    before, last_page, forma = None, None, False
    for t in tables:
        kind = table_title(t, row_labels)
        if t.page_index in notes_before and t.page_index != last_page:
            before = "notes"
        if kind:
            before = kind
        elif before != "notes" and last_page is not None and t.page_index - last_page > 2:
            before = None                                  # another part of the document
        last_page = t.pages[-1]
        forma = pro_forma(t) or forma and not t.text_above.strip()      # or the rest of one, on the next page
        if forma or foreign_currency(t):
            continue
        if another_company(t.heading, issuer) or part_of_it(t.text_above):
            before = "notes"                               # nor is an untitled table after it the issuer's statement
            continue
        if allowed & row_labels.prose:
            todo.append((t, None))
        elif kind in allowed:
            todo.append((t, kind))
        elif kind is None and (carried := _carried_on(t, before, row_labels, allowed)):
            todo.append((t, carried))
    out = ReadResult()
    out.units = _printed_units(todo, units or {})
    for t, kind, source in _units_shown_elsewhere(todo, out.units):
        read = or_issue(partial(read_table, t, statements, **kw, statement=kind), t, f"financial.{kind or 'statement'}")
        if source:
            read.candidates = [
                replace(c, notes=(*c.notes, source)) if c.unit_as_printed == t.unit else c for c in read.candidates
            ]
        out.extend(read)
    only_the_closing_cash(out)
    return out


_BANK_TOO = re.compile(r"\bbank balances?\b(?!.*\bcash equivalent)")


def only_the_closing_cash(out: ReadResult) -> None:
    """"Cash and bank balances", the one line an old layout of the balance sheet has (Karbonsteel), may hold deposits
    that are no cash equivalents. It is kept as the cash and cash equivalents only where the cash flow statement ends
    on the same figure on that day. Every reader that uses the row labels needs this once it has read all its pages."""
    closing = {(c.period.end, c.basis, c.value) for c in out.candidates if c.field_name == "financial.cash_closing"}
    out.candidates = [c for c in out.candidates if c.field_name != "financial.cash_and_equivalents"
                      or not any(_BANK_TOO.search(canonical_label(n)) for n in c.notes)
                      or (c.period.end, c.basis, c.value) in closing]


def dedupe_key(checksum: str, c: TableCandidate, code_version: str = CODE_VERSION) -> str:
    """One candidate per document, field, basis, period, page and cell box, per code version (and so per method)."""
    parts = [checksum, c.field_name, c.basis.value, c.period.label, str(c.page_index), repr(c.bbox), code_version]
    return hashlib.sha256("|".join(parts).encode()).hexdigest()


def shown_note(notes: Iterable[str]) -> str | None:
    """The notes a reviewer is shown, in words; a footnote mark ("*", "(1)") alone is not one."""
    return "; ".join(dict.fromkeys(n for n in notes if " " in n)) or None


def store_candidates(session: Session, case_id: Any, document: Document, result: ReadResult, *,
                     method: ExtractionMethod = ExtractionMethod.PARSER, code_version: str = CODE_VERSION,
                     action: str = "document.table_fields_read", extra: dict | None = None) -> list[FieldCandidate]:
    """Append the candidates not stored before; cite each with its page's printed label and section. Issues are
    returned in the audit event's summary and raised as exceptions by s5_validate. Method B (vision_reader) stores
    through here with its own method, code version and audit action."""
    pages = {p.page_index: p for p in session.scalars(select(Page).where(Page.document_id == document.id))}
    keys = [dedupe_key(document.checksum, c, code_version) for c in result.candidates]
    stored = set(session.scalars(select(FieldCandidate.dedupe_key).where(FieldCandidate.dedupe_key.in_(keys))))
    added = []
    for c, key in zip(result.candidates, keys, strict=True):
        if key in stored:
            continue
        stored.add(key)
        page = pages.get(c.page_index)
        fc = FieldCandidate(
            case_id=case_id, field_name=c.field_name, reporting_basis=c.basis, raw_text=c.raw_text,
            unit_as_printed=c.unit_as_printed, base_unit=c.base_unit, table_header_path=list(c.header_path),
            method=method, code_version=code_version, dedupe_key=key, created_by=ACTOR, note=shown_note(c.notes),
            period_type=c.period.type, period_start=c.period.start, period_end=c.period.end,
            period_months=c.period.months, period_label=c.period.label, source_document_id=document.id,
            page_index=c.page_index, page_label=page.printed_label if page else None,
            section=page.section if page else None, bbox=list(c.bbox) if c.bbox else None)
        fc.value = c.value
        session.add(fc)
        added.append(fc)
    session.flush()
    if added or result.issues or extra:
        append_event(session, actor=ACTOR, action=action, record_type="document",
                     record_id=document.id, source_document_id=document.id,
                     after_value={"candidates": len(added), "skipped_as_stored": len(keys) - len(added),
                                  "issues": [{"field": i.field_name, "page_index": i.page_index, "raw_text": i.raw_text,
                                              "reason": i.reason} for i in result.issues],
                                  "code_version": code_version, **(extra or {})})
    return added
