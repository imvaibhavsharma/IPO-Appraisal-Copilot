"""
Extracts non-table fields (issuer, issue terms, dates, rating) from the text layer as cited candidates (design §4.4).

- Reading text: a page's words joined in the text layer's reading order, each character mapped back to its word,
  so a pattern match gives the boxes of exactly the words it covers. The citation box is the union of the words
  in the rule's cited groups (the value, or the cells that prove it), on the page the match is on.
- Rules: label-anchored patterns, each limited to the document types and sections the value is printed in (the
  SEBI cover table "DETAILS OF THE OFFER TO PUBLIC", the cover's offer calendar, "ISSUED, SUBSCRIBED AND PAID-UP
  SHARE CAPITAL BEFORE THE OFFER", the price band advertisement's programme and price band lines, the restated
  financial information's statement naming the subsidiaries as wholly owned, the capital structure's SEBI
  shareholding pattern row "(A) Promoters and Promoter Group"). A rule takes
  its first match in the document unless it lists every match (credit rating sentences).
- Values: counts and per-share amounts parsed from the printed string into Decimal (normalise.parse_number; the
  ad's backtick is the rupee sign); dates day-first into ISO dates; lists (BRLMs, exchanges) in printed order.
- Never a guess. A printed placeholder (₹[●]) gives nothing. Issue type is read from the TYPE cell and checked
  against the fresh issue cell: "Offer for Sale" with a fresh issue amount printed is an issue, not a candidate.
  A rating's outlook or date that its sentence does not print is null, and so is the instrument unless a sentence
  beside it says what the agency rated ("had rated our total bank loan facilities") and names one kind only; R1
  gives Manual review for what is null;
  "As on the date of this RHP" dates it by the document's own printed date ("Dated October 10, 2026").
- Promoter and promoter group post-offer shares (promoter_post_offer): the RHP prints them as [●]; the price band
  ad prints one row per promoter (A) and promoter group member (B), at both ends of the band, assuming full
  subscription, with no total. Code sums the printed rows (approved 13 Dec 2026), only when every row is the
  same at both ends and the rows' pre-offer shares add up to the RHP's printed promoter and promoter group
  total; otherwise nothing is stored and the reason is an issue. Run once the RHP figure is resolved.
- Shares offered by the promoters and the promoter group (promoter_offered): the RHP cover's offer sentence
  names each selling shareholder's "UP TO <n> EQUITY SHARES ... BY <name>" and labels the groups ("(COLLECTIVELY
  REFERRED TO AS THE "PROMOTER SELLING SHAREHOLDERS")", "(THE "PROMOTER GROUP SELLING SHAREHOLDER")"), and its
  table of selling shareholders prints each one's type beside the shares or the amount offered. Code sums the
  promoter and promoter group items, only when all items add up to the offer for sale; the post-offer promoter
  holding is then derived (s6 promoter_post_shares_derived), so a scanned ad whose OCR misreads the rows does
  not leave it missing.
- The offer's parts (offer_table, reservations): each as printed, a number of shares or an amount in rupees; the
  other form follows from the price (s6). What is set aside for employees and a listed parent's shareholders, and
  what the "Net Offer" leaves out, are read from the cover's offer paragraph; a split "of the Offer" sets nothing
  aside.
- OCR of a scanned ad reads the rupee sign as "$", "%" or "#": the employee discount rule accepts those glyphs
  before the amount (the printed text is kept as read; the unit is the rupee the RHP prices the offer in).
- The LLM is not involved: these fields are printed in fixed SEBI formats. The issuer's industry is its own
  sentence "Our Company operates in the <words> sector|industry" (risk factors, our business), kept as worded;
  the bank's category is mapped from it by an explicit table (industry_map.py). Fields that need reading prose
  (risk factors, objects) are left to the LLM field-group extractor (llm/adapter.py), not guessed here.

Inputs:   classified pages (Page rows with section) and their stored word boxes (s2_parse/text_layer.py)
Outputs:  TextCandidate and TextIssue lists; store_candidates writes Field Candidates (method Text), once each
          (dedupe key), with the page's printed label and section, and audits the read
Tests:    tests/test_text_fields.py: every candidate has page index, label, box; Tonbo RHP and price band ad
          values match the gold set, each box on the gold box
Design:   docs/design.md §4.4, §4.5, §6
Status:   done (see docs/file-ownership.md)
"""

import hashlib
import json
import logging
import re
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.audit_chain import append_event
from app.core.errors import NormalisationError
from app.core.storage import Storage
from app.models.document import Document
from app.models.enums import DocumentType, ExtractionMethod, ReportingBasis
from app.models.field_candidate import FieldCandidate
from app.models.page import Page
from app.pipeline.s5_validate.normalise import NumberKind, parse_date, parse_number

CODE_VERSION = "text_fields.8"
ACTOR = "system:s4_extract"
Box = tuple[float, float, float, float]

_OFFER_DOCS = frozenset({DocumentType.RHP, DocumentType.DRHP, DocumentType.RHP_ADDENDUM})
_AD = frozenset({DocumentType.PRICE_BAND_AD_EN, DocumentType.PRICE_BAND_AD_HI})   # the Hindi paper's ad prints the same terms
_COVER = frozenset({"Cover page"})             # its pages are read as one text: a block may run over the page
_AFTER_THE_REST = frozenset({"Cover page", "Offer document summary"})     # cover wordings tried where no other rule has read
_DEFINED_BY = 60                                         # the last page the definitions may still stand on
_DEFINITIONS = frozenset({None})                # the definitions come before the first section the catalogue names

_MONTHS = "january|february|march|april|may|june|july|august|september|october|november|december"
_ORD = r"(?:st|nd|rd|th)?"
DATE = (rf"(?i:(?:{_MONTHS})\s+\d{{1,2}}{_ORD}(?:,\s*|\s+)\d{{4}}|\d{{1,2}}{_ORD}\s+(?:{_MONTHS}),?\s+\d{{4}})")
_ON_A = r"(?:mon|tues|wednes|thurs|fri|satur|sun)day[,.]?\s+"
_WEEKDAY = rf"(?:{_ON_A})?"
_RUPEE = r"(?:₹|`|Rs\.?|INR)"
_OFFER = r"(?:OFFER|ISSUE)"                                       # the RHP calls itself an Offer or an Issue
_MARKS = r"(?:\s?(?:[*^#@$~†‡]+|\(\d{1,2}\)))*"                  # footnote marks after a label or a value
_LIMIT = r"NOT\s+(?:MORE|LESS)\s+THA[NT]"                          # "NOT LESS THAT 75%": Wakefit's own misprint
_OF_OFFER = rf"OF\s+THE\s+(?:NET\s+)?{_OFFER}"
_SHARES_IE = r"[\d,]+\s+EQUITY\s+SHARES,?\s+I\.\s?E\.?,?\s+"
_BLANK = r"\[\s?[^\]\w\s]{0,2}\s?\]"                             # the placeholder [●], however its bullet is encoded
# A company name as printed: "KFin Technologies Limited", "Goldman Sachs (India) Securities Private Limited",
# "BEELINE CAPITAL ADVISORS PRIVATE LIMITED". A run of capitalised words that ends in Limited; a table's or the
# cover's own words ("Contact Person", "Book Built Offer") are never part of it.
_CAPWORD = (r"(?!(?i:OFFER|ISSUE|DATE|DAY|PERIOD|PROSPECTUS|REGISTRARS?|MANAGERS?|BOOK|BUILT|NAMES?|LOGOS?|CONTACT|PERSONS?|"
            r"TELEPHONE|TEL|E-?MAIL|WEBSITE|FAX|SEBI|\((?:FORMERLY|ERSTWHILE|PREVIOUSLY|EARLIER))\b)\(?[A-Z][\w&.'’-]*\)?")
COMPANY = rf"(?<![\w@.(]){_CAPWORD}\s+(?:(?:{_CAPWORD}|&|and)\s+)*?(?:Limited|LIMITED|Ltd\.?|LTD\.?)(?![\w])"
# Banks that act as lead managers under a name without "Limited".
_BANK = r"(?<![\w@.(])(?:BNP\s+(?i:Paribas)|(?i:Barclays\s+Bank\s+PLC))(?![\w@.])"
_ISSUER = COMPANY.replace("|&|and)", "|&|and|of|the|for|in)")          # "Rays of Belief Limited", where only a name can stand


# A full stop that ends a sentence, not the one of an initial or a short form ("H. Sarna", "Pte. Ltd").
_SENTENCE_END = (r"(?<!\b[A-Z])(?<!\bPte)(?<!\bLtd)(?<!\bPvt)(?<!\bCo)(?<!\bInc)(?<!\bMr)(?<!\bMrs)(?<!\bMs)(?<!\bDr)"
                 r"(?<!\bSmt)\.(?:\s+(?=[A-Z])|$)")


def _spaced(phrase: str) -> str:
    """The words with a space allowed inside them: a narrow cover cell breaks "aggregating" into "aggrega ting"."""
    return r"\s+".join(r"\s?".join(re.escape(c) for c in w) for w in phrase.split())


@dataclass(frozen=True)
class TextPage:
    page_index: int
    section: str | None
    words: list[tuple]                          # (x0, y0, x1, y1, text, block, line, word), reading order


@dataclass(frozen=True)
class TextCandidate:
    field_name: str
    value: Any                                  # Decimal, str, date, list or list of dicts (rating)
    raw_text: str
    unit_as_printed: str | None
    base_unit: str | None
    page_index: int
    bbox: Box
    rule: str
    notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class TextIssue:
    field_name: str
    page_index: int
    bbox: Box | None
    raw_text: str | None
    reason: str


@dataclass
class TextResult:
    candidates: list[TextCandidate] = field(default_factory=list)
    issues: list[TextIssue] = field(default_factory=list)


log = logging.getLogger(__name__)
_FAULTS = (ArithmeticError, AttributeError, LookupError, TypeError, ValueError)      # NormalisationError is a ValueError


def or_text_issue(read: Callable[[], Any], field_name: str, page_index: int = 0) -> TextResult:
    """What one reader makes of a document. Words printed in a way that break it are an issue to look at by hand: they
    never cost the other fields, nor the document. A reader that adds to a result of its own returns nothing here."""
    try:
        got = read()
        return got if isinstance(got, TextResult) else TextResult()
    except _FAULTS as err:
        log.exception("%s could not be read", field_name)
        return TextResult(issues=[TextIssue(field_name, page_index, None, None,
                                            f"the reader of this field stopped ({type(err).__name__}): read it by hand")])


# --- reading text with word boxes ---------------------------------------------------------------------------
@dataclass(frozen=True)
class ReadingText:
    text: str
    starts: list[int]                           # character offset of each word
    words: list[tuple]
    pages: tuple[int, ...] = ()                 # each word's PDF page index, when the text joins several pages

    def _ids(self, spans: Iterable[tuple[int, int]]) -> list[int]:
        spans = [sp for sp in spans if sp[0] < sp[1]]
        return [k for k, (w, s) in enumerate(zip(self.words, self.starts, strict=True))
                if any(s < b and s + len(w[4]) > a for a, b in spans)]

    def words_in(self, start: int, end: int) -> list[tuple]:
        return [self.words[k] for k in self._ids([(start, end)])]

    def cite(self, spans: Iterable[tuple[int, int]], page_index: int = 0) -> tuple[int, Box | None]:
        """The page and box of the words the spans cover: over a page break, those on the first page."""
        ids = self._ids(spans)
        if ids and self.pages:
            page_index = self.pages[ids[0]]
            ids = [k for k in ids if self.pages[k] == page_index]
        ws = [self.words[k] for k in ids]
        if not ws:
            return page_index, None
        return page_index, (round(min(w[0] for w in ws), 1), round(min(w[1] for w in ws), 1),
                            round(max(w[2] for w in ws), 1), round(max(w[3] for w in ws), 1))

    def box(self, spans: Iterable[tuple[int, int]]) -> Box | None:
        return self.cite(spans)[1]


_LIGATURES = str.maketrans({"ﬀ": "ff", "ﬁ": "fi", "ﬂ": "fl", "ﬃ": "ffi", "ﬄ": "ffl"})


def reading_text(words: list[tuple]) -> ReadingText:
    """Words in the text layer's order, one space between them; "Oﬀer", printed with one joined letter, spelt out."""
    parts, starts, pos = [], [], 0
    kept = [w for w in words if str(w[4]).strip()]
    for w in kept:
        starts.append(pos)
        parts.append(str(w[4]).translate(_LIGATURES))
        pos += len(parts[-1]) + 1
    return ReadingText(" ".join(parts), starts, kept)


def joined_text(pages: Iterable[TextPage]) -> ReadingText:
    """Several pages read as one text, each word keeping its page."""
    words, at = [], []
    for p in pages:
        kept = [w for w in p.words if str(w[4]).strip()]
        words += kept
        at += [p.page_index] * len(kept)
    rt = reading_text(words)
    return ReadingText(rt.text, rt.starts, rt.words, tuple(at))


# --- value converters ---------------------------------------------------------------------------------------
class Refused(Exception):
    """The printed text is not a value this rule may read (a placeholder, an inconsistent cell): an issue."""


def _number(raw: str) -> Decimal:
    try:
        n = parse_number(raw)
    except NormalisationError as e:
        raise Refused(f"not one number: {raw!r}") from e
    if n.kind == NumberKind.NOT_AVAILABLE or n.value is None:
        raise Refused(f"placeholder printed ({raw!r}): no value yet")
    if n.kind == NumberKind.PERCENT:
        raise Refused(f"a percentage where a number is expected: {raw!r}")
    return n.value


def _date(raw: str) -> date:
    try:
        return parse_date(re.sub(r",(?=\d)", ", ", re.sub(r"\s+", " ", raw)).strip().rstrip(",."))
    except NormalisationError as e:
        raise Refused(str(e)) from e


def _day(raw: str) -> date | None:
    """The date, or None where there is no such day: "59 February 2023" is a page number run into a month (Sanstar)."""
    try:
        return parse_date(raw)
    except NormalisationError:
        return None


def _name(raw: str) -> str:
    """A name printed in capitals on the cover is stored in title case ("TONBO IMAGING INDIA LIMITED" ->
    "Tonbo Imaging India Limited"); the raw text keeps the capitals."""
    raw = re.sub(r"\s+", " ", raw).strip()
    raw = re.sub(r"^[^()]*\)\s+(?=\S)", "", raw)             # "view the RHP) VRAJ IRON AND STEEL LIMITED": a bracket's end
    if len(raw.split()) > 12:
        raise Refused(f"not a company name: {raw[:120]!r}")
    if raw != raw.upper():
        return raw
    small = {"of", "and", "the", "for", "in"}
    words = raw.lower().split(" ")
    return " ".join(w if i and w in small else w[:1].upper() + w[1:] for i, w in enumerate(words))


def _without_alias(name: str) -> str:
    """The name after its own initials: "the Issuer / KBL" ends the first column of the definitions and "Krishna
    Buildspace Limited, a public limited company" opens the second. "BLS Polymers Limited" keeps its first word."""
    first, *rest = name.split()
    initials = {"".join(w[0] for w in rest if w[0].isupper()), "".join(w[0] for w in rest).upper()}      # SHML, SHOML
    again = rest and first.casefold() == rest[0].casefold()      # "AIL / Ardee", then "Ardee Industries Limited"
    return " ".join(rest) if len(rest) > 1 and (first in initials or again) else name


_EXCHANGES = [(re.compile(r"\bBSE\b|Bombay Stock Exchange", re.I), "BSE"),
              (re.compile(r"\bNSE\b|National Stock Exchange of India", re.I), "NSE")]


def _exchanges(raw: str) -> list[str]:
    hits = sorted((m.start(), name) for pattern, name in _EXCHANGES for m in pattern.finditer(raw))
    out: list[str] = []
    for _, name in hits:
        if name not in out:
            out.append(name)
    if not out:
        raise Refused(f"no stock exchange named in {raw!r}")
    return out


_FORMER = re.compile(r"\(\s*(?:formerly|erstwhile|previously|earlier|(?:as\s+)?(?:a\s+|the\s+)?successor)\b"
                     r"[^()]*(?:\([^()]*\)[^()]*)*\)", re.I)


_REGISTERED_AS = re.compile(r"\bIN[MR]\s?\d{6,}")                      # a SEBI registration number run into the next name


def companies(raw: str) -> list[tuple[int, int]]:
    """Spans of the company names in the text, in printed order; a former name ("(formerly known as ...)") is not
    one. A name left with nothing before its suffix ("India Private Limited") is the tail of a wrapped one: refused."""
    text = _REGISTERED_AS.sub(lambda m: " " * len(m.group()), _FORMER.sub(lambda m: " " * len(m.group()), raw))
    spans = [m.span() for m in re.finditer(rf"{COMPANY}|{_BANK}", text)]
    for a, b in spans:
        core = [w for w in re.sub(r"[().,]", " ", text[a:b]).split()
                if w.casefold() not in {"private", "limited", "ltd", "india", "the"}]
        if not core:
            raise Refused(f"a company name printed in pieces: {raw[a:b]!r}")
    return spans


def _company_names(raw: str) -> list[str]:
    out: list[str] = []
    for a, b in companies(raw):
        name = re.sub(r"\s+", " ", raw[a:b]).strip()
        if name not in out:
            out.append(name)
    if not out:
        raise Refused(f"no company name in {raw!r}")
    return out


_CIN_FIRST = re.compile(r"^(?:[LU]\d{5}[A-Z]{2}\d{4}[A-Z]{3}\d{6}\s+)")
_TITLE_NEXT = re.compile(r"\s*(?:\(Formerly[^()]*\)\s*)?(?:DRAFT\s+)?(?:RED\s+HERRING\s+)?PROSPECTUS\b", re.I)


def _lead_managers(raw: str) -> list[str]:
    """The names in the cover's table of lead managers. Where the table runs over a page, the next page's own title
    stands inside it ("JARO INSTITUTE ... LIMITED RED HERRING PROSPECTUS"): that name is the issuer's. Each manager has
    an e-mail address: with more addresses than names, a name was not read and the list is not given."""
    out: list[str] = []
    for a, b in companies(raw):
        name = _CIN_FIRST.sub("", re.sub(r"\s+", " ", raw[a:b]).strip())
        name = re.sub(r"^[^()]*\)\s*(?=[A-Z])", "", name)      # "... to view the RHP) JEFFERIES INDIA" (Entero)
        if name not in out and not _TITLE_NEXT.match(raw, b):
            out.append(name)
    if not out:
        raise Refused(f"no company name in {raw!r}")
    if raw.count("@") > len(out):
        raise Refused(f"{raw.count('@')} e-mail addresses but {len(out)} names: a lead manager's name was not read")
    return out


# --- rules --------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Output:
    field_name: str
    group: str                                  # the group holding the printed value
    convert: Callable[[str], Any]
    cite: tuple[str, ...] = ()                  # groups whose words are the citation box (default: group)
    base_unit: str | None = None
    unit: Callable[[re.Match], str | None] | None = None


@dataclass(frozen=True)
class Rule:
    name: str
    doc_types: frozenset
    sections: frozenset | None                  # None: any section
    pattern: re.Pattern
    outputs: tuple[Output, ...]
    every_match: bool = False                   # default: the first match in the document
    check: Callable[[re.Match], str | None] | None = None   # a reason to refuse the whole match
    if_missing: bool = False                    # a looser wording, tried only for fields no rule has read yet
    in_a_row: bool = False                      # a table's rows: a value above the words that name it is another row's


_REGISTRAR_HOUSE = re.compile(
    r"\b(?:(?:Link)?Intime|K\s?Fin|Bigshare|Cameo|Skyline|Purva|Maashitla|Registry|Registrars?|Share\s?registry|"
    r"Computershare|Share\s+Transfer|Beetal)\b",
    re.I,
)


def _managers_then_registrar(raw: str) -> list[str]:
    """The managers of a list that ends with the registrar. Refused where its last name is not a registrar's."""
    names = _company_names(raw)
    if len(names) < 2 or not _REGISTRAR_HOUSE.search(names[-1]) or any(_REGISTRAR_HOUSE.search(n) for n in names[:-1]):
        raise Refused(f"no lead managers followed by a registrar in {raw[:80]!r}")
    return names[:-1]


def _rx(pattern: str, flags: int = 0) -> re.Pattern:
    return re.compile(pattern, flags | re.S)


def _issue_type(raw: str) -> str:
    low = re.sub(r"\s+", " ", raw).lower()
    if "fresh" in low and re.search(r"offer (?:for|of) sale", low):
        return "both"
    return "fresh" if "fresh" in low or low == "issue" else "ofs"


def _rupee(m: re.Match) -> str | None:
    return "₹"


_OCR_RUPEE = r"[$%#](?=\s?\d)"                  # the rupee sign as OCR of a scanned ad reads it


def _ocr_amount(raw: str) -> Decimal:
    """An amount whose rupee sign OCR read as "$", "%" or "#" ("$65"): the glyph dropped, then parsed."""
    return _number(re.sub(r"^\s*[$%#]\s?", "", raw))


# An amount in an ad's large type: many set the rupee sign in a font of its own, and the text layer then gives it after the
# line ("PRICE BAND: 599 TO 629 PER EQUITY SHARE OF FACE VALUE OF 1 EACH. ` ` `"). "₹ 21/-" is the other form.
_AD_AMOUNT = rf"(?:{_RUPEE}|{_OCR_RUPEE})?\s?\d[\d,]*(?:\.\d+)?"
_PER_SHARE = r"(?:\s?/-)?\s+PER\s+EQUITY\s+SHARE"


def _impossible_band(m: re.Match) -> str | None:
    """SEBI ICDR Reg 29: the cap price is at most 120% of the floor price. Anything else is a misread figure."""
    lower, upper = _ocr_amount(m.group("lower")), _ocr_amount(m.group("upper"))
    if lower <= upper <= lower * Decimal("1.2"):
        return None
    return (f"ad.price_band: {lower} to {upper} can't be a price band: the cap price is at least the floor price and at "
            "most 120% of it")


def _split_of_all(m: re.Match) -> str | None:
    total = sum(_pct_cell(m.group(g)) for g in ("qib", "nib", "retail"))
    return None if total == 1 else f"ad: the three category shares add up to {total * 100:f}%, not 100%"


# "THE PRICE TO EARNINGS (P/E RATIO) | RATIO (“P/E”) | (“P/E”) RATIO BASED ON DILUTED EPS FOR FISCAL 2026 [FOR THE COMPANY] AT THE
# UPPER END [OF THE PRICE BAND [(I.E. CAP PRICE)]] IS [AS HIGH AS] 78.83 [TIMES]", then the lower end; Jio prints the lower first.
_PE_OF = (r"PRICE\s+TO\s+EARNINGS?\s+(?:RATIO\s+)?(?:\(\s?[“\"]?P\s?/\s?E[”\"]?(?:\s+RATIO)?\s?\)\s+)?(?:RATIO\s+)?"
          r"BASED\s+ON\s+DILUTED\s+"
          r"(?:EPS|EARNINGS\s+PER\s+(?:EQUITY\s+)?SHARE(?:\s+\(\s?[“\"]?EPS[”\"]?\s?\))?)\s+FOR\s+(?:THE\s+)?(?:FISCAL|FINANCIAL)(?:\s+YEAR)?"
          r"(?:\s+ENDED)?(?:\s+MARCH\s+31,?)?\s+\d{4}\s+(?:FOR\s+(?:THE|OUR)\s+COMPANY\s+)?AT\s+THE\s+")


def _pe_end(end: str) -> str:
    words, price = ("(?:UPPER|HIGHER)", "CAP") if end == "upper" else ("LOWER", "FLOOR")
    return (rf"(?:{words}\s+END(?:\s+OF\s+THE\s+PRICE\s+BAND)?(?:\s+\(\s?I\.E\.?,?\s+{price}\s+PRICE\s?\))?"
            rf"|{price}\s+PRICE)\s+IS\s+(?:AS\s+HIGH\s+AS\s+)?(?P<{end}>\d[\d,]*(?:\.\d+)?)(?![\d.]*\d)(?:\s+TIMES)?")


_AND_AT = r",?\s+AND\s+(?:AT\s+THE\s+)?"
_EXCHANGE = (r"(?:BSE|NSE|BOMBAY\s+STOCK\s+EXCHANGE|NATIONAL\s+STOCK\s+EXCHANGE(?:\s+OF\s+INDIA)?)(?:\s+(?:LIMITED|LTD\.?))?"
             r"(?:\s*\(\s?[“\"]?(?:BSE|NSE)?[”\"]?[^)]{0,60}\))?")
_EXCHANGES_NAMED = rf"(?:THE\s+)?(?P<ex>{_EXCHANGE}(?:(?:\s+(?:AND|&)|\s?[,/])\s*(?:THE\s+)?{_EXCHANGE})?)"


_HONORIFIC = re.compile(r"^(?:Mr|Mrs|Ms|Smt|Shri|Sri|Kum|Dr|Prof)\.?\s+(?=[A-Z])", re.I)
_AND = re.compile(r"\s+and\s+", re.I)
_CORPORATE = re.compile(r"\b(?:Limited|Ltd|LLP|Trust|Corporation|Inc)\b\.?$", re.I)
# What follows the "and" inside a company's name ("Vandana Rubber and Chemicals Private Limited"), never a name alone.
_NAME_TAIL = re.compile(r"(?:(?:Allied|General|Special|Chemicals?|Industries|Sons|Co|Company|Finance|Investments?|Holdings?|"
                        r"Exports?|Trad(?:ing|ers)|Enterprises|Products|Services|Textiles|Engineering|Properties|Developers|Steels?|"
                        r"Metals?|Plastics|Associates|Brothers|Consultants|Leasing|Estates?|Infrastructure|Jewellery|Mills)\s+)+"
                        r"(?:\(?India\)?\s+)?(?:Private\s+|Pvt\.?\s+|Pte\.?\s+)?(?:Limited|Ltd\.?|LLP)"
                        r"|(?:Sons|Brothers|Co)\s+\(?(?:HUF|Family\s+Trust)\)?", re.I)      # "Ramneek Sehgal and Sons HUF"
# "President of India, acting through the Ministry of Coal, Government of India": one promoter.
_STATE = re.compile(r"\b(?:President|Governor)\s+of\s+[A-Za-z ]{4,30}?\s*,?\s*\(?acting\s+through\s+[^()]{4,120}?,\s*"
                    r"Government\s+of\s+(?!and\b)\w+(?:\s+(?!and\b)\w+)?\)?(?=\s*(?:[,.]|and\b|$))", re.I)
_SMALL_WORDS = re.compile(r"(?<=\s)(?:Of|And|The|For|In|Acting|Through)(?=\s)")


def name_list(raw: str) -> list[str]:
    """Names of people and companies in a printed list, "ANKIT KUMAR, ORIENT DEALTRADE PRIVATE LIMITED AND CECILIA
    D’SOUZA": a short name in quotes ("(“RA Co”)") and a title (Mr., Smt.) dropped, names in capitals in title
    case. Only the list's last "and" separates names; one inside a company's name stays in it."""
    text = " ".join(re.sub(r"\((?:[^()“”\"]{0,40})[“\"][^()]*\)", " ", raw).split())
    joint = " AND " if text == text.upper() else " and "
    text = _STATE.sub(lambda m: _AND.sub("\x01", m.group().replace(",", "\x00")), text)
    segments, names = re.split(r"\s*,\s*", text.strip(" ,")), []
    if (two := re.fullmatch(r"(\S+(?: \S+)+) & (\S+(?: \S+)+)", segments[-1])) and not re.search(
            r"\b(?:Limited|Ltd|LLP|Trust|Corporation|Inc|HUF|Sons|Brothers)\b", segments[-1], re.I):
        segments[-1:] = two.groups()                       # "MANIHSA SHAZAD RUSTOMJI & ROHAN SHAZAD RUSTOMJI": two people
    for k, seg in enumerate(segments):
        parts: list[str] = []
        for part in _AND.split(re.sub(r"^and\s+", "", seg, flags=re.I)):
            if parts and _NAME_TAIL.fullmatch(part):
                parts[-1] += joint + part
            else:
                parts.append(part)
        ended = k < len(segments) - 1 or re.match(r"and\s", seg, re.I)       # no list "and" is left for this part
        if len(parts) > 1 and _CORPORATE.search(parts[-1]):
            if ended:
                parts = [joint.join(parts)]
            elif len(parts) > 2:
                parts = [parts[0], joint.join(parts[1:])]
        elif len(parts) > 2 and not ended and _CORPORATE.search(parts[-2]) and not any(map(_CORPORATE.search, parts[:-2])):
            parts = [joint.join(parts[:-1]), parts[-1]]     # "GLOBAL SHIPPING AND LEISURE LIMITED AND RAJESH HOTWANI"
        names += parts
    names = [_HONORIFIC.sub("", n.replace("\x00", ",").replace("\x01", joint).strip(" .;:*#^†‡")) for n in names]
    capitals = re.sub(r"\bS\.p\.A\b", "S.P.A", text) == text.upper()

    def initials(n: str) -> bool:                          # "IPEF II" in a list printed in ordinary letters
        return not capitals and all(len(w) <= 4 for w in n.split())

    def spelt(n: str) -> str:                              # "KEMPINC LLP" -> "Kempinc LLP"
        return re.sub(r"\bLl[pc]\b", lambda m: m.group().upper(), _SMALL_WORDS.sub(lambda m: m.group().lower(), n.title()))

    return [spelt(n) if n == n.upper() and not initials(n) else n for n in names if n]


# "the Individual Promoters, i.e., A, B and Corporate Promoter, i.e., C": what they are is no part of a name (Krystal)
_KIND_OF_PROMOTER = re.compile(r"\b(?:the\s+|our\s+)?(?:individual|corporate)\s+promoters?\b\s*,?\s*"
                               r"(?:i\.?\s?e\b\.?|namely|being)?\s*[,:]?\s*", re.I)


def _promoters(raw: str) -> list[str]:
    names = name_list(_KIND_OF_PROMOTER.sub("", raw))
    if not names or any(len(n) > 90 or len(n.split()) > 12 for n in names):
        raise Refused(f"not a list of names: {raw[:120]!r}")
    return names


_COMPANY_FORMS = frozenset("PRIVATE PVT LIMITED LTD PTE LLP LLC INC PLC N V B S A AG SE GMBH CO".split())


def _short_for(short: str, full: str) -> bool:
    """Whether a defined short name stands for a full one: each of its words is a word of the full name or the initials
    of the next few, "BVP Trust" for "Bessemer Venture Partners Trust", "HPL" for "Healthcare Parent Limited"."""
    words, rest = [w for w in re.findall(r"[A-Za-z0-9]+", full.upper()) if w not in ("OF", "AND", "THE")], short.upper().split()
    if short.casefold() == full.casefold():
        return True
    for w in rest:
        if words and words[0] == w:
            words = words[1:]
        elif len(w) > 1 and "".join(x[0] for x in words[:len(w)]) == w:
            words = words[len(w):]
        else:
            return False
    return bool(rest) and set(words) <= _COMPANY_FORMS    # "OCE" for "ORIX Corporation Europe N.V."


def _promoters_by_short_name(out: TextResult) -> None:
    """The definitions may list the promoters by their defined short names ("BVP Trust, ..., HPL, IPEF II and IGOF",
    Nephrocare), which name the same people as the cover: the second reading is given in the cover's words."""
    cover = next((c for c in out.candidates if c.rule in ("cover.promoters", "cover.promoters_are")), None)
    for k, c in enumerate(out.candidates):
        if cover and c.rule == "definitions.promoters" and c.value != cover.value and len(c.value) == len(cover.value):
            full = [next((f for f in cover.value if _short_for(s, f)), None) for s in c.value]
            if all(full) and len(set(full)) == len(full):
                out.candidates[k] = replace(c, value=list(cover.value), notes=(*c.notes, "listed by their defined short names"))


def _address(raw: str) -> str:
    """An address as printed on one line; an Indian PIN printed in two groups ("560 034") joined."""
    text = re.sub(r"\b(\d{3})\s(\d{3})\b", r"\1\2", " ".join(raw.split())).strip(" ,")
    if len(re.findall(r"(?<!\d)\d{6}(?!\d)", text)) > 1:
        raise Refused(f"two addresses run together: {text!r}")
    return text


def _pct_cell(raw: str) -> Decimal:
    """A percentage printed in a column headed "%" (no sign in the cell): 18.57 -> 0.1857."""
    return _number(raw).scaleb(-2)


def _count(raw: str) -> Decimal:
    """A share count, also where a narrow cell broke it over two lines ("1,298,109,44 5"): joined only when the
    whole is a properly grouped number, so two figures side by side are never run together."""
    text = re.sub(r"[*^#]+|\(\d\)", "", raw).strip()
    joined = re.sub(r"\s+", "", text)
    if joined != text and not re.fullmatch(r"\d{1,3}(?:,\d{2,3})*,\d{3}", joined):
        raise Refused(f"not one number: {raw!r}")
    return _number(joined)


def _same_shares_check(m: re.Match) -> str | None:
    held, total = (re.sub(r"[\s,*^#]", "", m.group(g)) for g in ("held", "total"))
    return None if held == total else (f"fully paid-up shares (IV) {m.group('held')} differs from total shares "
                                      f"held (VII) {m.group('total')}")


def _on(group: str) -> str:
    """The date printed after a calendar label, past its footnote marks and weekday."""
    return rf"{_MARKS}\s*:?\s*{_WEEKDAY}(?P<{group}>{DATE})"


# The issuer's name in capitals before its CIN; the words of the cover's preamble ("100% BOOK BUILT OFFER") end it.
_CAPS_NAME = (r"(?:(?!(?:OFFER|ISSUE|PROSPECTUS|DATED|BUILT|BOOK)\b)[A-Z0-9(&][A-Z0-9&.,'’()/-]*\s+)*?")
_CIN = r"(?P<cin>[LU]\d{5}[A-Z]{2}\d{4}[A-Z]{3}\d{6})\b"
_CIN_LABEL = r"(?i:CORPORATE\s+IDENTI(?:TY|FICATION)\s+NUMBER|CIN)(?i:\s*\(?\s*CIN\s*\)?)?\s*:?\s*"
_FORMER_NAME = r"(?:\((?i:formerly|erstwhile|previously|earlier)\b[^()]*(?:\([^()]*\)[^()]*)*\)\s*)?"
_CO = rf"(?:{COMPANY}|{_BANK})(?:\s*\((?i:formerly|erstwhile|previously|earlier)\b[^()]*(?:\([^()]*\)[^()]*)*\))?"
_CALLED = r"(?:\s*\(\s?[“\"‘'][^()]{1,80}\))?"                   # the short name defined for it: (“CCPL” or “Cumulative”)
# "Contact Person | E-mail and Telephone": the last headings of the cover's lead manager and registrar tables.
_REACH = r"(?:E-?\s?MAIL|TELEPHONE|TEL\.?)(?:\s+(?:ID|NO\.?|NUMBER))?"
_CONTACT = rf"CONTACT(?:\s+PERSONS?(?:\s?\(S\))?)?\s+{_REACH}(?:\s*(?:AND|&|/)?\s*{_REACH})?"
_REGISTRAR_TITLE = rf"(?:DETAILS\s+OF\s+(?:THE\s+)?)?REGISTRAR\s+TO\s+THE\s+{_OFFER}"

_GROUPED = r"\d{1,3}(?:,\d{2,3})*,\d{3}(?![\d,])"   # a count printed whole: "35,880,560"
_SPLIT = r"\d[\d,]*(?:\s[\d,]+){0,3}(?<=\d)"       # a count a narrow cell may break: "1,298,109,44 5", "19,28 0, 000"
# An address in a sentence: up to its PIN and, if printed, the state and "India" after it.
_INDIAN_STATE = (r"(?:Andhra\s+Pradesh|Arunachal\s+Pradesh|Assam|Bihar|Chhattisgarh|Delhi|Goa|Gujarat|Haryana|Himachal\s+Pradesh"
                 r"|Jharkhand|Karnataka|Kerala|Madhya\s+Pradesh|Maharashtra|Manipur|Meghalaya|Mizoram|Nagaland|Odisha|Punjab|Rajasthan|Sikkim"
                 r"|Tamil\s?nadu|Telangana|Tripura|Uttar\s+Pradesh|Uttarakhand|West\s+Bengal)\b")
_ADDRESS = (r"(?P<office>(?=[\w#])[^“”;]{10,260}?(?<!\d)\d{3}\s?\d{3}(?!\d)"
            r"(?:\s*[,-]?\s*(?:[A-Z(][\w().&-]*[\s,]+){0,6}?India\b|\s*,?\s*" + _INDIAN_STATE + r")?)(?=\s*[.,“]|\s+[A-Z]|$)")

RULES: tuple[Rule, ...] = (
    Rule("cover.name_cin", _OFFER_DOCS, _COVER,
         _rx(rf"(?<![\w])(?P<name>(?=[A-Z]){_CAPS_NAME}(?:LIMITED|LTD\.?))\s+{_FORMER_NAME}(?:\d{{1,3}}\s+)?{_CIN_LABEL}{_CIN}"),
         (Output("issuer.legal_name", "name", _name), Output("issuer.cin", "cin", str))),
    # The name in sentence case, after the cover's "100% Book Built Offer".
    Rule("cover.name_cin_mixed", _OFFER_DOCS, _COVER,
         _rx(rf"(?i:(?:BOOK\s+BUILT|FIXED\s+PRICE)\s+{_OFFER})\s+(?P<name>[A-Z][^:]{{2,110}}?\s+(?:Limited|LIMITED|Ltd\.?))\s+"
             rf"{_FORMER_NAME}{_CIN_LABEL}{_CIN}"),
         (Output("issuer.legal_name", "name", _name), Output("issuer.cin", "cin", str)), if_missing=True),
    Rule("cover.cin", _OFFER_DOCS, _COVER, _rx(rf"{_CIN_LABEL}{_CIN}"),
         (Output("issuer.cin", "cin", str),), if_missing=True),
    # The offer's dates: "ANCHOR INVESTOR BID/ OFFER PERIOD OPENS AND CLOSES ON* ...", "BID/ISSUE CLOSES ON** ...";
    # the anchor date is not always printed.
    Rule("cover.calendar", _OFFER_DOCS | _AD, None,
         _rx(rf"(?:ANCHOR\s+(?:INVESTOR|PORTION)(?:\s+BID(?:DING)?)?(?:\s?/)?(?:\s?{_OFFER})?(?:\s+(?:DATE|PERIOD))?"
             rf"(?:\s+OPENS?\s?(?:AND|&|/)\s?CLOSES?)?(?:\s+ON)?{_on('anchor')}.{{0,60}}?)?"
             rf"BID\s?/\s?{_OFFER}\s+(?:PERIOD\s+)?OPENS\s+ON{_on('open')}.{{0,60}}?"
             rf"BID\s?/\s?{_OFFER}\s+(?:PERIOD\s+)?CLOSES\s+ON{_on('close')}", re.I),
         (Output("issue.anchor_date", "anchor", _date), Output("issue.bid_open", "open", _date),
          Output("issue.bid_close", "close", _date))),
    # The anchor date by itself, where one of the other two is broken by the page ("DECEMB ER 12, 2025", Park Medi).
    Rule("ad.anchor_date", _AD, None,                     # its line read after the other two (Azad Engineering)
         _rx(rf"ANCHOR\s+INVESTOR\s+BID(?:DING)?(?:\s?/)?(?:\s?{_OFFER})?\s+(?:DATE|PERIOD)(?:\s+ON)?{_on('anchor')}", re.I),
         (Output("issue.anchor_date", "anchor", _date),), if_missing=True),
    Rule("cover.anchor_date", _OFFER_DOCS, _COVER,
         _rx(rf"ANCHOR\s+INVESTOR\s+BID(?:DING)?(?:\s?/)?(?:\s?{_OFFER})?\s+(?:DATE|PERIOD)(?:\s+ON)?{_on('anchor')}", re.I),
         (Output("issue.anchor_date", "anchor", _date),), if_missing=True),
    # ... or misprinted ("JANAURY 3, 2025", Standard Glass), and named again in the note below the timetable.
    Rule("cover.anchor_note", _OFFER_DOCS, _COVER,
         _rx(rf"ANCHOR\s+INVESTOR\s+BID\s?/\s?{_OFFER}\s+(?:DATE|PERIOD)\s+(?:shall|will)\s+be\s+one\s+Working\s+Day\s+prior\s+to\s+the\s+"
             rf"BID\s?/\s?{_OFFER}\s+OPENING\s+DATE,?\s+(?:i\.\s?e\.,?|being|that\s+is,?){_on('anchor')}", re.I),
         (Output("issue.anchor_date", "anchor", _date),), if_missing=True),
    # The definitions' own dates and names, a second reading of the cover's: "... shall start accepting Bids, being
    # Tuesday, December 22, 2026", "The book running lead managers to the Issue, namely, ...".
    Rule("definitions.bid_open", _OFFER_DOCS, _DEFINITIONS,
         _rx(rf"BID\s?/\s?{_OFFER}\s+OPENING\s+DATE”?.{{0,260}}?START\s+ACCEPTING\s+BIDS,?\s+(?:BEING|I\.E\.,?|NAMELY,?)"
             rf"\s+{_WEEKDAY}(?P<open>{DATE})", re.I),
         (Output("issue.bid_open", "open", _date),)),
    Rule("definitions.bid_close", _OFFER_DOCS, _DEFINITIONS,
         _rx(rf"BID\s?/\s?{_OFFER}\s+CLOSING\s+DATE”?.{{0,260}}?NOT\s+ACCEPT\s+ANY\s+BIDS,?\s+(?:BEING|I\.E\.,?|NAMELY,?)"
             rf"\s+{_WEEKDAY}(?P<close>{DATE})", re.I),
         (Output("issue.bid_close", "close", _date),)),
    Rule("definitions.brlms", _OFFER_DOCS, _DEFINITIONS,
         _rx(rf"(?i:BOOK\s+RUNNING\s+LEAD\s+MANAGERS?\s+TO\s+THE\s+{_OFFER}(?:\s+IN\s+THIS\s+CASE)?,?\s+(?:BEING|NAMELY|IS|ARE)"
             rf"[,:]?)\s+(?P<brlms>{_CO}{_CALLED}{_MARKS}(?:\s*,\s*(?:and\s+)?{_CO}{_CALLED}{_MARKS})*"
             rf"(?:\s+and,?\s+{_CO})?)(?!{_CALLED}{_MARKS}\s*,?\s+and,?\s+[A-Z]|{_CALLED}{_MARKS}\s*,\s+[A-Z])"),
         (Output("issue.brlms", "brlms", _company_names, cite=("names",)),)),
    Rule("definitions.registrar", _OFFER_DOCS, _DEFINITIONS,
         _rx(rf"(?i:REGISTRAR\s+TO\s+THE\s+{_OFFER})”?(?:\s*(?:/|or|,)\s*“?Registrar”?)?\s+(?:(?i:THE\s+REGISTRAR\s+TO\s+THE\s+"
             rf"{_OFFER}),?\s+)?(?:(?:being|namely|is)[,:]?\s+)?(?!(?i:(?:peer\s+reviewed\s+)?(?:statutory\s+)?auditors?\b))"
             rf"(?P<registrar>{COMPANY})(?=\s*(?:\(|\.|“|$|[A-Z]))"),
         (Output("issue.registrar", "registrar", lambda s: _company_names(s)[0]),)),
    Rule("definitions.promoters", _OFFER_DOCS, _DEFINITIONS,
         _rx(r"(?<![Ii]ndividual )(?<![Cc]orporate )(?:“?(?:[Oo]ur\s+)?Promoters?(?:\s?\(s\))?”?\s+(?:(?:The|Our)\s+)?|\bThe\s+)"
             r"[Pp]romoters?\s+of\s+(?:our|the)\s+[Cc]ompany,?\s+(?:being|namely|are|is)[,:]?\s+"
             r"(?:the\s+Individual\s+Promoters,\s+i\.e\.,?\s+)?(?P<names>[A-Z][^:;]{4,700}?)"
             rf"(?={_SENTENCE_END}|\.?\s+For\s+(?:further\s+)?details|\s+“?Promoters?’?\s+(?:Group|Selling|Directors?)"
             r"|,?\s+as\s+(?:per\s+the\s+definition|described|disclosed|detailed|set\s+out|identified|mentioned|stated)\b)"),
         (Output("issuer.promoters", "names", _promoters),)),
    # The Net Offer's category split (SEBI ICDR Reg 6): the ad's banner "QIB PORTION: NOT MORE THAN 50% OF THE NET
    # OFFER | NON-INSTITUTIONAL PORTION: NOT LESS THAN 15% ... | RETAIL PORTION: NOT LESS THAN 35% ..." and the
    # RHP's own sentences ("not more than 50% of the Net Offer shall be available for allocation ... to Qualified
    # Institutional Buyers"; Tonbo PDF page 2). Stored as ratios.
    Rule("ad.reservation", _AD, None,
         _rx(rf"QIB\s+PORTION\s*:?\s*{_LIMIT}\s+(?P<qib>\d{{1,2}}(?:\.\d+)?)\s?%\s+{_OF_OFFER}\s*[|•]?\s*"
             rf"NON-INSTITUTIONAL\s+PORTION\s*:?\s*{_LIMIT}\s+(?P<nib>\d{{1,2}}(?:\.\d+)?)\s?%\s+{_OF_OFFER}\s*[|•]?\s*"
             rf"RETAIL\s+PORTION\s*:?\s*{_LIMIT}\s+(?P<retail>\d{{1,2}}(?:\.\d+)?)\s?%\s+{_OF_OFFER}", re.I),
         (Output("issue.qib_pct", "qib", _pct_cell, base_unit="ratio"),
          Output("issue.nib_pct", "nib", _pct_cell, base_unit="ratio"),
          Output("issue.retail_pct", "retail", _pct_cell, base_unit="ratio")), check=_split_of_all),
    # An SME issue's ad: "QIB PORTION NOT MORE THAN 11,83,000 EQUITY SHARES I.E. 49.81% OF THE NET ISSUE | INDIVIDUAL INVESTORS
    # PORTION ... 35.03% ... | NON-INSTITUTIONAL PORTION ... 15.16% ...". Its individual investors are not the Mainboard's retail
    # category (they bid for two lots or more), so that share only proves the sum.
    Rule("ad.allocation", _AD, None,
         _rx(rf"QIB\s+PORTION\s*:?\s*{_LIMIT}\s+{_SHARES_IE}(?P<qib>\d{{1,2}}(?:\.\d+)?)\s?%\s+{_OF_OFFER}\s+INDIVIDUAL\s+(?:INVESTORS?\s+)?"
             rf"PORTION\s*:?\s*{_LIMIT}\s+{_SHARES_IE}(?P<retail>\d{{1,2}}(?:\.\d+)?)\s?%\s+{_OF_OFFER}\s+NON-INSTITUTIONAL\s+"
             rf"PORTION\s*:?\s*{_LIMIT}\s+{_SHARES_IE}(?P<nib>\d{{1,2}}(?:\.\d+)?)\s?%\s+{_OF_OFFER}", re.I),
         (Output("issue.qib_pct", "qib", _pct_cell, base_unit="ratio"),
          Output("issue.nib_pct", "nib", _pct_cell, base_unit="ratio")), if_missing=True, check=_split_of_all),
    # NSE's issue information page: "Symbol TONBO Issue Period 15-Oct-2026 to 19-Oct-2026".
    Rule("nse.symbol", frozenset({DocumentType.OFFICIAL_FILING}), None,
         _rx(r"\bSymbol\s*:?\s*(?P<sym>[A-Z][A-Z0-9&-]{1,19})\s+Issue\s+Period\b"),
         (Output("issuer.nse_symbol", "sym", str),)),
    Rule("timetable", _OFFER_DOCS | _AD, None,
         _rx(rf"Initiation\s+of\s+refunds.{{0,160}}?(?:On\s+or\s+(?:about|around|before),?\s+)?{_WEEKDAY}(?P<refund>{DATE}).{{0,400}}?"
             rf"(?P<listing_row>Commencement)\s+of\s+trading\s+of\s+(?:the\s+)?Equity\s+Shares.{{0,60}}?on\s+the\s+Stock"
             rf"\s+Exchanges?\s+(?:On\s+or\s+(?:about|around|before),?\s+)?{_WEEKDAY}(?P<listing>{DATE})", re.I),
         (Output("issue.refund_date", "refund", _date), Output("issue.listing_date", "listing", _date)), in_a_row=True),
    # The same rows where the timetable runs over a page or prints others between them.
    Rule("timetable.refund", _OFFER_DOCS | _AD, None,
         _rx(rf"(?:Initiation\s+of\s+(?:Allotment\s?/\s?)?Refunds?|Unblocking\s+of\s+funds)\b[^.]{{0,160}}?"
             rf"(?:(?:On\s+or\s+(?:about|around|before),?\s+{_WEEKDAY}|{_ON_A})(?P<refund>{DATE})"
             rf"|(?P<refund_bare>{DATE})(?=\s+Credit\s+of\s+(?:the\s+)?Equity\s+Shares))", re.I),
         (Output("issue.refund_date", "refund", _date), Output("issue.refund_date", "refund_bare", _date)),
         if_missing=True, in_a_row=True),
    Rule("timetable.listing", _OFFER_DOCS | _AD, None,
         _rx(rf"Commencement\s+of\s+trading(?:\s+of\s+(?:the\s+)?Equity\s+Shares(?:[^.]{{0,60}}?on\s+(?:the(?:\s+Stock\s+Exchanges?)?|BSE|NSE))?)?"
             rf"(?:\s?\(?T\s?\+\s?\d\)?)?{_MARKS}\s+"
             rf"(?:On\s+or\s+(?:about|around|before),?\s+{_WEEKDAY}|{_ON_A}|(?<=\bExchange\s)|(?<=\bExchanges\s))"
             rf"(?P<listing>{DATE})", re.I),
         (Output("issue.listing_date", "listing", _date),), if_missing=True, in_a_row=True),
    # The cover's header row "REGISTERED OFFICE | CORPORATE OFFICE | CONTACT PERSON | TELEPHONE AND E-MAIL |
    # WEBSITE" followed by the cells in that order: the first address, up to its "India" and the PIN that may follow it
    # ("Jharkhand, India – 834008"), is the registered office.
    Rule("cover.registered_office", _OFFER_DOCS, _COVER,
         _rx(rf"{_spaced('REGISTERED')}\s+(?:(?:AND|&)\s+CORPORATE\s+)?OFFICE\s+(?:CORPORATE\s+OFFICE\s+)?CONTACT\s+PERSON"
             r".{0,60}?WEBSITE\s+(?P<office>[^:]{10,300}?,?\s*India\b(?:\s*,?\s*[–—-]?\s*[1-9]\d{2}\s?\d{3}(?!\d))?)"),
         (Output("issuer.registered_office", "office", _address),)),
    # ... or up to its PIN and the state after it, where "India" is not printed ("Mumbai – 400093, Maharashtra. Not
    # Applicable", Platinum; "Maharashtra – 412-109 Niharika ...", Patil).
    Rule("cover.registered_office_pin", _OFFER_DOCS, _COVER,
         _rx(rf"{_spaced('REGISTERED')}\s+(?:(?:AND|&)\s+CORPORATE\s+)?OFFICE\s+(?:CORPORATE\s+OFFICE\s+)?CONTACT\s+PERSON"
             r".{0,60}?WEBSITE\s+(?P<office>[^:]{10,260}?[–—-]\s*[1-9]\d{2}[\s-]?\d{3}(?!\d)"
             rf"(?:\s*,?\s*{_INDIAN_STATE})?)(?=\s*\.|\s+[A-Z])"),
         (Output("issuer.registered_office", "office", _address),), if_missing=True),
    # "The face value of the Equity Shares is ₹10", where the table of the offer does not say it (BMW Ventures): tried
    # page by page after the cover's own rules, so only then.
    Rule("cover.face_value", _OFFER_DOCS, _AFTER_THE_REST,
         _rx(rf"\bface\s+value\s+of\s+(?:the|our)\s+Equity\s+Shares\s+is\s+(?P<fv>{_RUPEE}\s?\d+(?:\.\d+)?)(?![\d,])", re.I),
         (Output("issue.face_value", "fv", _number, base_unit="INR_per_share", unit=_rupee),), if_missing=True),
    # Where the cover prints neither in a form read above, the definitions do: "“Our Company” ... “the Issuer” BLS
    # Polymers Limited, a company incorporated under ...", "The registered office of our Company, situated at ...".
    Rule("definitions.company", _OFFER_DOCS, _DEFINITIONS,
         _rx(rf"(?i:\b(?:our\s+company|the\s+company|issuer)\b).{{0,200}}?(?P<name>(?!(?:(?:The\s+)?(?:Issuer|Company)|Description|Term)\b)"
             rf"{_ISSUER})\s*,?\s*{_FORMER_NAME},?\s*(?:an?\s+)?(?i:public|private|limited|company)\b[^.“]{{0,120}}?"
             r"\b(?i:incorporated)\b"),
         (Output("issuer.legal_name", "name", lambda s: _name(_without_alias(s))),), if_missing=True),
    Rule("definitions.registered_office", _OFFER_DOCS, _DEFINITIONS,
         _rx(rf"(?i:registered\s+(?:and\s+corporate\s+)?office\s+of\s+(?:our|the)\s+company)\s*,?\s*(?:is\s+)?"
             rf"(?:(?:situated|located)\s+at\s*,?\s*){{0,2}}{_ADDRESS}"),
         (Output("issuer.registered_office", "office", _address),), if_missing=True),
    # The full cover page's own line, an address without "India": "Registered Office: 12, Meera Enclave ..., New Delhi
    # 110 018, Delhi Corporate Office: ..." (Park Medi).
    Rule("cover.registered_office_line", _OFFER_DOCS, _AFTER_THE_REST,
         _rx(rf"(?i:registered\s+(?:(?:and|&)\s+corporate\s+)?office)\s*:\s*{_ADDRESS}"),
         (Output("issuer.registered_office", "office", _address),), if_missing=True),
    Rule("cover.promoters", _OFFER_DOCS, _COVER,
         _rx(r"(?:(?:OUR|THE)\s+)?PROMOTERS?(?:(?:\s+OF\s+(?:OUR|THE)\s+COMPANY)?\s*(?::|\b(?:ARE|IS)\b\s*:?)|\s+OF\s+OUR\s+COMPANY)\s*"
             rf"(?P<names>[A-Z](?:[A-Z0-9 .,’'&()/-]|(?<=S\.)p(?=\.A\b))+?)\s+(?:DETAILS\s+OF\s+(?:THE\s+)?(?:PUBLIC\s+)?{_OFFER}"
             r"|INITIAL\s+PUBLIC\s+OFFER)"),
         (Output("issuer.promoters", "names", _promoters),)),
    # An SME issue's cover prints the names in ordinary letters: "PROMOTERS OF THE COMPANY Manoj Pandurang Patil, ... and
    # Prafulla Pandurang Patil DETAILS OF THE ISSUE".
    Rule("cover.promoters_mixed", _OFFER_DOCS, _COVER,
         _rx(rf"PROMOTERS?\s+OF\s+(?:OUR|THE)\s+COMPANY\s*:?\s*(?P<names>[A-Z][a-z](?:(?!\bDETAILS\s+OF\b)[^:;●]){{3,600}}?)\.?\s+DETAILS\s+OF\s+"
             rf"(?:THE\s+)?(?:PUBLIC\s+)?{_OFFER}\b"),
         (Output("issuer.promoters", "names", _promoters),), if_missing=True),
    # "ACEVECTOR LIMITED (FORMERLY KNOWN AS SNAPDEAL LIMITED), ... AND ROHIT KUMAR BANSAL ARE THE PROMOTERS OF OUR
    # COMPANY", after the website or the company's number (Unicommerce).
    Rule("cover.promoters_are", _OFFER_DOCS, _COVER,
         _rx(r"(?:\bwww\.[\w.-]+|\b[LU]\d{5}[A-Z]{2}\d{4}[A-Z]{3}\d{6})\s+(?P<names>[A-Z][A-Z0-9 .,’'&()/-]+?)\s+(?:ARE|IS)\s+"
             r"THE\s+PROMOTERS?\s+OF\s+(?:OUR|THE)\s+COMPANY\b"),
         (Output("issuer.promoters", "names", _promoters),)),
    # The opening sentence of Objects of the Offer, as printed (an offer for sale: "to achieve the benefits of
    # listing ... and for the Offer for Sale ..."). A fresh issue's objects table is the LLM extractor's.
    Rule("objects.lead", _OFFER_DOCS, frozenset({"Objects of the offer"}),
         _rx(rf"The\s+objects\s+of\s+the\s+(?i:{_OFFER})\s+are\s+to\s+(?P<objects>(?:[^.]|\.(?=\d)){{10,500}}?)\.(?=\s|$)"),
         (Output("issue.objects", "objects", lambda s: " ".join(s.split())),)),
    Rule("cover.listing", _OFFER_DOCS, _COVER,
         _rx(r"proposed\s+to\s+be\s+listed\s+on\s+(?:the\s+)?(?:(?i:STOCK\s+EXCHANGES?),?\s+(?:being|namely|i\.e\.),?\s+)?(?:the\s+)?"
             r"(?P<ex>(?:BSE|NSE|National\s+Stock|Bombay\s+Stock).{0,220}?(?:Limited|Ltd\.?|NSE|BSE))(?=(?:\s*\([^()]*\))*(?:\s*[.;]|\s+in\s+terms\s+of\b|\s+as\s+an?\s)"
             r"|\s*\([^()]{0,200}?Stock\s+Exchanges[’'”\"\s]*\.)"),        # a bracket never closed (Jyoti)
         (Output("issue.listing_exchanges", "ex", _exchanges),)),
    # "... proposed to be listed on the SME Platform of NSE (“NSE Emerge”)": an SME issue is listed on one exchange.
    Rule("cover.sme_listing", _OFFER_DOCS, _COVER,
         _rx(r"proposed\s+to\s+be\s+listed\s+on\s+(?:the\s+)?(?:SME|EMERGE|NSE\s+EMERGE|BSE\s+SME)\s+PLATFORM\s+OF\s+(?:the\s+)?"
             r"(?P<ex>BSE|NSE|National\s+Stock\s+Exchange\s+of\s+India|Bombay\s+Stock\s+Exchange)\b", re.I),
         (Output("issue.listing_exchanges", "ex", _exchanges),), if_missing=True),
    # "... in-principle approvals from BSE Limited (“BSE”) and National Stock Exchange of India Limited (“NSE”, together
    # with BSE, the “Stock Exchanges”) ... are proposed to be listed on the Stock Exchanges" (Glottis).
    Rule("cover.approvals", _OFFER_DOCS, _COVER,
         _rx(r"in[-\s]?principle\W{0,3}\s*approvals?(?:,?\s+(?:both\s+|each\s+)?dated\s+[^.]{5,60}?)?\s+from\s+(?:each\s+of\s+)?(?:the\s+)?(?P<ex>(?:BSE|NSE|National\s+Stock|Bombay\s+Stock)[^.]{0,200}?)"
             r"\s+for\s+(?:the\s+)?listing\b", re.I),
         (Output("issue.listing_exchanges", "ex", _exchanges),), if_missing=True),
    Rule("ad.listing", _AD, None,
         _rx(rf"LISTED\s+ON\s+(?:THE\s+)?(?:(?:MAIN\s?BOARDS?|SME)\s+(?:PLATFORMS?\s+)?OF\s+)?{_EXCHANGES_NAMED}", re.I),
         (Output("issue.listing_exchanges", "ex", _exchanges),)),
    # The statutory first line, where the ad has no "will get listed on": "Initial Public Offer of equity shares on the main
    # board of BSE Limited (“BSE”) and National Stock Exchange of India Limited (“NSE”, and together with BSE, ...)".
    Rule("ad.public_offer_on", _AD, None,
         _rx(r"PUBLIC\s+(?:OFFER|ISSUE)(?:ING)?\s+OF\s+EQUITY\s+SHARES\s.{0,80}?ON\s+THE\s+MAIN\s?BOARDS?\s+OF\s+"
             + _EXCHANGES_NAMED, re.I),
         (Output("issue.listing_exchanges", "ex", _exchanges),), if_missing=True),
    Rule("cover.brlms", _OFFER_DOCS, _COVER,
         _rx(rf"(?i:(?:BOOK\s+RUNNING\s+LEAD\s+MANAGERS?\s|\bBRLMS?\s+(?=NAMES?\s+OF\s)).{{0,200}}?{_CONTACT})\s+(?P<brlms>.{{5,4000}}?)\s+"
             rf"(?i:{_REGISTRAR_TITLE})"),
         (Output("issue.brlms", "brlms", _lead_managers, cite=("names",)),)),
    # The name over its contact row: "BOOK RUNNING LEAD MANAGER GYR Capital Advisors Private Limited Contact Person
    # Telephone and Email ..." (Sunshine Pictures).
    Rule("cover.brlm_first", _OFFER_DOCS, _COVER,
         _rx(rf"(?i:BOOK\s+RUNNING\s+LEAD\s+MANAGERS?(?:\s+TO\s+THE\s+{_OFFER})?)\s+(?P<brlms>{COMPANY})\s+(?i:{_CONTACT})"),
         (Output("issue.brlms", "brlms", _company_names),), if_missing=True),
    # Both headings on one line, the managers first and the registrar last (Solarworld).
    Rule("cover.brlms_beside", _OFFER_DOCS, _AFTER_THE_REST,
         _rx(rf"BOOK\s+RUNNING\s+LEAD\s+MANAGERS?\s+(?:TO\s+THE\s+{_OFFER}\s+)?REGISTRAR\s+TO\s+THE\s+{_OFFER}\s+"
             rf"(?P<brlms>(?!.{{0,40}}?(?:CONTACT|NAME)\b).{{20,2500}}?)\s+BID\s?/\s?{_OFFER}\s+(?:PROGRAMME|PERIOD)"),
         (Output("issue.brlms", "brlms", _managers_then_registrar),), if_missing=True),
    Rule("cover.registrar", _OFFER_DOCS, _COVER,
         # not the heading over both ("BOOK RUNNING LEAD MANAGERS AND REGISTRAR TO THE OFFER NAME OF BRLMS ..."): its first
         # contact is a lead manager
         _rx(rf"(?:(?<![Aa][Nn][Dd]\s)(?i:{_REGISTRAR_TITLE}\s.{{0,160}}?{_CONTACT})"
             rf"|(?i:NAME\s+OF\s+(?:THE\s+)?REGISTRAR(?:\s+AND\s+LOGO)?\s+{_CONTACT}))\s+(?P<registrar>{COMPANY})"),
         (Output("issue.registrar", "registrar", lambda s: _company_names(s)[0]),)),
    Rule("ad.price_band", _AD, None,
         _rx(rf"PRICE\s+BAND\s*:\s*(?P<lower>{_AD_AMOUNT})(?:\s?/-)?\s+TO\s+(?P<upper>{_AD_AMOUNT}){_PER_SHARE}"
             rf"(?:\s+(?:BEARING|HAVING|OF)\s+(?:A\s+)?(?P<fv_phrase>FACE\s+VALUE\s+OF\s+(?P<fv>{_AD_AMOUNT})))?", re.I),
         (Output("issue.price_band_lower", "lower", _ocr_amount, base_unit="INR_per_share", unit=_rupee),
          Output("issue.price_band_upper", "upper", _ocr_amount, base_unit="INR_per_share", unit=_rupee),
          Output("issue.face_value", "fv", _ocr_amount, cite=("fv_phrase",), base_unit="INR_per_share", unit=_rupee)),
         check=_impossible_band),
    # "*Offer size has been calculated considering the employee discount of ₹65 per Equity Share" (the ad; the RHP
    # prints [●]).
    Rule("ad.employee_discount", _AD, None,
         _rx(rf"employee\s+discount\s+of\s+(?P<disc>(?:{_RUPEE}|{_OCR_RUPEE})\s?[\d,]+(?:\.\d+)?)\s+per\s+Equity\s+"
             r"Share", re.I),
         (Output("issue.employee_discount", "disc", _ocr_amount, base_unit="INR_per_share", unit=_rupee),)),
    # "A DISCOUNT OF ₹45 PER EQUITY SHARE IS BEING OFFERED TO ELIGIBLE EMPLOYEES". "MAY OFFER A DISCOUNT OF UP TO 10%" is none.
    Rule("ad.discount_offered", _AD, None,
         _rx(rf"\bDISCOUNT\s+OF\s+(?P<disc>{_AD_AMOUNT}){_PER_SHARE}\s+(?:IS\s+BEING\s+OFFERED\s+)?TO\s+(?:THE\s+)?ELIGIBLE\s+EMPLOYEES",
             re.I),
         (Output("issue.employee_discount", "disc", _ocr_amount, base_unit="INR_per_share", unit=_rupee),), if_missing=True),
    # "THE PRICE TO EARNINGS (P/E RATIO) BASED ON DILUTED EPS FOR FISCAL 2026 FOR THE COMPANY AT THE UPPER END OF
    # THE PRICE BAND IS 78.83 TIMES AND AT THE LOWER END OF THE PRICE BAND IS 74.89 TIMES" (the ad's risk box).
    Rule("ad.pe_printed", _AD, None,
         _rx(rf"{_PE_OF}{_pe_end('upper')}(?:{_AND_AT}{_pe_end('lower')})?", re.I),
         (Output("valuation.pe_printed_upper", "upper", _number, base_unit="x"),
          Output("valuation.pe_printed_lower", "lower", _number, base_unit="x"))),
    Rule("ad.pe_printed_rising", _AD, None, _rx(rf"{_PE_OF}{_pe_end('lower')}{_AND_AT}{_pe_end('upper')}", re.I),
         (Output("valuation.pe_printed_upper", "upper", _number, base_unit="x"),
          Output("valuation.pe_printed_lower", "lower", _number, base_unit="x")), if_missing=True),
    # "THE PRICE TO EARNING RATIO AT THE FLOOR PRICE IS 62.19 TIMES AND AT THE CAP PRICE IS 65.39 TIMES BASED ON THE DILUTED EPS".
    Rule("ad.pe_printed_at_prices", _AD, None,
         _rx(r"PRICE\s+TO\s+EARNINGS?\s+RATIO\s+AT\s+THE\s+FLOOR\s+PRICE\s+IS\s+(?P<lower>\d[\d,]*(?:\.\d+)?)\s+TIMES,?\s+AND\s+(?:AT\s+)?THE\s+CAP"
             r"\s+PRICE\s+IS\s+(?P<upper>\d[\d,]*(?:\.\d+)?)\s+TIMES,?\s+BASED\s+ON\s+(?:THE\s+)?DILUTED\s+EPS", re.I),
         (Output("valuation.pe_printed_upper", "upper", _number, base_unit="x"),
          Output("valuation.pe_printed_lower", "lower", _number, base_unit="x")), if_missing=True),
    # The lot is what bids are made in multiples of. An SME issue's smallest bid is two lots: "A MINIMUM OF 12,000 EQUITY SHARES
    # AND IN MULTIPLES OF 6,000 EQUITY SHARES", so the minimum is the lot only where the multiple is the same figure.
    Rule("ad.lot_size", _AD, None,
         _rx(r"BIDS\s+CAN\s+BE\s+MADE\s+FOR\s+A\s+MINIMUM\s+OF\s+(?P<lot>[\d,]+)\s+EQUITY\s+SHARES"
             r"(?!.{0,90}?\bMULTIPLES\s+OF\s+(?!(?P=lot)\s)[\d,]+\s+EQUITY)", re.I),
         (Output("issue.lot_size", "lot", _number, base_unit="shares"),)),
    Rule("ad.lot_multiple", _AD, None,
         _rx(r"BIDS\s+CAN\s+BE\s+MADE\s+FOR\s+A\s+MINIMUM\s+OF\s+[\d,]+\s+EQUITY\s+SHARES.{0,90}?\bMULTIPLES\s+OF\s+(?P<lot>[\d,]+)\s+EQUITY",
             re.I),
         (Output("issue.lot_size", "lot", _number, base_unit="shares"),), if_missing=True),
    # "The wholly owned subsidiaries, Tonbo Systems Pty Ltd and Tonbo LLC, were incorporated ...": the definite
    # list of the group's subsidiaries, all wholly owned, so non-controlling interests are nil. Only this
    # wording in the restated financial information; anything weaker gives nothing (PAT attributable stays missing).
    Rule("financials.wholly_owned", _OFFER_DOCS, frozenset({"Restated financial information"}),
         _rx(r"(?P<phrase>\bThe\s+wholly\s+owned\s+subsidiaries,\s+(?P<names>[A-Z][^,.;]{2,80}?(?:,\s+[A-Z][^,.;]{2,80}?)*"
             r"(?:,?\s+and\s+[A-Z][^,.;]{2,80}?)?),\s+were\s+incorporated)"),
         (Output("issuer.subsidiaries_wholly_owned", "phrase", lambda _: "yes"),)),
    # "B. ISSUED, SUBSCRIBED AND PAID-UP SHARE CAPITAL [AS ON THE DATE OF THIS RHP] (BEFORE THE OFFER) (1) 1,37,28,570
    # Equity Shares": the first figure after the heading, only where it counts Equity Shares. Sillverton prints the total
    # of all its shares first ("247,454,368 shares 1,247.27 - Comprising of 245,454,368 Equity Shares"); TMC only the
    # date ("... AS ON THE DATE OF THIS RED HERRING PROSPECTUS 70,858,059 Equity Shares").
    Rule("capital.pre_issue_shares", _OFFER_DOCS, frozenset({"Capital structure"}),
         _rx(rf"ISSUED,?\s+SUBSCRIBED,?\s+(?:AND|&)\s+(?:FULLY\s+)?PAID[-\s]?UP\s+(?:EQUITY\s+)?(?:SHARE\s+)?CAPITAL\b"
             rf"[^\d]{{0,120}}?(?:(?:BEFORE|PRIOR\s+TO)\s+THE\s+{_OFFER}|AS\s+(?:ON|AT|OF)\s+THE\s+DATE\s+OF\s+THIS"
             rf"\s+(?:DRAFT\s+)?(?:RED\s+HERRING\s+)?PROSPECTUS)[^\d]{{0,90}}?(?:\(?\d\)?\.?\s+[^\d]{{0,40}}?)?"
             rf"(?:[\d,]{{5,}}\s+shares\s+[\d,.]+\s+(?:[-–]\s+)?Comprising\s+of\s+)?"
             rf"(?P<shares>\d[\d,]{{4,}}){_MARKS}\s+(?:fully\s+paid[-\s]?up\s+)?Equity\s+Shares", re.I),
         (Output("shareholding.pre_issue_shares", "shares", _number, base_unit="shares"),)),
    # The same row without "before the Offer", where the next row is the present offer (Jain Resource, Park Medi).
    Rule("capital.issued_shares", _OFFER_DOCS, frozenset({"Capital structure"}),
         _rx(rf"ISSUED,?\s+SUBSCRIBED,?\s+(?:AND|&)\s+(?:FULLY\s+)?PAID[-\s]?UP\s+(?:EQUITY\s+)?(?:SHARE\s+)?CAPITAL{_MARKS}\s+"
             rf"(?P<shares>\d[\d,]{{4,}}){_MARKS}\s+(?:fully\s+paid[-\s]?up\s+)?Equity\s+Shares.{{0,260}}?\s[A-Z][.)]?\s+"
             rf"PRESENT\s+(?:{_OFFER}|ISSUE)\b", re.I),
         (Output("shareholding.pre_issue_shares", "shares", _number, base_unit="shares"),), if_missing=True),
    # "Equity Shares outstanding prior to the Offer (as at the date of this Red Herring Prospectus) 6,14,66,514 Equity
    # Shares", in the lines of the offer, where the capital structure gives none (Stallion).
    Rule("offer.outstanding_shares", _OFFER_DOCS, frozenset({"Offer document summary"}),
         _rx(rf"Equity\s+Shares\s+outstanding\s+(?:prior\s+to|before)\s+the\s+{_OFFER}(?:\s*\(?\s?as\s+(?:at|on|of)\s+the\s+date\s+of"
             rf"\s+this\s+(?:Draft\s+)?(?:Red\s+Herring\s+)?Prospectus\s?\)?)?{_MARKS}\s+(?P<shares>\d[\d,]{{4,}}){_MARKS}\s+"
             rf"(?:fully\s+paid[-\s]?up\s+)?Equity\s+Shares", re.I),
         (Output("shareholding.pre_issue_shares", "shares", _number, base_unit="shares"),), if_missing=True),
    # The issuer's own words for its industry: "Our Company operates in the defence electronics sector". Lower-case
    # words only (a sector name, not a sentence), in the issuer's own sections; the Industry overview is a third
    # party's report and is not the issuer's statement. The bank's category is mapped later (industry_map.py).
    Rule("issuer.industry_wording", _OFFER_DOCS, frozenset({"Risk factors", "Our business"}),
         _rx(r"\bOur\s+Company\s+operates\s+in\s+the\s+(?P<ind>[a-z][a-z/&-]*(?:\s+[a-z][a-z/&-]*){0,4}?)\s+"
             r"(?:sector|industry)\b"),
         (Output("issuer.industry", "ind", lambda s: " ".join(s.split())),)),
    # The issuer's own statement of how much of its intellectual property it owns: "as it owns 100% of its
    # intellectual property" in Our business (Tonbo PDF page 257). The same claim attributed to a third party
    # ("As per the F&S Report, ... we own 100% of our intellectual property") is not the issuer's statement.
    Rule("business.ip_ownership", _OFFER_DOCS, frozenset({"Our business"}),
         _rx(r"(?P<phrase>\bas\s+it\s+owns\s+(?P<pct>\d{1,3}(?:\.\d+)?)\s?%\s+of\s+its\s+intellectual\s+property)"),
         (Output("issuer.ip_ownership", "pct", _pct_cell, cite=("phrase",), base_unit="ratio"),)),
    # "Employee Reservation Portion of up to 14,000 Equity Shares" in the capital structure's offer lines: the Net
    # Offer is the Offer less this reservation (the QIB portion is derived from it, calculations.yaml).
    Rule("capital.employee_reservation", _OFFER_DOCS, frozenset({"Capital structure"}),
         _rx(r"Employee\s+Reservation\s+Portion\s+of\s+up\s+to\s+(?P<n>[\d,]+)\s+Equity\s+Shares"),
         (Output("issue.employee_reservation_shares", "n", _number, base_unit="shares"),)),
    # SEBI shareholding pattern (Regulation 31): "(A) Promoters and Promoter Group | holders | IV fully paid-up
    # shares | V partly paid | VI DRs | VII total | VIII % of total shares (SCRR)". The field is the promoter and
    # promoter group holding (design §6); a row for promoters alone is a different figure and gives nothing.
    Rule("capital.promoter_group_pct", _OFFER_DOCS, frozenset({"Capital structure"}),
         _rx(rf"(?P<label>\(A\)\s*(?i:{_spaced('Promoter')}\s?s?\s*(?:and|&)\s*{_spaced('Promoter')}\s?s?’?\s*{_spaced('Group')}))\.?%?{_MARKS}\s+"
             rf"\d{{1,4}}{_MARKS}\s+(?P<held>{_GROUPED}|{_SPLIT}){_MARKS}\s+(?:(?:[-–—]{{1,2}}|0|Nil|NIL|N\.?A\.?)\s+){{2}}"
             rf"(?P<total>(?P=held)|{_GROUPED}|{_SPLIT}){_MARKS}\s+"
             r"(?P<pct>\d{1,3}(?:\.\d{1,2})?)(?:\s?%)?(?![\d.,])"),
         (Output("shareholding.promoter_pre_pct", "pct", _pct_cell, cite=("label", "pct"), base_unit="ratio"),
          Output("shareholding.promoter_pre_shares", "held", _count, cite=("label", "held"), base_unit="shares")),
         check=_same_shares_check),
    # Where the pattern gives promoters and their group apart, the total of both, before the offer: "Total Promoters &
    # Promoters Group (A +B) 22,00,00,000 100.00 22,00,00,000 [●]" (Mukka).
    Rule("capital.promoters_total", _OFFER_DOCS, frozenset({"Capital structure"}),
         _rx(rf"(?P<label>Total\s+Promoters?\s+(?:and|&)\s+Promoters?[’']?\s+Group(?:\s+(?:Shareholding|Holding))?)\s*"
             rf"(?:\(\s?A\s?\+\s?B\s?\)\s*)?{_MARKS}\s*"
             rf"(?P<held>\d[\d,]{{5,}}){_MARKS}\s+(?P<pct>\d{{1,3}}(?:\.\d{{1,2}})?)(?:\s?%)?\s+(?=(?P=held)|{_BLANK})", re.I),
         (Output("shareholding.promoter_pre_pct", "pct", _pct_cell, cite=("label", "pct"), base_unit="ratio"),
          Output("shareholding.promoter_pre_shares", "held", _count, cite=("label", "held"), base_unit="shares")),
         if_missing=True),
)

# Promoter and promoter group rows of the price band ad's "Pre-Offer and post-Offer shareholding" table: name,
# pre-offer shares and %, post-offer shares and % at the lower end, then at the upper end.
_PROMOTER_BLOCK = _rx(r"Promoters\s+\(A\)(?P<a>.+?)(?:Promoter\s+Group\s+\(B\)(?P<b>.+?))?"
                      r"(?=Public\s+Shareholders|\(C\)|Total\s+\(A\)|$)")
_HOLDER_ROW = _rx(r"(?:^|\s)\d{1,2}\.\s+(?P<name>[^\d\s][^\d]{1,120}?)\s+(?P<pre>\d[\d,]*)\s+\d{1,3}\.\d{2}\s+"
                  r"(?P<lo>\d[\d,]*)\s+\d{1,3}\.\d{2}\s+(?P<hi>\d[\d,]*)\s+\d{1,3}\.\d{2}(?![\d.])")
POST_RULE = "ad.promoter_post_rows"


def promoter_post_offer(pages: Iterable[TextPage], *, rhp_pre_shares: Decimal | None) -> TextResult:
    """The ad's promoter (A) and promoter group (B) post-offer rows, summed: one candidate, or an issue saying why
    there is none. rhp_pre_shares is the RHP's printed promoter and promoter group pre-offer total."""
    out = TextResult()
    field_name = "shareholding.promoter_post_shares"
    for page in pages:
        rt = reading_text(page.words)
        m = _PROMOTER_BLOCK.search(rt.text)
        if m is None:
            continue
        rows = [(g, r) for g in ("a", "b") if m.group(g) for r in _HOLDER_ROW.finditer(m.group(g))]
        if not any(g == "a" for g, _ in rows):
            continue
        spans = [(m.start(g) + r.start("name"), m.start(g) + r.end()) for g, r in rows]
        box = rt.box([(m.start(), m.start() + len("Promoters (A)")), *spans])
        if box is None:
            continue
        names = [" ".join(r.group("name").split()) for _, r in rows]
        shown = "; ".join(f"{n} {r.group('lo')}" for n, (_, r) in zip(names, rows, strict=True))

        reason, lo = None, []
        try:
            pre = sum((_number(r.group("pre")) for _, r in rows), Decimal(0))
            lo = [_number(r.group("lo")) for _, r in rows]
            hi = [_number(r.group("hi")) for _, r in rows]
        except Refused as e:
            reason = str(e)
        else:
            uneven = [n for n, a, b in zip(names, lo, hi, strict=True) if a != b]
            if uneven:
                reason = f"post-offer shares differs between the ends of the price band for {', '.join(uneven)}"
            elif rhp_pre_shares is None:
                reason = ("no RHP pre-offer figure for the promoter and promoter group to check the rows against: "
                          "not stored")
            elif pre != rhp_pre_shares:
                reason = f"the rows' pre-offer shares add up to {pre:,} but the RHP prints {rhp_pre_shares:,}: not stored"
        if reason:
            out.issues.append(TextIssue(field_name, page.page_index, box, shown, f"{POST_RULE}: {reason}"))
        else:
            out.candidates.append(TextCandidate(
                field_name, sum(lo, Decimal(0)),
                f"{shown} (sum of {len(rows)} printed rows, Promoters (A) and Promoter Group (B), the same at both "
                f"ends of the price band; assuming full subscription, as printed)", None, "shares", page.page_index,
                box, POST_RULE))
        return out
    return out


# The cover's offer for sale sentence: "... OF UP TO 1,150,000 EQUITY SHARES OF FACE VALUE OF ₹2 EACH AGGREGATING TO
# ₹[●] MILLION BY ARVIND KONDANGI LAKSHMIKUMAR, UP TO ... BY CECILIA D'SOUZA (COLLECTIVELY REFERRED TO AS THE
# "PROMOTER SELLING SHAREHOLDERS"), UP TO 339,700 ... BY VINIMAYA ADVISORY LLP (THE "PROMOTER GROUP SELLING
# SHAREHOLDER"), ...". An item is "UP TO <n> EQUITY SHARES OF FACE VALUE OF ₹2 EACH [AGGREGATING TO ₹[●] MILLION]
# BY <name>" (the amount is not always printed); a label names the items since the previous label. The offer's own
# total ("OFFER OF UP TO 12,174,046 EQUITY SHARES OF FACE VALUE OF ₹2 EACH ("EQUITY SHARES") OF ...") is not an item.
_OFS_ITEM = _rx(r"\bUP\s+TO\s+(?P<n>\d[\d,]*)\s+EQUITY\s+SHARES\b[^()]{0,60}?\bEACH\b[^()]{0,60}?\bBY\s+"
                r"(?P<name>[^(]+?)(?=\s*(?:,\s*(?:AND\s+)?UP\s+TO\b|\(|,?\s+AND\s+UP\s+TO\b))")
_OFS_LABEL = _rx(r"\((?:[^()“”\"]{0,60})[“\"](?P<label>[A-Z][A-Z ]*?SELLING\s+SHAREHOLDERS?)[”\"]")
_PROMOTER_LABEL = re.compile(r"^PROMOTER\s+(?:GROUP\s+)?SELLING\s+SHAREHOLDERS?$")
OFFERED_RULE = "cover.promoter_offered"


# The cover's table of the offer for sale: name, type ("Promoter Selling Shareholder", "Promoter Group Selling
# Shareholder", "Investor Selling Shareholder", ...) and the shares or the amount each one offers.
_SELLER = _rx(r"\b(?P<kind>Promoter\s+Group|\w+)\s+Selling\s+Shareholders?\s+(?=(?:up\s?to\s+)?(?:\d|\[))", re.I)
_SELLER_COUNT = _rx(r"\s*(?P<n>\d[\d,]*)(?=\s)")
SELLERS_RULE = "cover.selling_shareholders"


def promoter_offered(pages: Iterable[TextPage], *, ofs_shares: Decimal | None,
                     ofs_amount: Decimal | None = None) -> TextResult:
    """What the promoters and the promoter group offer for sale, from the RHP cover's table of selling shareholders
    and its offer sentence: a candidate from each that adds up to the resolved offer for sale (a share count, or an
    amount where the document states one), or an issue saying why there is none."""
    pages = [p for p in pages if p.section in _COVER]
    said, listed = _offered_sentence(pages, ofs_shares), _offered_table(joined_text(pages), ofs_shares, ofs_amount)
    out = TextResult([*said.candidates, *listed.candidates])
    if not out.candidates:
        out.issues = said.issues or listed.issues
    return out


def _offered_table(cover: ReadingText, ofs_shares: Decimal | None, ofs_amount: Decimal | None) -> TextResult:
    """The promoter and promoter group rows of the selling shareholders' table, once its rows add up to the offer
    for sale. A table of the largest sellers only never does, so it gives an issue."""
    out = TextResult()
    for group, whole, name, what in (("n", ofs_shares, "issue.promoter_ofs_shares", "shares"),
                                     ("amt", ofs_amount, "issue.promoter_ofs_amount", "rupees")):
        rows: list[tuple[re.Match, _Printed]] = []
        for m in _SELLER.finditer(cover.text):
            cell = _SIZE_CELL.match(cover.text, m.end()) or _SELLER_COUNT.match(cover.text, m.end())
            if p := _printed(cell, group):
                rows.append((m, p))
                if whole is not None and sum(r.value for _, r in rows) == whole:
                    break
        if not rows or whole is None:
            continue
        ours = [(m, p) for m, p in rows if re.match(r"Promoter", m.group("kind"), re.I)]
        spans = [span for m, p in ours or rows[:1] for span in (m.span(), p.span)]
        total = sum(p.value for _, p in rows)
        shown = "; ".join(f"{' '.join(m.group().split())} {p.shown}" for m, p in ours)
        if total != whole:
            at, box = cover.cite(spans)
            out.issues.append(TextIssue(name, at, box, shown or None, f"{SELLERS_RULE}: the {len(rows)} selling "
                                        f"shareholders listed add up to {total:,} {what} but the offer for sale is "
                                        f"{whole:,}: not stored"))
            continue
        _add(out, cover, 0, SELLERS_RULE, name, sum((p.value for _, p in ours), Decimal(0)),
             f"{shown} (sum of {len(ours)} promoter and promoter group rows; all {len(rows)} rows add up to the offer "
             f"for sale of {whole:,} {what})" if ours else
             f"no promoter or promoter group row among the {len(rows)} selling shareholders",
             spans, rows[0][1].unit, rows[0][1].base_unit)
    return out


def _offered_sentence(pages: list[TextPage], ofs_shares: Decimal | None) -> TextResult:
    """The promoter and promoter group items of the cover's offer for sale sentence."""
    out = TextResult()
    field_name = "issue.promoter_ofs_shares"
    for page in pages:
        if page.section not in _COVER:
            continue
        rt = reading_text(page.words)
        events = sorted([(m.start(), "item", m) for m in _OFS_ITEM.finditer(rt.text)]
                        + [(m.start(), "label", m) for m in _OFS_LABEL.finditer(rt.text)], key=lambda e: e[0])
        items, pending = [], []
        for _, kind, m in events:
            if kind == "item":
                if not re.match(r"OUR\s+COMPANY\b", m.group("name"), re.I):     # the fresh issue: the company sells no holding
                    pending.append(m)
                continue
            label = " ".join(m.group("label").split()).upper()
            if label == "SELLING SHAREHOLDERS":       # the collective term for all of them: the list has ended
                break
            items += [(label, it) for it in pending]
            pending = []
        if not items:
            continue
        promoters = [(lab, it) for lab, it in items if _PROMOTER_LABEL.match(lab)]
        spans = [it.span() for _, it in promoters] or [items[0][1].span()]
        box = rt.box(spans)
        if box is None:
            continue
        shown = "; ".join(f"{' '.join(it.group('name').split())} {it.group('n')}" for _, it in promoters)
        reason = None
        try:
            total = sum((_number(it.group("n")) for _, it in items), Decimal(0))
            offered = sum((_number(it.group("n")) for _, it in promoters), Decimal(0))
        except Refused as e:
            reason = str(e)
        else:
            if pending:
                reason = f"{len(pending)} selling shareholder(s) printed without a group label: not stored"
            elif ofs_shares is None:
                reason = "no offer for sale share count to check the items against: not stored"
            elif total != ofs_shares:
                reason = (f"the selling shareholders' items add up to {total:,} but the offer for sale is "
                          f"{ofs_shares:,}: not stored")
        if reason:
            out.issues.append(TextIssue(field_name, page.page_index, box, shown or None, f"{OFFERED_RULE}: {reason}"))
        else:
            out.candidates.append(TextCandidate(
                field_name, offered,
                (f"{shown} (sum of {len(promoters)} promoter and promoter group items of the offer for sale; all "
                 f"{len(items)} items add up to the offer for sale of {total:,} shares)") if promoters else
                f"no promoter or promoter group selling shareholder among the {len(items)} items of the offer for sale",
                None, "shares", page.page_index, box, OFFERED_RULE))
        return out
    return out


# Credit rating: one sentence naming a rating and an agency, read whole so the term, instrument and date it
# prints stay with the grade. Gradings of the IPO itself ("IPO grade") are not credit ratings and are skipped.
_AGENCY = (r"(?:CRISIL|Crisil)\s+Ratings\s+Limited|CRISIL\s+Limited|ICRA\s+Limited|CARE\s+Ratings\s+Limited|"
           r"India\s+Ratings\s+(?:and|&)\s+Research(?:\s+Private\s+Limited)?|Acuit[eé]\s+Ratings\s+(?:and|&)\s+"
           r"Research\s+Limited|Brickwork\s+Ratings\s+India\s+Private\s+Limited|Infomerics\s+Valuation\s+and\s+"
           r"Rating\s+(?:Private|Pvt\.?)\s+Limited|CRISIL|Crisil|ICRA|CARE|India\s+Ratings|Acuit[eé]|Brickwork|"
           r"Infomerics")
_RATING_SENTENCE = re.compile(rf"(?:(?<=\.\s)|^)(?P<s>[A-Z][^.]*?\bratings?\b[^.]*?\b(?P<agency>{_AGENCY})[^.]*\.)",
                              re.S)
_GRADE = r"(?:A[1-4]\+?|(?:AAA|AA|A|BBB|BB|B|C|D)[+-]?)"
_ONE_RATING = re.compile(
    rf"\b(?P<term>long|short)[- ]term\s+(?:credit\s+)?rating\s+(?:of\s+)?(?:(?:{_AGENCY})\s+)?"
    rf"(?P<text>(?P<grade>{_GRADE})(?:\s*(?:/|\(|with\s+(?:a\s+)?)\s*(?P<outlook>Stable|Positive|Negative|Developing)"
    rf"(?:\s+outlook)?\)?)?)(?![\w+-])", re.I)
_INSTRUMENTS = [(re.compile(r"\bbank(?:ing)?\s+(?:loan\s+)?facilities\b", re.I), "{term}-term bank facilities"),
                (re.compile(r"\bbank\s+loans?\b(?!\s+facilit)", re.I), "{term}-term bank loan"),
                (re.compile(r"\bnon[-\s]convertible\s+debentures\b|\bNCDs?\b", re.I), "{term}-term debentures"),
                (re.compile(r"\bcommercial\s+paper\b", re.I), "{term}-term commercial paper"),
                (re.compile(r"\bissuer\s+rating\b", re.I), "issuer")]
_AS_ON_DOC = re.compile(r"\bas\s+(?:on|of|at)\s+the\s+date\s+of\s+this\s+(?P<doc>RHP|Red\s+Herring\s+Prospectus|DRHP|Draft\s+"
                        r"Red\s+Herring\s+Prospectus|Prospectus)\b", re.I)
_RATING_DATE = re.compile(rf"\b(?:dated|on|as\s+on|as\s+of)\s+(?P<d>{DATE})", re.I)
# The date in the cover's headline ("RED HERRING PROSPECTUS Dated: November 12, 2026"), wherever the reading order puts
# that corner of the page; or else the first date near the top of the cover.
_HEADLINE_DATE = re.compile(rf"\bPROSPECTUS\s+D(?:ated|ATED)\s*:?\s*(?P<d>{DATE})")
_DOC_DATE = re.compile(rf"^.{{0,400}}?\bDated\s*:?\s*(?P<d>{DATE})", re.S)
# What the agency rated, where a sentence beside the rating says it: "the ratings assigned to our bank loan facilities"
_RATED = re.compile(r"\b(?:ratings?\s+(?:assigned|given|issued|accorded|granted)\b[^.;:]{0,80}?\b(?:to|for|on)|rated)\s+our\s+"
                    r"(?P<what>[^.;:]{3,140})", re.I)


def _rated_instrument(text: str, at: int, term: str) -> tuple[str | None, str | None]:
    """The instrument the sentences around a rating say was rated, and those words; none when they name several."""
    said = {}
    for m in _RATED.finditer(text, max(0, at - 600), at + 1000):
        said |= {tpl: " ".join(m.group().split()) for rx, tpl in _INSTRUMENTS if rx.search(m.group("what"))}
    if len(said) != 1:
        return None, None
    [(tpl, words)] = said.items()
    return tpl.format(term=term), words


def _ratings(sentence: str, agency: str, doc_date: tuple[date, str] | None) -> list[dict]:
    flat = re.sub(r"\s+", " ", sentence)
    agency = re.sub(r"\s+", " ", agency)
    instrument = next((tpl for pattern, tpl in _INSTRUMENTS if pattern.search(flat)), None)
    printed = _RATING_DATE.search(flat)
    rating_date = _date(printed.group("d")).isoformat() if printed else None
    as_on = as_on_source = None
    if rating_date is None and _AS_ON_DOC.search(flat) and doc_date is not None:
        as_on, as_on_source = doc_date[0].isoformat(), doc_date[1]
    out = []
    for m in _ONE_RATING.finditer(flat):
        term = m.group("term").lower()
        out.append({"text": re.sub(r"\s+", "", m.group("text")) if "/" in m.group("text") else m.group("text").strip(),
                    "agency": agency, "grade": m.group("grade").upper(),
                    "outlook": m.group("outlook").capitalize() if m.group("outlook") else None, "term": term,
                    "instrument": instrument.format(term=term) if instrument else None,
                    "rating_date": rating_date, "as_on": as_on, "as_on_source": as_on_source})
    return out


# Ratings as a table or a plain sentence prints them, each grade behind its agency's mark ("CRISIL BBB+/Stable",
# "CARE BBB+; Stable", "IND BBB+/Stable/IND A2+"), with the dates beside them. Of several dated ratings the latest
# is the one in force. Long and short term follow from the agencies' scales (A1 to A4 is the short-term one).
_AGENCY_MARK = r"\[?ICRA\]?|CRISIL|Crisil|CARE|IND|ACUITE|Acuit[eé]|BWR|IVR"
_MARKED_RATING = re.compile(
    rf"(?<![\w])(?P<mark>{_AGENCY_MARK})\s?(?P<text>(?P<grade>A[1-4]\+?|(?:AAA|AA|A|BBB|BB|B|C|D)[+-]?)(?![\w+])(?:\s?\(CE\))?"
    r"(?:\s*(?:[/;,(–-]\s*){0,2}(?P<outlook>Stable|Positive|Negative|Developing)\b\)?)?)")
_WAS = re.compile(r"\([^()]{0,40}?\bfrom\b[^()]*\)")            # "(upgraded from CARE BBB; Stable)": the rating before
_AS_AT = re.compile(rf"\b(?:as\s+(?:of|on|at)|ended)\s+(?P<d>{DATE})", re.I)
_RATING_DAY = re.compile(DATE)
_RATING_MONTH = re.compile(rf"\b(?:{_MONTHS})\s+\d{{4}}\b", re.I)
_OF_ANOTHER = re.compile(r"\bsubsidiar(?:y|ies)\b", re.I)
_AGENCY_WORD = re.compile(r"Rating|CRISIL|ICRA|CARE|Acuit|Brickwork|Infomerics|Research", re.I)
_FULL_AGENCY = {"CR": r"C(?:RISIL|risil)\s+Ratings\s+(?:Limited|Ltd\.?)", "CA": r"CARE\s+Ratings\s+(?:Limited|Ltd\.?)",
                "IC": r"ICRA\s+(?:Limited|Ltd\.?)", "IN": r"India\s+Ratings\s+(?:and|&)\s+Research(?:\s+Private\s+Limited)?",
                "AC": r"A(?:cuit[eé]|CUITE)\s+Ratings\s+(?:and|&)\s+Research\s+Limited"}
RATING_TABLE_RULE, _TOKEN_GAP, _DATE_GAP = "rating.marked", 450, 150
_RATED_NOTE = "rated instrument as stated beside the rating: "


def _sentence_from(text: str, at: int) -> int:
    """Where the sentence (a table's lead and header included) that holds the position starts."""
    return max((m.end() for m in re.finditer(_SENTENCE_END, text[:at])), default=0)


def _rating_tokens(text: str, first: int, doc_date: date | None) -> list[tuple[str, Any, re.Match]]:
    """The passage's dates and ratings in printed order, from the sentence of its first rating on, while each
    stands near the one before it. Ratings an entry was moved from are not in force and are left out."""
    start = _sentence_from(text, first)
    was = [(m.start(), m.end()) for m in _WAS.finditer(text, start)]
    found: list[tuple[str, Any, re.Match]] = [("rating", None, m) for m in _MARKED_RATING.finditer(text, start)]
    held = [(m.start("d"), m.end("d")) for m in _AS_AT.finditer(text, start)]
    for m in _RATING_DAY.finditer(text, start):
        at = any(a <= m.start() < b for a, b in held)
        if day := _day(m.group()):
            found.append(("as_at" if at else "day", day, m))
    if doc_date is not None:
        found += [("as_at", doc_date, m) for m in _AS_ON_DOC.finditer(text, start)]
    days = [(m.start(), m.end()) for kind, _, m in found if kind != "rating"]
    found += [("month", parse_date(f"1 {m.group()}"), m) for m in _RATING_MONTH.finditer(text, start)
              if not any(a <= m.start() < b for a, b in days)]
    found = sorted((t for t in found if not any(a <= t[2].start() < b for a, b in was)), key=lambda t: t[2].start())
    kept: list[tuple[str, Any, re.Match]] = []
    for t in found:
        near = max(first, kept[-1][2].end() if kept else first)
        if t[2].start() - near > _TOKEN_GAP:
            break
        kept.append(t)
    return kept


def _rated(m: re.Match) -> tuple[str, str]:
    return m.group("mark").upper(), m.group("grade")


def _in_force(tokens: list[tuple[str, Any, re.Match]]) -> tuple[list[re.Match], str | None, date | None, str | None]:
    """The ratings of the latest date, that date and what it is ("rating" or "as_on"), or why there are none."""
    ratings = [m for kind, _, m in tokens if kind == "rating"]
    dated = [t for t in tokens if t[0] in ("day", "month")]
    if not dated:
        as_at = [t for t in tokens if t[0] == "as_at"]
        columns = len(as_at)
        if columns > 1 and len(ratings) % columns == 0 and max(t[2].start() for t in as_at) < ratings[0].start():
            best = max(range(columns), key=lambda k: as_at[k][1])          # one rating per date column
            return ratings[best::columns], None, as_at[best][1], "as_on"
        if len({(m.group("mark").upper(), m.group("grade"), m.group("outlook")) for m in ratings}) > \
                len({m.group("mark").upper() + ("s" if m.group("grade")[1:2].isdigit() else "l") for m in ratings}):
            return [], "several ratings are printed and none carries a date: which one is in force is not stated", None, None
        return ratings, None, as_at[0][1] if columns == 1 else None, "as_on" if columns == 1 else None
    groups: list[tuple] = []                                               # date, kind, ratings (and the date's match)
    if tokens[0][0] == "rating" or not any(t[0] in ("day", "month") for t in tokens[:tokens.index(
            next(t for t in tokens if t[0] == "rating"))]):
        run: list[re.Match] = []                                           # the date is printed after its ratings
        for kind, value, m in tokens:
            if kind == "rating":
                run.append(m)
            elif kind != "as_at" and run:
                if m.start() - run[-1].end() <= _DATE_GAP:
                    groups.append((value, kind, run))
                run = []
        if run and groups and {_rated(m) for m in run} - {_rated(m) for m in groups[-1][2]}:
            return [], "ratings stand on both sides of the last date: which of them it dates is not clear", None, None
    else:
        for kind, value, m in tokens:                                      # the date is printed before them
            if kind == "rating" and groups:
                last = groups[-1][2][-1].end() if groups[-1][2] else groups[-1][3].end()
                if m.start() - last <= _DATE_GAP:
                    groups[-1][2].append(m)
            elif kind in ("day", "month"):
                groups.append((value, kind, [], m))
        groups = [g for g in groups if g[2]]
    if not groups:
        return [], "the ratings and their dates cannot be paired", None, None
    latest = max(g[0] for g in groups)
    kinds = {g[1] for g in groups if g[0] == latest}
    now = [m for g in groups if g[0] == latest for m in g[2]]
    terms = Counter((m.group("mark").upper(), m.group("grade")[1:2].isdigit()) for m in {
        (m.group("mark").upper(), m.group("grade"), m.group("outlook")): m for m in now}.values())
    if max(terms.values()) > 1:
        return [], "several ratings of one agency stand beside the latest date", None, None
    return (now, None,
            latest if kinds == {"day"} else None, "rating" if kinds == {"day"} else None)


def marked_ratings(texts: Iterable[tuple[int, ReadingText]], out: TextResult, issuer: str | None,
                   doc_date: date | None = None) -> None:
    """The issuer's own ratings from each passage that prints them behind the agencies' marks. A passage that also
    rates another company, or whose ratings cannot be told apart by date, is an issue for the reviewer."""
    read: set[tuple[int, Box | None]] = set()                              # ratings a passage has used already
    own = re.sub(r"\W+", " ", issuer or "").casefold()
    for page_index, rt in texts:
        text = rt.text
        first = next((m for m in _MARKED_RATING.finditer(text) if (at := rt.cite([m.span()]))[0] == page_index
                      and at not in read), None)
        if first is None:
            continue
        start = _sentence_from(text, first.start())
        lead = text[max(0, start - 500):first.start()]
        if not (re.search(r"\b(?:credit\s+ratings?|rated|ratings?\s+(?:of|assigned|was|is))\b", lead, re.I)
                and re.search(r"\b(?:our|we|us|Company)\b", lead)):
            continue
        tokens = _rating_tokens(text, first.start(), doc_date)
        read |= {rt.cite([m.span()]) for kind, _, m in tokens if kind == "rating"}
        force, reason, day, what = _in_force(tokens)
        end = max((m.end() for m in force), default=tokens[-1][2].end())
        passage = text[start:max(end, first.end())]
        others = [n for n in (" ".join(m.group().split()) for m in re.finditer(COMPANY, passage))
                  if not _AGENCY_WORD.search(n) and re.sub(r"\W+", " ", n).casefold() != own]
        if _OF_ANOTHER.search(passage) or others:
            reason = (f"the passage rates another company too ({others[0] if others else 'a subsidiary'}): the reviewer "
                      "reads the issuer's own")
        at, box = rt.cite([m.span() for m in force] or [first.span()])
        if reason:
            out.issues.append(TextIssue("issuer.credit_rating", at, box, " ".join(passage.split())[:300],
                                        f"{RATING_TABLE_RULE}: {reason}"))
            continue
        entries, stated = [], set()
        for m in force:
            term = "short" if m.group("grade")[1:2].isdigit() else "long"
            mark = m.group("mark").strip("[]")
            full = re.search(_FULL_AGENCY.get(mark[:2].upper(), r"(?!)"), text[max(0, start - 500):end + 600])
            near = text[start:first.start()] + text[tokens[0][2].start():m.end()]
            order = sorted(_INSTRUMENTS, key=lambda i: "paper" not in i[1]) if term == "short" else [
                i for i in _INSTRUMENTS if "paper" not in i[1]]            # commercial paper is short-term debt
            kind = next((tpl for rx, tpl in order if rx.search(near)), None)
            instrument, words = (kind.format(term=term), None) if kind else _rated_instrument(text, m.start(), term)
            if words:
                stated.add(words)
            entry = {"text": " ".join(m.group("text").split()), "agency": " ".join(full.group().split()) if full else mark,
                     "grade": m.group("grade"), "outlook": m.group("outlook"), "term": term,
                     "instrument": instrument,
                     "rating_date": day.isoformat() if what == "rating" else None,
                     "as_on": day.isoformat() if what == "as_on" else None,
                     "as_on_source": "as printed" if what == "as_on" else None}
            same = ("agency", "grade", "outlook")
            if not any(all(e[k] == entry[k] for k in same) for e in entries):
                entries.append(entry)
        if box is None:
            continue
        shown = {" ".join(m.group().split()) for m in force}
        older = sorted({" ".join(m.group().split()) for k, _, m in tokens if k == "rating"} - shown)
        out.candidates.append(TextCandidate(
            "issuer.credit_rating", entries, " ".join(passage.split())[-600:], None, None, at, box, RATING_TABLE_RULE,
            ((f"other ratings printed with it, not the latest: {'; '.join(older[:6])}",) if older else ())
            + tuple(_RATED_NOTE + w for w in sorted(stated))))


# --- objects of the offer -------------------------------------------------------------------------------------
# The numbered list a fresh issue prints ("... towards funding the following objects: 1. ...; and 3. General corporate
# purposes"): SEBI allows general corporate purposes as the last object, so the list ends there.
_OBJECT_LIST = re.compile(
    r"\b(?:following\s+(?:objects?|purposes?)|towards\s+the\s+following|in\s+the\s+following\s+manner|details\s+set\s+forth\s+below)\b"
    r"(?:[^:]{0,160}?)\s*[:.]\s*(?:\([^()]{1,30}\)\s*)?(?:S(?:r|l)?\.?\s*No\.?\s+(?:Particulars?|Objects?)\b.{0,80}?)?"
    r"(?P<objects>(?:1\s?[.)]|[•➢▪●◦‣✓\uf0b7\uf0a7\uf0d8\uf0fc]|\(?[ai][.)]|\(1\))\s*.{15,3000}?"
    r"\bgeneral\s+corporate\s+purposes?)\b", re.I | re.S)
OBJECTS_RULE = "objects.list"
_PROCEEDS = re.compile(r"\bGross\s+Proceeds\b", re.I)              # the list ran on into the table of the proceeds
_SYMBOLS = re.compile("[\uf000-\uf0ff]")                 # a bullet of a symbol font, which no other font can print


def offer_objects(texts: Iterable[ReadingText], out: TextResult) -> None:
    """The objects a fresh issue's proceeds go to, as listed; only where no opening sentence states them."""
    if any(c.field_name == "issue.objects" for c in out.candidates):
        return
    for rt in texts:
        if m := next((m for m in _OBJECT_LIST.finditer(rt.text) if not _PROCEEDS.search(m.group("objects"))), None):
            listed = _SYMBOLS.sub("•", " ".join(m.group("objects").split()))
            _add(out, rt, 0, OBJECTS_RULE, "issue.objects", listed, m.group("objects"), [m.span("objects")])
            return


# --- industry -------------------------------------------------------------------------------------------------
# The issuer's own words for its industry, where the sentence rule finds none: "We operate in the <words> industry"
# (words that fit any industry, "highly competitive", are dropped and never a value on their own), else what the first
# pages of Our business say the company is: "We are a crop solutions company ...", "engaged in the business of ...";
# where they say neither, the risk factors' own words: "We are engaged in the hospitality sector", "We are an ... company".
_INDUSTRY = r"\s+(?:the|an?|India’s)\s+(?P<ind>(?:[\w’/&,-]+\s+){1,9}?)(?:industry|sector)\b"
_OPERATES_IN = re.compile(r"\b(?:We|we|[Oo]ur\s+Company)\s+(?:primarily\s+|currently\s+)?operates?\s+in" + _INDUSTRY)
_ENGAGED_IN = re.compile(r"\b(?:We|we|[Oo]ur\s+Company)\s+(?:are|is)\s+(?:primarily\s+)?engaged\s+in" + _INDUSTRY)
_ANY_INDUSTRY = re.compile(
    r"(?:(?:highly|heavily|very|increasingly|rapidly|extremely|intensely|competitive|regulated|dynamic|fragmented|evolving|changing|growing|"
    r"commoditi[sz]ed|precious|challenging|[a-z]+-(?:intensive|sensitive|margin|growth)|"
    r"nascent|emerging|new|complex|specific|concentrated|consolidated|"
    r"organi[sz]ed|unorgani[sz]ed|human|labou?r|capital|working|resource|knowledge|technology|intensive|high-value|commodity|cyclical|"
    r"seasonal|large|niche|specialized|specialised|same|this|such|and|&),?|,)\s+", re.I)
_NO_INDUSTRY = re.compile(r"\b(?:competitive|competitors?|regulated|intensive|dynamic|commodity|market|related|the|for)\b")
_WE = (r"(?:\b[Ww]e|\b[Oo]ur\s+[Cc]ompany|(?<!\w)(?:[A-Z][\w&.’-]*\s+|\(?[“\"][^”\"]{1,30}[”\"]\)?\s+|or\s+|"
       r"\([A-Z]\w+\)\s+){1,9}?)")
_WHAT = (r"(?:compan(?:y|ies)|(?<!\b[Oo]ur\s)(?<!\b[Tt]he\s)Company|"             # "a nutrition Company", never "our Company"
         r"manufactur\w+|developers?|providers?|platforms?|business|centre|center|lenders?|banks?|"
         r"suppliers?|distribut\w+|export\w*|retail\w*|operators?|process\w+|servic\w+(?!\s*,)|sale|trading|engaged|network|chain|"
         r"[Ee]nterprise\s+(?:providing|offering|engaged\s+in))")
_ENDS = (r"(?:\s*,\s+(?:which|with|offering|operating|catering|serving|providing|that|and\s+we|having|as)\b"
         r"|(?<!\bservices)(?<!\bproducts)(?<!\bsolutions)\s*,\s+including\b)")            # "a suite of services, including ..."
_NOT_ITSELF = (r"(?!an?\s+(?:related|competitor|Company|company\s+incorporated|"
               r"(?:[Pp]ublic\s+|[Pp]rivate\s+)?[Ll]imited)\b|"
               r"(?:an?|the)\s+(?:\w+\s+(?:and\s+)?)?(?:parent|holding|controlling|promoter|associate)\b)")
_CLAUSE = (r"\s+(?:that|which|who|whose|where|offering|providing|delivering|supplying|catering|serving|operating|present|"
           r"focuss?(?:ed|ing)\s+(?:\w+\s+)?(?:on|in|towards)|"
           r"headquartered|across|to\s+(?:an?|our|various|support)|in\s+terms|and\s+therefore|with\s+(?:over|\d)|"
           r"with\s+(?:a\s+)?(?:presence|expertise|portfolio|market\s+share))\b")
# "one of the few companies in India to ..." and "one of the preferred partners to ..." do not say what it does
_ONE = (r"(?:an?|the|India[’'\s]*s|one\s+of\s+(?:the|India[’'\s]*s)"
        r"(?!\s+(?:(?:few|first|only|select|preferred)\s+)?(?:compan(?:y|ies)|partners?)\b))")
_BUSINESS_IS = re.compile(
    rf"(?:{_WE}\s*(?:are|is)\s+(?P<d>an?\s+(?:[\w’-]+\s+){{0,6}}?company\s+(?:primarily\s+)?engaged\s+in\s+[^.;:]{{4,200}}?)(?<!\sof)"
    rf"(?=\s*[.;:]|{_ENDS}|{_CLAUSE})"
    rf"|{_WE}\s*(?:are|is)\s+(?:primarily\s+|principally\s+)?(?P<a>{_NOT_ITSELF}{_ONE}\s+[^.;:]{{0,120}}?\b{_WHAT}\b"
    rf"[^.;:,]{{0,120}}?)(?=\s*[.;:,]|{_CLAUSE})"
    rf"|(?:{_WE}\s*(?:are|is)\s+(?:primarily\s+|principally\s+|actively\s+)?|\b(?:are|is)\s+(?:primarily|principally)\s+)"
    r"(?P<b>(?:manufacturers?\s+of|engaged\s+in(?!\s+the\s+geograph)(?:\s+the\s+business\s+of)?)\s+[^.;:]{4,300}?)(?<!\sof)"
    rf"(?=\s*[.;:]|{_ENDS}|{_CLAUSE})"
    r"|(?:\b[Ww]e|\b[Oo]ur\s+Company)\s+(?:primarily\s+)?operates?\s+(?:[A-Z][\w&.’-]*(?:\s+[A-Z][\w&.’-]*){0,3},\s+)?"
    r"(?P<c>(?:an?|India[’'\s]*s)\s+[^.;:,]{4,120}?\b(?:platform|network|business|chain))\b)")
_SAYS_WHAT = re.compile(rf"\b{_WHAT}\b", re.I)
# A comma or a word like "across" that stands inside the phrase: "a supplier of control-intensive, critical-to-the-application
# electronic control units", "a company engaged across the value chain". Nothing that still ends so is a description.
_CUT_SHORT = re.compile(
    r"(?:\b(?:engaged|involved|with|of|for|in|an?|the|and|or|to|by)|-(?:intensive|critical|quality|end|class|based|driven|led|"
    r"focused|centric|grade|performance|value|scale|precision|specific|oriented|enabled|application))$")
_GOES_ON = re.compile(r"\s*,?\s*[^.;:,]{4,160}(?=[.;:,])")
_NOT_SAID = re.compile(r"\s*\([^()]*\)|(?<=[A-Za-z])\d{2}(?=\s)|(?<=[a-z]{3})\d{1,2}(?=[\s,])|\s*\([^()]*$")    # brackets, marks
_OVERVIEW = re.compile(r"\b(?:Overview|OVERVIEW|Introduction|INTRODUCTION|About\s+(?:our\s+Company|us)|"
                       r"Who\s+[Ww]e\s+[Aa]re|OUR\s+BUSINESS\s+OVERVIEW)\b(?!\s*[”\"]|\s+(?:of|on|and)\b)")
INDUSTRY_RULES = ("issuer.operates_in", "business.description")


def issuer_industry(pages: Iterable[TextPage], out: TextResult) -> None:
    if any(c.field_name == "issuer.industry" for c in out.candidates):
        return
    texts = [(p, reading_text(p.words)) for p in pages if p.section in ("Risk factors", "Our business")]
    business = [(p, rt) for p, rt in texts if p.section == "Our business"][:6]
    risks = [(p, rt) for p, rt in texts if p.section == "Risk factors"]
    if _named_industry(_OPERATES_IN, texts, out) or _what_it_is(business, out):
        return
    if not _named_industry(_ENGAGED_IN, texts, out):
        _what_it_is(risks, out)


def _named_industry(says: re.Pattern, texts: list[tuple[TextPage, ReadingText]], out: TextResult) -> bool:
    for page, rt in texts:
        for m in says.finditer(rt.text):
            words = m.group("ind")
            while (n := _ANY_INDUSTRY.match(words)):
                words = words[n.end():]
            if words.strip() and not _NO_INDUSTRY.search(words):
                at = m.start("ind") + len(m.group("ind")) - len(words)
                _add(out, rt, page.page_index, INDUSTRY_RULES[0], "issuer.industry", " ".join(words.split()),
                     m.group(), [(at, m.end("ind"))])
                return True
    return False


def _own_names(out: TextResult) -> re.Pattern:
    """How a sentence about the issuer starts: "We", "Our Company", or a name with the first word of its own."""
    name = next((c.value for c in out.candidates if c.field_name == "issuer.legal_name"), "")
    first, *more = [*name.split(), "", ""][:2]
    own = first if len(first) > 3 and first.casefold() not in {"india", "indian", "the", "shree", "shri", "hotel", "national"} \
        else f"{first} {more[0]}".strip()
    return re.compile(r"\b(?:we|(?:our|the)\s+company" + (rf"|{re.escape(own)}" if own else "") + r")\b", re.I)


def _what_it_is(texts: list[tuple[TextPage, ReadingText]], out: TextResult) -> bool:
    issuer = _own_names(out)
    for page, rt in texts:
        head = _OVERVIEW.search(rt.text) if page.section == "Our business" else None
        for m in _BUSINESS_IS.finditer(rt.text, head.end() if head else 0):
            g = m.lastgroup
            if not issuer.search(rt.text, max(m.start() - 60, 0), m.start(g)):
                continue                                                 # "There is a notable scarcity of retail stores"
            start, end = m.span(g)
            if _CUT_SHORT.search(rt.text, start, end) and (more := _GOES_ON.match(rt.text, end)):
                end = more.end()
            said = " ".join(_NOT_SAID.sub("", rt.text[start:end]).split())
            if _SAYS_WHAT.search(said) and not _CUT_SHORT.search(said):
                _add(out, rt, page.page_index, INDUSTRY_RULES[1], "issuer.industry", said, rt.text[start:end], [(start, end)])
                return True
    return False


# --- extraction ---------------------------------------------------------------------------------------------
def document_printed_date(pages: Iterable[TextPage]) -> tuple[date | None, int | None]:
    """The date the offer document prints on its cover ("Dated October 10, 2026") and the page it is on."""
    for p in pages:
        if p.section not in _COVER:
            continue
        text = reading_text(p.words).text
        m = _HEADLINE_DATE.search(text) or _DOC_DATE.search(text)
        if m:
            try:
                return _date(m.group("d")), p.page_index
            except Refused:
                return None, p.page_index
    return None, None


def _defined_name(pages: Iterable[TextPage]) -> str | None:
    """The issuer's name as its definition gives it ("“our Company” ... BLS Polymers Limited, a company incorporated
    under ..."), to tell the name on the cover from the capitals printed before it."""
    rule = next(r for r in RULES if r.name == "definitions.company")
    for p in pages:
        if p.section in rule.sections and (m := rule.pattern.search(reading_text(p.words).text)):
            return _without_alias(m.group("name"))
    return None


def _name_before_cin(name: str, text: str) -> re.Match | None:
    words = r"\s+".join(re.sub(r"[’']", "[’']", re.escape(w)) for w in name.split())
    return re.search(rf"(?<!\w)(?P<name>{words})\s+{_FORMER_NAME}(?:\d{{1,3}}\s+)?{_CIN_LABEL}{_CIN}", text, re.I | re.S)


def _dates_in_order(out: TextResult) -> None:
    """A refund or listing date that is not after the day the offer closes, or an anchor date that is not before the day
    it opens, is a misprint of the document (a timetable left in last year's dates): an issue, not a value."""
    opens = [c.value for c in out.candidates if c.field_name == "issue.bid_open"]
    closes = [c.value for c in out.candidates if c.field_name == "issue.bid_close"]
    for c in list(out.candidates):
        if c.field_name in ("issue.refund_date", "issue.listing_date"):
            wrong = [f"closes ({d:%d %b %Y})" for d in closes if c.value <= d]
        elif c.field_name == "issue.anchor_date":
            wrong = [f"opens ({d:%d %b %Y})" for d in opens if c.value >= d]
        else:
            continue
        if wrong:
            out.candidates.remove(c)
            out.issues.append(TextIssue(c.field_name, c.page_index, c.bbox, c.raw_text,
                                        f"{c.rule}: {c.raw_text!r} does not fit the day the offer {wrong[0]}"))


def _above_its_name(m: re.Match, group: str, rt: ReadingText) -> bool:
    """Whether a value read from a table's row stands wholly above the first word that names it. OCR may print the date
    of the row above after the label of the next one."""
    named = m.start(f"{group}_row") if f"{group}_row" in m.re.groupindex else m.start()
    (label, first), (at, value) = rt.cite([(named, named + 1)]), rt.cite([m.span(group)])
    return first is not None and value is not None and label == at and value[3] <= first[1]


def _apply(rule: Rule, m: re.Match, rt: ReadingText, page_index: int, out: TextResult, skip: set[str]) -> None:
    if rule.check and (reason := rule.check(m)):
        at, box = rt.cite([m.span()], page_index)
        for o in rule.outputs:
            out.issues.append(TextIssue(o.field_name, at, box, m.group(), reason))
        return
    for o in rule.outputs:
        raw = m.group(o.group)
        if raw is None or o.field_name in skip:
            continue
        spans = [m.span(g) for g in o.cite if g in m.re.groupindex and m.group(g)] or [m.span(o.group)]
        if rule.in_a_row and _above_its_name(m, o.group, rt):
            at, box = rt.cite(spans, page_index)
            out.issues.append(TextIssue(o.field_name, at, box, raw, f"{rule.name}: {raw!r} stands above the words that "
                                                                    f"name it: it belongs to another row"))
            continue
        try:
            value = o.convert(raw)
            if o.cite == ("names",):                   # list of names: cite each name's words, not the gaps
                spans = [(m.start(o.group) + a, m.start(o.group) + b) for a, b in companies(raw)]
        except Refused as e:
            at, box = rt.cite(spans, page_index)
            out.issues.append(TextIssue(o.field_name, at, box, raw, f"{rule.name}: {e}"))
            continue
        _add(out, rt, page_index, rule.name, o.field_name, value, raw, spans, o.unit(m) if o.unit else None, o.base_unit)


def _add(out: TextResult, rt: ReadingText, page_index: int, rule: str, field_name: str, value: Any, raw: str,
         spans: list[tuple[int, int]], unit: str | None = None, base_unit: str | None = None) -> None:
    at, box = rt.cite(spans, page_index)
    if box is not None:
        out.candidates.append(TextCandidate(field_name, value, re.sub(r"\s+", " ", raw).strip(), unit, base_unit, at,
                                            box, rule))


# The cover's offer table: "DETAILS OF THE OFFER TO THE PUBLIC | TYPE | FRESH ISSUE SIZE | OFFER FOR SALE SIZE | TOTAL
# OFFER SIZE | ELIGIBILITY" and one row of cells. A cell is "Not applicable", or shares and an amount in one of the
# printed forms: "Up to 12,174,046 Equity Shares of face value of ₹2 each aggregating up to ₹[●] million", "[●] Equity
# Shares ... aggregating up to ₹12,000.00 million", "Fresh issue of up to 12,30,000 Equity Shares ...", "Up to ₹4,000
# million".
_OFFER_TABLE = _rx(rf"DETAILS\s+OF\s+(?:THE\s+)?(?:PUBLIC\s+)?{_OFFER}(?:\s+TO\s+(?:THE\s+)?PUBLIC)?\s"
                   rf"|\bTYPE\s+(?=FRESH\s+ISSUE\s*(?:AND|&)\s+OFFER\s+FOR\s+SALE\s+TOTAL\s+{_OFFER}\s+SIZE)", re.I)
_KIND = _rx(r"(?:Fresh\s+(?:Issue|Offer)\s+(?:and|&|cum)\s+(?:an\s+)?Offer\s+(?:for|of)\s+Sale|Offer\s+for\s+Sale|Fresh\s+Issue"
            r"|Fresh\s+Offer|(?<!Fresh\s)Issue(?=\s+(?:up\s?to\s+)?(?:\d|\[)))\b", re.I)     # "Issue" alone: Scoda Tubes
_UNIT = rf"(?:{_spaced('million')}s?|{_spaced('lakh')}s?|{_spaced('crore')}s?)"
_AMOUNT = rf"(?:up\s?to\s+)?(?P<money>(?:{_RUPEE}\s?)?(?P<amt>\d[\d,]*(?:\.\d+)?|{_BLANK}){_MARKS}\s*(?P<unit>{_UNIT})){_MARKS}"
_DEFINED_AS = r"(?:(?:\s*of\s+our\s+Company)?\s*\(\s?[“\"]Equity\s+Shares?[”\"]\s?\))?"
_NIL_CELL = _rx(rf"[\s.,;]*(?P<nil>Not\s+{_spaced('Applicable')}|N\.?\s?A\.?|Nil|[-–—])(?=\s|$)", re.I)
_WRAPPED_COUNT = (r"\d{1,3}(?:,\d{2,3})*,(?:\d\s\d{2}|\d{2}\s\d)"
                  rf"(?=\s+{_spaced('Equity')})")                        # "3,86,80,0 / 00 Equity Shares" (Enviro Infra)
_SIZE_CELL = _rx(
    rf"[\s.,;]*(?:(?:Fresh\s+(?:Issue|Offer)|Offer\s+for\s+Sale|(?:Initial\s+Public\s+)?{_OFFER})\s+of\s+)?(?:up\s?to\s+)?(?P<n>{_WRAPPED_COUNT}|\d[\d,]*|{_BLANK}){_MARKS}\s+"
    rf"{_spaced('Equity')}\s+{_spaced('Shares')}(?:\s+(?:of|bearing|having))?(?:\s+(?P<fv_phrase>(?:face\s+value\s+(?:of\s+(?:up\s?to\s+)?)?|"
    rf"(?={_RUPEE}\s?\d+(?:\.\d+)?(?:\s?/-)?\s+each\b))(?P<fv>{_RUPEE}\s?\d+(?:\.\d+)?)))?(?:\s?/-)?{_DEFINED_AS}(?:\s*{_spaced('each')}(?:\s+Shares)?)?"
    rf"(?:\s+for\s+cash\s+at\s+a\s+price\s+of\s+{_RUPEE}\s?(?:\d[\d,]*(?:\.\d+)?|{_BLANK})\s+(?:each|per\s+Equity\s+Share)"
    rf"(?:\s*\([^()]{{0,120}}\))?)?{_DEFINED_AS}"
    rf"(?:,?\s*{_spaced('aggregating')}\s+(?:up\s?to\s+|to\s+)?{_AMOUNT})?", re.I)
_AMOUNT_CELL = _rx(rf"[\s.,;]*(?:(?:Fresh\s+(?:Issue|Offer)|Offer\s+for\s+Sale)\s+of\s+)?{_AMOUNT}", re.I)
# the last cell, before "The Offer is being made ..." (Credo)
_BLANK_CELL = _rx(rf"[\s.,;]*(?P<n>{_BLANK}){_MARKS}(?=\s+The\s+(?i:{_OFFER})\b)")
OFFER_RULE = "cover.offer_row"
_SCALE = {"m": 6, "l": 5, "c": 7}


def _cell(text: str, pos: int) -> re.Match | None:
    return next((m for rx in (_NIL_CELL, _SIZE_CELL, _AMOUNT_CELL, _BLANK_CELL) if (m := rx.match(text, pos))), None)


@dataclass(frozen=True)
class _Printed:
    """One count or amount of an offer cell, with its citation span and units."""
    value: Decimal
    shown: str
    span: tuple[int, int]
    unit: str | None
    base_unit: str


def _printed(cell: re.Match | None, group: str) -> _Printed | None:
    """The cell's count of shares (group n) or its amount in rupees (group amt); None where it prints none."""
    shown = _figure(cell, group) if cell is not None else None
    if not shown:
        return None
    if group == "n":
        return _Printed(_number(shown), shown, cell.span("n"), None, "shares")
    unit = re.sub(r"\s", "", cell.group("unit")).lower()
    return _Printed(_number(shown).scaleb(_SCALE[unit[0]]), shown, cell.span("money"), f"₹ {unit}", "INR")


def _figure(m: re.Match, group: str) -> str | None:
    """The cell's printed count or amount; None for "Not applicable", a blank [●] or a form without one."""
    got = re.sub(r"\s", "", m.groupdict().get(group) or "")
    return got if got and got[0].isdigit() else None


def offer_table(rt: ReadingText, out: TextResult) -> None:
    """Issue type, the fresh issue and the offer for sale as printed (a number of shares, an amount, or both) and
    the face value from the cover's offer table. The TYPE cell must fit the fresh issue and offer for sale cells,
    and the two counts, or the two amounts, the printed total, else an issue."""
    head = next((h for h in _OFFER_TABLE.finditer(rt.text) if _KIND.search(rt.text, h.end(), h.end() + 500)), None)
    if head is None:
        return
    for kind in _KIND.finditer(rt.text, head.end() - 1, head.end() + 600):
        before, after = rt.text[head.end() - 1:kind.start()], rt.text[kind.end():kind.end() + 12]
        if re.match(rf"\W*{_spaced('SIZE')}\b", after, re.I) or re.search(r"\bSIZE\s+OF\s+(?:THE\s+)?$", before, re.I):
            continue                                       # a column heading
        cells, pos = [], kind.end()
        while len(cells) < 3 and (c := _cell(rt.text, pos)):
            cells.append(c)
            pos = c.end()
        if len(cells) >= 2:
            break
    else:
        return
    if not re.search(r"OFFER\s+FOR\s+SALE", before, re.I) and len(cells) == 2:
        cells = [cells[0], None, cells[1]]                 # no offer for sale column: type, fresh issue, total
    elif not re.search(r"FRESH\s+(?:ISSUE|OFFER)", before, re.I) and len(cells) == 2 and "fresh" not in kind.group().lower():
        cells = [None, *cells]                             # no fresh issue column: type, offer for sale, total (Carraro)
    elif (o := re.search(r"OFFER\s+FOR\s+SALE", before, re.I)) and (f := re.search(r"FRESH\s+(?:ISSUE|OFFER)", before, re.I)) \
            and o.start() < f.start():
        cells[0], cells[1] = cells[1], cells[0]
    fresh, ofs, total = cells[0], cells[1], cells[2] if len(cells) > 2 else None
    shown = " ".join(kind.group().split())
    printed = {k: " ".join(c.group().split()) if c else "nothing" for k, c in (("fresh", fresh), ("ofs", ofs))}
    row, whole = "issue.type", [(kind.start(), pos)]
    has = {"fresh": fresh is not None and "nil" not in fresh.groupdict(), "ofs": ofs is not None and "nil" not in ofs.groupdict()}
    says = {"fresh": "fresh" in shown.lower() or shown.lower() == "issue", "ofs": "sale" in shown.lower()}
    names = {"fresh": "fresh issue", "ofs": "offer for sale"}
    if wrong := [k for k in ("fresh", "ofs") if has[k] != says[k]]:
        at, box = rt.cite(whole)
        for field_name in (row, "issue.ofs_shares" if has["ofs"] else "issue.fresh_issue_amount", "issue.face_value"):
            out.issues.append(TextIssue(field_name, at, box, rt.text[kind.start():pos], "; ".join(
                f"TYPE cell reads {shown!r} but the {names[k]} cell prints {printed[k]!r}" for k in wrong)))
        return
    _add(out, rt, 0, OFFER_RULE, row, _issue_type(shown), kind.group(), [kind.span(), (fresh or ofs).span()])
    for group, fresh_field, ofs_field, what in (
            ("n", "issue.fresh_issue_shares", "issue.ofs_shares", "shares"),
            ("amt", "issue.fresh_issue_amount", "issue.ofs_amount", "amounts")):
        got = {k: _printed(c, group) if has[k] else None for k, c in (("fresh", fresh), ("ofs", ofs))}
        both = [p for k, p in got.items() if has[k]]
        stated = _printed(total, group)
        adds_up = stated is None or not all(both) or sum(p.value for p in both) == stated.value
        for name, p in ((fresh_field, got["fresh"]), (ofs_field, got["ofs"])):
            if p is not None and adds_up:
                _add(out, rt, 0, OFFER_RULE, name, p.value, p.shown, [p.span], p.unit, p.base_unit)
            elif p is not None:
                at, box = rt.cite(whole)
                out.issues.append(TextIssue(name, at, box, rt.text[kind.start():pos],
                                            f"{OFFER_RULE}: the offer for sale and fresh issue {what} do not add up "
                                            f"to the total offer of {stated.shown}"))
    faces = [c for c in (fresh, ofs, total) if c is not None and c.groupdict().get("fv")]
    if faces:
        values = {_number(c.group("fv")) for c in faces}
        if len(values) == 1:
            _add(out, rt, 0, OFFER_RULE, "issue.face_value", values.pop(), faces[0].group("fv"),
                 [faces[0].span("fv_phrase")], "₹", "INR_per_share")
        else:
            at, box = rt.cite(whole)
            out.issues.append(TextIssue("issue.face_value", at, box, rt.text[kind.start():pos],
                                        f"{OFFER_RULE}: the cells print different face values"))


# "... COMPRISING OF A FRESH ISSUE OF UP TO [●] EQUITY SHARES, AGGREGATING UP TO ₹ 3,800.00 MILLION (THE "FRESH ISSUE")
# AND AN OFFER FOR SALE OF UP TO 3,500,000 EQUITY SHARES ...", in the cover's offer paragraph.
_BOTH_PARTS = _rx(r"\bCOMPRIS(?:ING|ES)\s+(?:OF\s+)?(?:AN?\s+|THE\s+)?(?=FRESH\s+(?:ISSUE|OFFER)\s+OF\b)", re.I)
_SECOND_PART = _rx(r"\bAND\s+(?:AN?\s+|THE\s+)?OFFER\s+FOR\s+SALE\s+(?:BY\s+(?:(?!\bOF\b)[^.]){2,90}?\s+)?OF\s+", re.I)
PARAGRAPH_RULE = "cover.offer_paragraph"


def offer_paragraph(rt: ReadingText, out: TextResult) -> None:
    """The type and size of an offer of both kinds from the cover's sentence, where its table gave nothing: a table whose
    columns run into each other (Knack). An offer of one kind does not say so there, and gives nothing."""
    if any(x.field_name == "issue.type" for x in (*out.candidates, *out.issues)):
        return
    for lead in _BOTH_PARTS.finditer(rt.text):
        fresh = _cell(rt.text, lead.end())
        then = _SECOND_PART.search(rt.text, fresh.end(), fresh.end() + 80) if fresh else None
        ofs = _cell(rt.text, then.end()) if then else None
        if ofs is None:
            continue
        _add(out, rt, 0, PARAGRAPH_RULE, "issue.type", "both", rt.text[lead.start():ofs.end()], [fresh.span(), ofs.span()])
        for cell, of_shares, of_amount in ((fresh, "issue.fresh_issue_shares", "issue.fresh_issue_amount"),
                                           (ofs, "issue.ofs_shares", "issue.ofs_amount")):
            for name, p in ((of_shares, _printed(cell, "n")), (of_amount, _printed(cell, "amt"))):
                if p is not None:
                    _add(out, rt, 0, PARAGRAPH_RULE, name, p.value, p.shown, [p.span], p.unit, p.base_unit)
        return


# Shares set aside before the category split, in the cover's offer paragraph: "a reservation of up to 14,000 Equity
# Shares ..., aggregating up to ₹[●] million, for subscription by Eligible Employees (the "Employee Reservation
# Portion")", as a number of shares or as an amount; a listed parent's shareholders may have a portion of their own.
# "The Offer less the Employee Reservation Portion is hereinafter referred to as the "Net Offer"" names what the
# split leaves out.
_RESERVED = _rx(r"\bRESERVATION\s+(?:OF\s+|(?=UP\s?TO\b))"
                rf"(?P<body>(?:(?!\bRESERVATION\s+(?:OF|UP\s?TO)\b|\bNET\s+{_OFFER}\b).){{10,520}}?)[“\"'‘(]\s*"
                r"(?P<who>[^”\"’“]{0,40}?RESERVATION\s+PORTION)", re.I)
_RESERVED_SUM = _rx(rf"{_spaced('aggregating')}\s+{_AMOUNT}", re.I)
_NET_OFFER = _rx(rf"\b(?P<phrase>{_OFFER},?\s+LESS\s+(?P<what>(?:(?!\bNET\s+{_OFFER}\b)[^.]){{5,170}}?RESERVATION\s+PORTION)"
                 rf"),?\s+(?:IS|ARE|SHALL|WILL)\b[^.]{{0,60}}?\bNET\s+{_OFFER}\b", re.I)
_NET_DEFINED = _rx(rf"\bNet\s+{_OFFER}[”\"]?\s+(?P<phrase>(?:The\s+)?{_OFFER},?\s+less\s+(?P<what>[^.]{{5,170}}?Reservation\s+"
                   r"Portion))\s*(?:\.|“|$)", re.I)
RESERVED_RULE, NET_RULE = "cover.reservation", "offer.net_offer"
_RESERVED_FOR = {"employee": "employees", "shareholder": "shareholders"}


def _set_aside(what: str) -> str:
    """Whose portions a "Net Offer" definition takes out: employees, shareholders, employees_and_shareholders, or
    other (a portion the calculations do not know, so no split is derived)."""
    portions = re.split(r"Reservation\s+Portion", what, flags=re.I)[:-1]
    who = [next((plural for word, plural in _RESERVED_FOR.items() if word in p.lower()), "other") for p in portions]
    return "other" if "other" in who or len(set(who)) != len(who) else "_and_".join(sorted(who))


def reservations(cover: ReadingText, texts: list[tuple[int, ReadingText]], out: TextResult) -> None:
    """The employee and shareholder reservations as printed on the cover, and what the Net Offer leaves out."""
    for m in _RESERVED.finditer(cover.text):
        who = next((w for w in _RESERVED_FOR if w in m.group("who").lower()), None)
        cell = _SIZE_CELL.match(cover.text, m.start("body")) or _AMOUNT_CELL.match(cover.text, m.start("body"))
        if who is None or cell is None:
            continue
        # the amount may stand after a bracket: "(constituting up to [●]% ...) aggregating up to ₹10.00 million" (SEDEMAC)
        sums = list(_RESERVED_SUM.finditer(cover.text, m.start("body"), m.end("body")))
        for group, name in (("n", f"issue.{who}_reservation_shares"), ("amt", f"issue.{who}_reservation_amount")):
            p = _printed(cell, group) or (_printed(sums[0], group) if group == "amt" and len(sums) == 1 else None)
            if p:
                _add(out, cover, 0, RESERVED_RULE, name, p.value, p.shown, [p.span], p.unit, p.base_unit)
    for page, rt in [(0, cover), *texts]:
        if m := (_NET_OFFER if rt is cover else _NET_DEFINED).search(rt.text):
            _add(out, rt, page, NET_RULE, "issue.reservations", _set_aside(m.group("what")), m.group("phrase"),
                 [m.span("phrase")])
            return


# The Net Offer's category split in the RHP's own sentences (SEBI ICDR Reg 6(1) or 6(2)): "not more than 50% of the
# Net Offer shall be available for allocation on a proportionate basis to Qualified Institutional Buyers", "not less
# than 75% of the Net Issue ...". Read only where the three shares are found together and add up to 100%.
_SHARE_OF = (
    rf"(?P<limit>not\s+(?:more|less)\s+than|at\s+least)\s+(?P<pct>\d{{1,2}}(?:\.\d+)?)\s?%\s+(?P<of>of\s+the\s+(?P<net>Net\s+)?"
    rf"{_OFFER})\s+"
    r"(?:shall|will|is|has\s+been)\s+(?:be\s+)?(?:made\s+)?(?:available\s+for\s+allocation|allocated|allotted|available)\s+"
    r"(?:on\s+a\s+(?:proportionate|discretionary)\s+basis\s+)?(?:only\s+)?to\s+(?:the\s+)?(?:all\s+)?"
)
_CATEGORY = {"issue.qib_pct": _rx(_SHARE_OF + r"(?:Qualified\s+Institutional|QIB)", re.I),
             "issue.nib_pct": _rx(_SHARE_OF + r"(?:Non\s?-?\s?Institutional|NIB|NII)", re.I),
             "issue.retail_pct": _rx(_SHARE_OF + r"(?:Retail|RIB|RII|(?P<sme>Individual\s+(?:Investors?|Bidders?)))", re.I)}
SPLIT_RULE = "offer.reservation"
_PORTION = re.compile(r"[“\"](?:QIB|Retail|Non[\s-]+Institutional)\s+Portion[”\"]\s+The\s+portion\b", re.I)
_RESERVATION_PORTION = re.compile(r"\bReserv(?:ation|ed)\s+Portion\b", re.I)


def category_split(texts: Iterable[tuple[int, ReadingText]], out: TextResult,
                   document: Iterable[tuple[int, ReadingText]] = ()) -> bool:
    """The QIB, non-institutional and retail shares of the Net Offer from the first passage that prints all three.
    A split printed "of the Offer" in all three, where no Net Offer is defined, sets nothing aside before it; nor does
    one "of the Net Offer" where the definitions say what each portion is and none is a Reservation Portion (Skyways)."""
    seen = None
    document = [rt.text for _, rt in document]
    for _, rt in texts:
        hits = {f: rx.search(rt.text) for f, rx in _CATEGORY.items()}
        if not all(hits.values()):
            continue
        shares = {f: _pct_cell(m.group("pct")) for f, m in hits.items()}
        if sum(shares.values()) != 1:
            seen = seen or (rt, hits, shares)
            continue
        for f, m in hits.items():
            if not m.groupdict().get("sme"):               # an SME issue's individual investors are not the retail category
                _add(out, rt, 0, SPLIT_RULE, f, shares[f], m.group("pct"), [m.span("pct")], None, "ratio")
        net = any(m.group("net") for m in hits.values())
        nothing = any(map(_PORTION.search, document)) and not any(map(_RESERVATION_PORTION.search, document))
        if not any(c.field_name == "issue.reservations" or c.rule == RESERVED_RULE for c in out.candidates) and (
                not net or nothing):
            first = min(hits.values(), key=lambda m: m.start())
            _add(out, rt, 0, NET_RULE, "issue.reservations", "none", first.group("of"), [first.span("pct"), first.span("of")])
        return True
    if seen:
        rt, hits, shares = seen
        for f, m in hits.items():
            at, box = rt.cite([m.span("pct")])
            out.issues.append(TextIssue(f, at, box, m.group("pct"), f"{SPLIT_RULE}: the three category shares add up "
                                        f"to {sum(shares.values()) * 100:f}% of the Net Offer, not 100%"))
    return False


# Names the cover prints in capitals are stored as the rest of the document prints them: "APPL Containers Limited",
# "Carlsberg A/S", "RA Hospitality Holdings (Cayman)".
_CASED = frozenset({"issuer.legal_name", "issuer.promoters", "issue.brlms", "issue.registrar"})


def _as_printed(name: str, texts: list[str]) -> str:
    words = [re.escape(w) for w in name.split()]
    if not words:
        return name
    rx = re.compile(r"(?<![\w])" + r"\s+".join(words) + r"(?![\w])", re.I)
    forms = Counter(" ".join(m.group().split()) for t in texts for m in rx.finditer(t))
    mixed = [(n, f) for f, n in forms.items() if f != f.upper() and f != f.lower() and f[:1].isupper()]
    return max(mixed)[1] if mixed else name


def _restore_case(out: TextResult, texts: list[str]) -> None:
    for k, c in enumerate(out.candidates):
        if c.field_name not in _CASED:
            continue
        names = c.value if isinstance(c.value, list) else [c.value]
        cased = [_as_printed(n, texts) if n == n.upper() or n not in c.raw_text else n for n in names]
        cased = list({n.casefold(): n for n in cased}.values())          # a logo's caption and the name beside it
        if cased != names:
            out.candidates[k] = replace(c, value=cased if isinstance(c.value, list) else cased[0])


def extract_document(doc_type: DocumentType | str, pages: Iterable[TextPage], *,
                     declared_date: date | None = None) -> TextResult:
    """Candidates from one document's pages (in page order). `declared_date` is used for "as on the date of this
    RHP" only when the cover prints no date."""
    doc_type = DocumentType(doc_type)
    pages = sorted(pages, key=lambda p: p.page_index)
    out = TextResult()
    offer_doc = doc_type in _OFFER_DOCS

    def step(field_name: str, read: Callable[[], Any]) -> None:
        out.issues += or_text_issue(read, field_name).issues

    printed, _ = document_printed_date(pages) if offer_doc else (None, None)
    doc_name = "RHP" if doc_type == DocumentType.RHP else doc_type.value.upper().replace("_", " ")
    doc_date = ((printed, f"{doc_name} date") if printed else
                (declared_date, "declared document date") if declared_date else None)
    rules = [r for r in RULES if doc_type in r.doc_types]
    cover = joined_text(p for p in pages if p.section in _COVER)
    disputed = False                                       # the cover's name is not the one the definitions give
    if cover.words:
        defined = _defined_name(pages) if offer_doc else None
        for rule in rules:
            found = {c.field_name for c in out.candidates}
            if rule.sections == _COVER and (m := rule.pattern.search(cover.text)) \
                    and not (rule.if_missing and all(o.field_name in found for o in rule.outputs)):
                if defined and "name" in m.re.groupindex:
                    exact = _name_before_cin(defined, cover.text)
                    m, disputed = exact or m, exact is None
                _apply(rule, m, cover, 0, out, found if rule.if_missing else set())
        if offer_doc:
            step("issue.type", lambda: offer_table(cover, out))
            step("issue.type", lambda: offer_paragraph(cover, out))
    rules = [r for r in rules if r.sections != _COVER]
    rules, fallbacks = [r for r in rules if not r.if_missing], [r for r in rules if r.if_missing]
    rating = offer_doc or doc_type == DocumentType.RATING_RATIONALE
    done: set[str] = set()
    texts: list[tuple[int, ReadingText]] = []
    for page in pages:
        now = [r for r in rules if (r.sections is None or page.section in r.sections)
               and (r.every_match or r.name not in done)]
        if not now and not rating:
            continue
        rt = reading_text(page.words)
        texts.append((page.page_index, rt))
        for rule in now:
            for m in rule.pattern.finditer(rt.text):
                _apply(rule, m, rt, page.page_index, out, set())
                if not rule.every_match:
                    done.add(rule.name)
                    break
        if rating:
            for m in _RATING_SENTENCE.finditer(rt.text):
                sentence = m.group("s")
                if re.search(r"\bIPO\s+grad", sentence, re.I):
                    continue
                if offer_doc and (_OF_ANOTHER.search(sentence) or len(set(_RATING_DAY.findall(sentence))) > 1):
                    continue                               # a subsidiary's rating, or a table of several: marked_ratings
                entries = _ratings(sentence, m.group("agency"), doc_date)
                if not entries:
                    continue
                stated = set()
                for e in entries:
                    if e["instrument"] is None:
                        e["instrument"], words = _rated_instrument(rt.text, m.start("s"), e["term"])
                        stated |= {words} - {None}
                box = rt.box([m.span("s")])
                if box:
                    out.candidates.append(TextCandidate(
                        "issuer.credit_rating", entries, re.sub(r"\s+", " ", sentence).strip(), None, None,
                        page.page_index, box, "rating.sentence", tuple(_RATED_NOTE + w for w in sorted(stated))))
    for rule in fallbacks:
        found = {c.field_name for c in out.candidates}
        if disputed and rule.name == "definitions.company":
            found = set()
        if all(o.field_name in found for o in rule.outputs):
            continue
        for page in pages:
            if rule.sections is _DEFINITIONS and page.page_index > _DEFINED_BY:
                break                                      # "“CIL” means Coal India Limited", in the articles at the end
            if rule.sections is None or page.section in rule.sections:
                rt = reading_text(page.words)
                if m := rule.pattern.search(rt.text):
                    _apply(rule, m, rt, page.page_index, out, found)
                    break
    if offer_doc:
        by_page = {p.page_index: p for p in pages}
        near = [(i, joined_text([by_page[i], *([by_page[i + 1]] if i + 1 in by_page else [])]))
                for i, rt in texts if _CATEGORY["issue.qib_pct"].search(rt.text)]
        step("issue.reservations", lambda: reservations(cover, texts, out))
        step("issue.qib_pct", lambda: category_split(near, out, texts))
        by_section = {p.page_index: p.section for p in pages}
        issuer = next((c.value for c in out.candidates if c.field_name == "issuer.legal_name"), None)
        rated = [i for i, rt in texts if by_section[i] != "Industry overview" and _MARKED_RATING.search(rt.text)]
        step("issuer.credit_rating", lambda: marked_ratings(
            ((i, joined_text(by_page[k] for k in (i - 1, i, i + 1) if k in by_page)) for i in rated), out, issuer,
            doc_date[0] if doc_date else None))
        step("issue.objects", lambda: offer_objects(
            (joined_text(by_page[k] for k in (p.page_index, p.page_index + 1) if k in by_page) for p in pages
             if p.section == "Objects of the offer"), out))
        step("issuer.industry", lambda: issuer_industry(pages, out))
        step("issuer.promoters", lambda: _promoters_by_short_name(out))
        step("issue.bid_open", lambda: _dates_in_order(out))
        step("issuer.legal_name", lambda: _restore_case(out, [rt.text for _, rt in texts]))
    return out


def load_pages(session: Session, storage: Storage, document: Document) -> list[TextPage]:
    """Classified pages with their stored word boxes: text-layer pages and OCR'd pages (s2_parse/ocr.py)."""
    pages = session.scalars(select(Page).where(Page.document_id == document.id).order_by(Page.page_index)).all()
    out = []
    for p in pages:
        if not p.words_storage_key or not (p.has_text_layer or p.ocr_engine):
            continue
        body = json.loads(storage.get(p.words_storage_key))
        out.append(TextPage(p.page_index, p.section, [tuple(w) for w in body["words"]]))
    return out


def dedupe_key(checksum: str, c: TextCandidate, code_version: str = CODE_VERSION) -> str:
    """One candidate per document, field, page, box and rule, per code version."""
    parts = [checksum, c.field_name, str(c.page_index), repr(c.bbox), c.rule, code_version]
    return hashlib.sha256("|".join(parts).encode()).hexdigest()


def _stored_value(v: Any) -> Any:
    if isinstance(v, list):
        return [dict(x) if isinstance(x, dict) else x for x in v]
    return v


def store_candidates(session: Session, case_id: Any, document: Document, result: TextResult, *,
                     code_version: str = CODE_VERSION, action: str = "document.text_fields_read") -> list[FieldCandidate]:
    """Append the candidates not stored before, cited with the page's printed label and section; audit the read.
    Issues are kept in the audit event's summary and raised as exceptions by s5_validate. Other text-layer readers
    (anchor.py) store through here with their own code version and audit action."""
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
            case_id=case_id, field_name=c.field_name, reporting_basis=ReportingBasis.NOT_APPLICABLE,
            raw_text=c.raw_text, unit_as_printed=c.unit_as_printed, base_unit=c.base_unit,
            table_header_path=[c.rule], code_version=code_version, dedupe_key=key,
            created_by=ACTOR, source_document_id=document.id, page_index=c.page_index,
            page_label=page.printed_label if page else None, section=page.section if page else None,
            bbox=list(c.bbox), note="; ".join(c.notes) or None,
            method=ExtractionMethod.OCR if page is not None and page.ocr_engine else ExtractionMethod.TEXT)
        fc.value = _stored_value(c.value)
        session.add(fc)
        added.append(fc)
    session.flush()
    if added or result.issues:
        append_event(session, actor=ACTOR, action=action, record_type="document",
                     record_id=document.id, source_document_id=document.id,
                     after_value={"candidates": len(added), "skipped_as_stored": len(keys) - len(added),
                                  "fields": sorted({c.field_name for c in result.candidates}),
                                  "issues": [{"field": i.field_name, "page_index": i.page_index, "raw_text": i.raw_text,
                                              "reason": i.reason} for i in result.issues],
                                  "code_version": code_version})
    return added
