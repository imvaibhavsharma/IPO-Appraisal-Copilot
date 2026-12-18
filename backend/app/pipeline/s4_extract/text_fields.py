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
  A rating's instrument, outlook or date that the sentence does not print is null (R1 then gives Manual review);
  "As on the date of this RHP" dates it by the document's own printed date ("Dated October 10, 2026").
- Promoter and promoter group post-offer shares (promoter_post_offer): the RHP prints them as [●]; the price band
  ad prints one row per promoter (A) and promoter group member (B), at both ends of the band, assuming full
  subscription, with no total. Code sums the printed rows (approved 13 Dec 2026), only when every row is the
  same at both ends and the rows' pre-offer shares add up to the RHP's printed promoter and promoter group
  total; otherwise nothing is stored and the reason is an issue. Run once the RHP figure is resolved.
- Shares offered by the promoters and the promoter group (promoter_offered): the RHP cover's offer sentence
  names each selling shareholder's "UP TO <n> EQUITY SHARES ... BY <name>" and labels the groups ("(COLLECTIVELY
  REFERRED TO AS THE "PROMOTER SELLING SHAREHOLDERS")", "(THE "PROMOTER GROUP SELLING SHAREHOLDER")"). Code sums
  the promoter and promoter group items, only when every item has a label and all items add up to the offer for
  sale shares; the post-offer promoter holding is then derived (s6 promoter_post_shares_derived), so a scanned
  ad whose OCR misreads the rows does not leave it missing.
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
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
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

CODE_VERSION = "text_fields.1"
ACTOR = "system:s4_extract"
Box = tuple[float, float, float, float]

_OFFER_DOCS = frozenset({DocumentType.RHP, DocumentType.DRHP, DocumentType.RHP_ADDENDUM})
_AD = frozenset({DocumentType.PRICE_BAND_AD_EN, DocumentType.PRICE_BAND_AD_HI})   # the Hindi paper's ad prints the same terms
_COVER = frozenset({"Cover page"})

_MONTHS = "january|february|march|april|may|june|july|august|september|october|november|december"
DATE = rf"(?i:(?:{_MONTHS})\s+\d{{1,2}}(?:,\s*|\s+)\d{{4}}|\d{{1,2}}\s+(?:{_MONTHS}),?\s+\d{{4}})"
_WEEKDAY = r"(?:(?:mon|tues|wednes|thurs|fri|satur|sun)day,?\s+)?"
_RUPEE = r"(?:₹|`|Rs\.?|INR)"
_NAME = r"(?:[A-Z][\w&.'’-]*\s+)+?(?:Private\s+)?Limited"       # a company name as printed: "KFin Technologies Limited"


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


# --- reading text with word boxes ---------------------------------------------------------------------------
@dataclass(frozen=True)
class ReadingText:
    text: str
    starts: list[int]                           # character offset of each word
    words: list[tuple]

    def words_in(self, start: int, end: int) -> list[tuple]:
        return [w for w, s in zip(self.words, self.starts, strict=True) if s < end and s + len(w[4]) > start]

    def box(self, spans: Iterable[tuple[int, int]]) -> Box | None:
        ws = [w for a, b in spans if a < b for w in self.words_in(a, b)]
        if not ws:
            return None
        return (round(min(w[0] for w in ws), 1), round(min(w[1] for w in ws), 1),
                round(max(w[2] for w in ws), 1), round(max(w[3] for w in ws), 1))


def reading_text(words: list[tuple]) -> ReadingText:
    """Words in the text layer's order, one space between them."""
    parts, starts, pos = [], [], 0
    kept = [w for w in words if str(w[4]).strip()]
    for w in kept:
        starts.append(pos)
        parts.append(str(w[4]))
        pos += len(str(w[4])) + 1
    return ReadingText(" ".join(parts), starts, kept)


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


def _name(raw: str) -> str:
    """A name printed in capitals on the cover is stored in title case ("TONBO IMAGING INDIA LIMITED" ->
    "Tonbo Imaging India Limited"); the raw text keeps the capitals."""
    raw = re.sub(r"\s+", " ", raw).strip()
    if raw != raw.upper():
        return raw
    small = {"of", "and", "the", "for", "in"}
    words = raw.lower().split(" ")
    return " ".join(w if i and w in small else w[:1].upper() + w[1:] for i, w in enumerate(words))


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


def _company_names(raw: str) -> list[str]:
    """Company names ending in Limited, in printed order; a former name ("formerly known as ...") is not one."""
    out: list[str] = []
    for m in re.finditer(_NAME, raw):
        if re.search(r"formerly\s+known\s+as\s*$", raw[max(0, m.start() - 30):m.start()], re.I):
            continue
        name = re.sub(r"\s+", " ", m.group()).strip()
        if name not in out:
            out.append(name)
    if not out:
        raise Refused(f"no company name in {raw!r}")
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


def _rx(pattern: str, flags: int = 0) -> re.Pattern:
    return re.compile(pattern, flags | re.S)


def _issue_type_check(m: re.Match) -> str | None:
    kind, fresh = m.group("type").lower(), m.group("fresh").lower()
    no_fresh = fresh in {"not applicable", "nil", "na", "n.a."}
    if "fresh" not in kind and not no_fresh:
        return f"TYPE cell reads {m.group('type')!r} but the fresh issue cell prints {m.group('fresh')!r}"
    if "fresh" in kind and no_fresh:
        return f"TYPE cell reads {m.group('type')!r} but the fresh issue cell reads {m.group('fresh')!r}"
    return None


def _issue_type(raw: str) -> str:
    low = re.sub(r"\s+", " ", raw).lower()
    if "fresh" in low and "offer for sale" in low:
        return "both"
    return "fresh" if "fresh" in low else "ofs"


def _rupee(m: re.Match) -> str | None:
    return "₹"


_OCR_RUPEE = r"[$%#](?=\s?\d)"                  # the rupee sign as OCR of a scanned ad reads it


def _ocr_amount(raw: str) -> Decimal:
    """An amount whose rupee sign OCR read as "$", "%" or "#" ("$65"): the glyph dropped, then parsed."""
    return _number(re.sub(r"^\s*[$%#]\s?", "", raw))


def _upper_names(raw: str) -> list[str]:
    """Names printed in capitals, "ANKIT KUMAR, ARVIND KONDANGI LAKSHMIKUMAR AND CECILIA D’SOUZA", in title case."""
    parts = re.split(r"\s*,\s*(?:AND\s+)?|\s+AND\s+", " ".join(raw.split()))
    return [p.title() for p in parts if p.strip()]


def _address(raw: str) -> str:
    """An address as printed on one line; an Indian PIN printed in two groups ("560 034") joined."""
    return re.sub(r"\b(\d{3})\s(\d{3})\b", r"\1\2", " ".join(raw.split())).strip(" ,")


def _pct_cell(raw: str) -> Decimal:
    """A percentage printed in a column headed "%" (no sign in the cell): 18.57 -> 0.1857."""
    return _number(raw).scaleb(-2)


def _same_shares_check(m: re.Match) -> str | None:
    held, total = m.group("held").replace(",", ""), m.group("total").replace(",", "")
    return None if held == total else (f"fully paid-up shares (IV) {m.group('held')} differs from total shares "
                                      f"held (VII) {m.group('total')}")


RULES: tuple[Rule, ...] = (
    Rule("cover.name_cin", _OFFER_DOCS, _COVER,
         _rx(r"(?<![\w])(?P<name>[A-Z][A-Z&.'’()-]*(?:\s+[A-Z][A-Z&.'’()-]*)*?\s+(?:LIMITED|LTD\.?))\s+"
             r"(?i:CORPORATE\s+IDENTITY\s+NUMBER)\s*:?\s*(?P<cin>[LU]\d{5}[A-Z]{2}\d{4}[A-Z]{3}\d{6})"),
         (Output("issuer.legal_name", "name", _name), Output("issuer.cin", "cin", str))),
    Rule("cover.offer_row", _OFFER_DOCS, _COVER,
         _rx(r"DETAILS\s+OF\s+THE\s+OFFER\s+TO\s+PUBLIC.{0,400}?"
             r"(?P<type>Fresh\s+Issue\s+and\s+Offer\s+for\s+Sale|Offer\s+for\s+Sale|Fresh\s+Issue)\s+"
             r"(?P<fresh>Not\s+applicable|Nil|NA|N\.A\.|Up\s+to\s+.{1,160}?million)\s+"
             rf"(?P<ofs>Not\s+applicable|Nil|Up\s+to\s+(?P<ofs_n>[\d,]+)\s+Equity\s+Shares\s+of\s+"
             rf"(?P<fv_phrase>face\s+value\s+of\s+(?P<fv>{_RUPEE}\s?\d+(?:\.\d+)?))\s+each)"),
         (Output("issue.type", "type", _issue_type, cite=("type", "fresh")),
          Output("issue.ofs_shares", "ofs_n", _number, base_unit="shares"),
          Output("issue.face_value", "fv", _number, cite=("fv_phrase",), base_unit="INR_per_share", unit=_rupee)),
         check=_issue_type_check),
    # The same row where each cell spells out its issue ("Fresh issue of up to 12,30,000 Equity Shares ... lakhs",
    # "Offer for Sale of up to 25,15,000 Equity Shares of face value of ₹10 each ..."), as in the APPL Containers RHP.
    Rule("cover.offer_row_spelt", _OFFER_DOCS, _COVER,
         _rx(r"DETAILS\s+OF\s+THE\s+OFFER\s+TO\s+(?:THE\s+)?PUBLIC.{0,400}?"
             r"(?P<type>Fresh\s+Issue\s+and\s+Offer\s+for\s+Sale|Offer\s+for\s+Sale|Fresh\s+Issue)\s+"
             r"(?P<fresh>Not\s+applicable|Nil|NA|N\.A\.|Fresh\s+issue\s+of\s+up\s+to\s+[\d,]+\s+Equity\s+Shares"
             r".{1,160}?(?:lakhs?|million|crores?))\s+"
             rf"(?P<ofs>Not\s+applicable|Nil|Offer\s+for\s+Sale\s+of\s+up\s+to\s+(?P<ofs_n>[\d,]+)\s+Equity\s+Shares\s+of\s+"
             rf"(?P<fv_phrase>face\s+value\s+of\s+(?P<fv>{_RUPEE}\s?\d+(?:\.\d+)?))\s+each)"),
         (Output("issue.type", "type", _issue_type, cite=("type", "fresh")),
          Output("issue.ofs_shares", "ofs_n", _number, base_unit="shares"),
          Output("issue.face_value", "fv", _number, cite=("fv_phrase",), base_unit="INR_per_share", unit=_rupee)),
         check=_issue_type_check),
    Rule("cover.calendar", _OFFER_DOCS | _AD, None,
         _rx(rf"ANCHOR\s+INVESTOR\s+BIDDING\s+DATE\s*:?\s*{_WEEKDAY}(?P<anchor>{DATE}).{{0,40}}?"
             rf"BID/OFFER\s+OPENS\s+ON\s*:?\s*{_WEEKDAY}(?P<open>{DATE}).{{0,40}}?"
             rf"BID/OFFER\s+CLOSES\s+ON\s*(?:\(\d\))?\s*:?\s*{_WEEKDAY}(?P<close>{DATE})", re.I),
         (Output("issue.anchor_date", "anchor", _date), Output("issue.bid_open", "open", _date),
          Output("issue.bid_close", "close", _date))),
    # The Net Offer's category split (SEBI ICDR Reg 6): the ad's banner "QIB PORTION: NOT MORE THAN 50% OF THE NET
    # OFFER | NON-INSTITUTIONAL PORTION: NOT LESS THAN 15% ... | RETAIL PORTION: NOT LESS THAN 35% ..." and the
    # RHP's own sentences ("not more than 50% of the Net Offer shall be available for allocation ... to Qualified
    # Institutional Buyers"; Tonbo PDF page 2). Stored as ratios.
    Rule("ad.reservation", _AD, None,
         _rx(r"QIB\s+PORTION\s*:?\s*NOT\s+MORE\s+THAN\s+(?P<qib>\d{1,2}(?:\.\d+)?)\s?%\s+OF\s+THE\s+NET\s+OFFER\s*\|?\s*"
             r"NON-INSTITUTIONAL\s+PORTION\s*:?\s*NOT\s+LESS\s+THAN\s+(?P<nib>\d{1,2}(?:\.\d+)?)\s?%\s+OF\s+THE\s+NET\s+OFFER\s*\|?\s*"
             r"RETAIL\s+PORTION\s*:?\s*NOT\s+LESS\s+THAN\s+(?P<retail>\d{1,2}(?:\.\d+)?)\s?%\s+OF\s+THE\s+NET\s+OFFER", re.I),
         (Output("issue.qib_pct", "qib", _pct_cell, base_unit="ratio"),
          Output("issue.nib_pct", "nib", _pct_cell, base_unit="ratio"),
          Output("issue.retail_pct", "retail", _pct_cell, base_unit="ratio"))),
    Rule("offer.reservation", _OFFER_DOCS, None,
         _rx(r"not\s+more\s+than\s+(?P<qib>\d{1,2}(?:\.\d+)?)\s?%\s+of\s+the\s+Net\s+Offer\s+shall\s+be\s+available\s+for\s+"
             r"allocation\s+(?:on\s+a\s+proportionate\s+basis\s+)?to\s+(?:Qualified\s+Institutional\s+Buyers|QIBs).{0,2500}?"
             r"not\s+less\s+than\s+(?P<nib>\d{1,2}(?:\.\d+)?)\s?%\s+of\s+the\s+Net\s+Offer\s+shall\s+be\s+available\s+for\s+"
             r"allocation\s+to\s+(?:Non-Institutional|NIBs).{0,1500}?"
             r"not\s+less\s+than\s+(?P<retail>\d{1,2}(?:\.\d+)?)\s?%\s+of\s+the\s+Net\s+Offer\s+shall\s+be\s+available\s+for\s+"
             r"allocation\s+to\s+(?:Retail|RIBs)", re.I),
         (Output("issue.qib_pct", "qib", _pct_cell, base_unit="ratio"),
          Output("issue.nib_pct", "nib", _pct_cell, base_unit="ratio"),
          Output("issue.retail_pct", "retail", _pct_cell, base_unit="ratio"))),
    # NSE's issue information page: "Symbol TONBO Issue Period 15-Oct-2026 to 19-Oct-2026".
    Rule("nse.symbol", frozenset({DocumentType.OFFICIAL_FILING}), None,
         _rx(r"\bSymbol\s*:?\s*(?P<sym>[A-Z][A-Z0-9&-]{1,19})\s+Issue\s+Period\b"),
         (Output("issuer.nse_symbol", "sym", str),)),
    Rule("timetable", _OFFER_DOCS | _AD, None,
         _rx(rf"Initiation\s+of\s+refunds.{{0,120}}?On\s+or\s+about\s+{_WEEKDAY}(?P<refund>{DATE}).{{0,300}}?"
             rf"Commencement\s+of\s+trading\s+of\s+the\s+Equity\s+Shares\s+on\s+the\s+Stock\s+Exchanges\s+"
             rf"On\s+or\s+about\s+{_WEEKDAY}(?P<listing>{DATE})", re.I),
         (Output("issue.refund_date", "refund", _date), Output("issue.listing_date", "listing", _date))),
    # The cover's header row "REGISTERED OFFICE | CORPORATE OFFICE | CONTACT PERSON | TELEPHONE AND E-MAIL |
    # WEBSITE" followed by the cells in that order: the first address, up to its "India", is the registered office.
    Rule("cover.registered_office", _OFFER_DOCS, _COVER,
         _rx(r"REGISTERED\s+OFFICE\s+(?:CORPORATE\s+OFFICE\s+)?CONTACT\s+PERSON.{0,60}?WEBSITE\s+"
             r"(?P<office>[^:]{10,300}?,\s*India)\b"),
         (Output("issuer.registered_office", "office", _address),)),
    Rule("cover.promoters", _OFFER_DOCS, _COVER,
         _rx(r"(?:OUR\s+PROMOTERS?\s*:|THE\s+PROMOTERS?\s+OF\s+OUR\s+COMPANY\s+(?:ARE|IS))\s*"
             r"(?P<names>[A-Z][A-Z .,’'&-]+?)\s+DETAILS\s+OF\s+THE\s+OFFER"),
         (Output("issuer.promoters", "names", _upper_names),)),
    # The opening sentence of Objects of the Offer, as printed (an offer for sale: "to achieve the benefits of
    # listing ... and for the Offer for Sale ..."). A fresh issue's objects table is the LLM extractor's.
    Rule("objects.lead", _OFFER_DOCS, frozenset({"Objects of the offer"}),
         _rx(r"The\s+objects\s+of\s+the\s+Offer\s+are\s+to\s+(?P<objects>[^.]{10,400}?)\.(?=\s|$)"),
         (Output("issue.objects", "objects", lambda s: " ".join(s.split())),)),
    Rule("cover.listing", _OFFER_DOCS, _COVER,
         _rx(r"proposed\s+to\s+be\s+listed\s+on\s+the\s+Stock\s+Exchanges?,?\s+being\s+"
             r"(?P<ex>.{1,200}?(?:Limited|NSE|BSE))\s*(?:\(“?\"?\w+”?\"?(?:,\s+and\s+together.{0,60}?)?\))?\s*\."),
         (Output("issue.listing_exchanges", "ex", _exchanges),)),
    Rule("ad.listing", _AD, None,
         _rx(r"LISTED\s+ON\s+THE\s+(?:MAIN\s+BOARD\s+OF\s+)?(?:THE\s+)?(?P<ex>(?:BSE|NSE)(?:\s+AND\s+(?:BSE|NSE))?)",
             re.I),
         (Output("issue.listing_exchanges", "ex", _exchanges),)),
    Rule("cover.brlms", _OFFER_DOCS, _COVER,
         _rx(r"NAME\s+AND\s+LOGO\s+OF\s+THE\s+BOOK\s+RUNNING\s+LEAD\s+MANAGERS?.{0,80}?E-MAIL\s+"
             r"(?P<brlms>.+?)\s+REGISTRAR\s+TO\s+THE\s+OFFER"),
         (Output("issue.brlms", "brlms", _company_names, cite=("names",)),)),
    Rule("cover.registrar", _OFFER_DOCS, _COVER,
         _rx(rf"REGISTRAR\s+TO\s+THE\s+OFFER.{{0,120}}?E-MAIL\s+(?P<registrar>{_NAME})"),
         (Output("issue.registrar", "registrar", lambda s: re.sub(r"\s+", " ", s).strip()),)),
    Rule("ad.price_band", _AD, None,
         _rx(rf"PRICE\s+BAND\s*:\s*(?P<lower>{_RUPEE}\s?[\d,]+(?:\.\d+)?)\s+TO\s+(?P<upper>{_RUPEE}\s?[\d,]+(?:\.\d+)?)"
             rf"\s+PER\s+EQUITY\s+SHARE(?:\s+BEARING\s+(?P<fv_phrase>FACE\s+VALUE\s+OF\s+(?P<fv>{_RUPEE}\s?\d+(?:\.\d+)?)))?",
             re.I),
         (Output("issue.price_band_lower", "lower", _number, base_unit="INR_per_share", unit=_rupee),
          Output("issue.price_band_upper", "upper", _number, base_unit="INR_per_share", unit=_rupee),
          Output("issue.face_value", "fv", _number, cite=("fv_phrase",), base_unit="INR_per_share", unit=_rupee))),
    # "*Offer size has been calculated considering the employee discount of ₹65 per Equity Share" (the ad; the RHP
    # prints [●]).
    Rule("ad.employee_discount", _AD, None,
         _rx(rf"employee\s+discount\s+of\s+(?P<disc>(?:{_RUPEE}|{_OCR_RUPEE})\s?[\d,]+(?:\.\d+)?)\s+per\s+Equity\s+"
             r"Share", re.I),
         (Output("issue.employee_discount", "disc", _ocr_amount, base_unit="INR_per_share", unit=_rupee),)),
    # "THE PRICE TO EARNINGS (P/E RATIO) BASED ON DILUTED EPS FOR FISCAL 2026 FOR THE COMPANY AT THE UPPER END OF
    # THE PRICE BAND IS 78.83 TIMES AND AT THE LOWER END OF THE PRICE BAND IS 74.89 TIMES" (the ad's risk box).
    Rule("ad.pe_printed", _AD, None,
         _rx(r"PRICE\s+TO\s+EARNINGS\s+\(P/E\s+RATIO\)\s+BASED\s+ON\s+DILUTED\s+EPS\s+FOR\s+FISCAL\s+\d{4}\s+FOR\s+THE\s+"
             r"COMPANY\s+AT\s+THE\s+UPPER\s+END\s+OF\s+THE\s+PRICE\s+BAND\s+IS\s+(?P<upper>\d+(?:\.\d+)?)\s+TIMES\s+AND\s+"
             r"AT\s+THE\s+LOWER\s+END\s+OF\s+THE\s+PRICE\s+BAND\s+IS\s+(?P<lower>\d+(?:\.\d+)?)\s+TIMES", re.I),
         (Output("valuation.pe_printed_upper", "upper", _number, base_unit="x"),
          Output("valuation.pe_printed_lower", "lower", _number, base_unit="x"))),
    Rule("ad.lot_size", _AD, None,
         _rx(r"BIDS\s+CAN\s+BE\s+MADE\s+FOR\s+A\s+MINIMUM\s+OF\s+(?P<lot>[\d,]+)\s+EQUITY\s+SHARES", re.I),
         (Output("issue.lot_size", "lot", _number, base_unit="shares"),)),
    # "The wholly owned subsidiaries, Tonbo Systems Pty Ltd and Tonbo LLC, were incorporated ...": the definite
    # list of the group's subsidiaries, all wholly owned, so non-controlling interests are nil. Only this
    # wording in the restated financial information; anything weaker gives nothing (PAT attributable stays missing).
    Rule("financials.wholly_owned", _OFFER_DOCS, frozenset({"Restated financial information"}),
         _rx(r"(?P<phrase>\bThe\s+wholly\s+owned\s+subsidiaries,\s+(?P<names>[A-Z][^,.;]{2,80}?(?:,\s+[A-Z][^,.;]{2,80}?)*"
             r"(?:,?\s+and\s+[A-Z][^,.;]{2,80}?)?),\s+were\s+incorporated)"),
         (Output("issuer.subsidiaries_wholly_owned", "phrase", lambda _: "yes"),)),
    Rule("capital.pre_issue_shares", _OFFER_DOCS, frozenset({"Capital structure"}),
         _rx(r"ISSUED,?\s+SUBSCRIBED\s+AND\s+PAID[- ]UP\s+(?:EQUITY\s+)?SHARE\s+CAPITAL\s+BEFORE\s+THE\s+(?:OFFER|ISSUE)"
             r"\s+(?:\d\.\s+)?(?P<shares>[\d,]+)\s+Equity\s+Shares"),
         (Output("shareholding.pre_issue_shares", "shares", _number, base_unit="shares"),)),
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
         _rx(r"(?P<label>\(A\)\s+Promoters?\s+(?:and|&)\s+Promoter\s+Group)\s+\d{1,3}\s+(?P<held>[\d,]+)\s+"
             r"(?:-\s+){2}(?P<total>[\d,]+)\s+(?P<pct>\d{1,3}\.\d{1,2})(?![\d.])"),
         (Output("shareholding.promoter_pre_pct", "pct", _pct_cell, cite=("label", "pct"), base_unit="ratio"),
          Output("shareholding.promoter_pre_shares", "held", _number, cite=("label", "held"), base_unit="shares")),
         check=_same_shares_check),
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


def promoter_offered(pages: Iterable[TextPage], *, ofs_shares: Decimal | None) -> TextResult:
    """Shares the promoters and the promoter group offer for sale, from the RHP cover's offer sentence: one
    candidate, or an issue saying why there is none. ofs_shares is the resolved offer for sale share count."""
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
                (re.compile(r"\bnon-convertible\s+debentures\b|\bNCDs?\b", re.I), "{term}-term debentures"),
                (re.compile(r"\bcommercial\s+paper\b", re.I), "{term}-term commercial paper"),
                (re.compile(r"\bissuer\s+rating\b", re.I), "issuer")]
_AS_ON_DOC = re.compile(r"\bas\s+on\s+the\s+date\s+of\s+this\s+(?P<doc>RHP|Red\s+Herring\s+Prospectus|DRHP|Draft\s+"
                        r"Red\s+Herring\s+Prospectus|Prospectus)\b", re.I)
_RATING_DATE = re.compile(rf"\b(?:dated|on|as\s+on|as\s+of)\s+(?P<d>{DATE})", re.I)
_DOC_DATE = re.compile(rf"^.{{0,400}}?\bDated\s*:?\s*(?P<d>{DATE})", re.S)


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


# --- extraction ---------------------------------------------------------------------------------------------
def document_printed_date(pages: Iterable[TextPage]) -> tuple[date | None, int | None]:
    """The date the offer document prints on its cover ("Dated October 10, 2026") and the page it is on."""
    for p in pages:
        if p.section not in _COVER:
            continue
        m = _DOC_DATE.search(reading_text(p.words).text)
        if m:
            try:
                return _date(m.group("d")), p.page_index
            except Refused:
                return None, p.page_index
    return None, None


def _apply(rule: Rule, m: re.Match, rt: ReadingText, page: TextPage, out: TextResult) -> None:
    if rule.check and (reason := rule.check(m)):
        for o in rule.outputs:
            out.issues.append(TextIssue(o.field_name, page.page_index, rt.box([m.span()]), m.group(), reason))
        return
    for o in rule.outputs:
        raw = m.group(o.group)
        if raw is None:
            continue
        spans = [m.span(g) for g in o.cite if g in m.re.groupindex and m.group(g)] or [m.span(o.group)]
        if o.cite == ("names",):                       # list of names: cite each name's words, not the gaps
            spans = [(m.start(o.group) + n.start(), m.start(o.group) + n.end()) for n in re.finditer(_NAME, raw)
                     if not re.search(r"formerly\s+known\s+as\s*$", raw[max(0, n.start() - 30):n.start()], re.I)]
        box = rt.box(spans)
        try:
            value = o.convert(raw)
        except Refused as e:
            out.issues.append(TextIssue(o.field_name, page.page_index, box, raw, f"{rule.name}: {e}"))
            continue
        if box is None:
            continue
        out.candidates.append(TextCandidate(o.field_name, value, re.sub(r"\s+", " ", raw).strip(),
                                            o.unit(m) if o.unit else None, o.base_unit, page.page_index, box,
                                            rule.name))


def extract_document(doc_type: DocumentType | str, pages: Iterable[TextPage], *,
                     declared_date: date | None = None) -> TextResult:
    """Candidates from one document's pages (in page order). `declared_date` is used for "as on the date of this
    RHP" only when the cover prints no date."""
    doc_type = DocumentType(doc_type)
    pages = sorted(pages, key=lambda p: p.page_index)
    out = TextResult()
    printed, _ = document_printed_date(pages) if doc_type in _OFFER_DOCS else (None, None)
    doc_name = "RHP" if doc_type == DocumentType.RHP else doc_type.value.upper().replace("_", " ")
    doc_date = ((printed, f"{doc_name} date") if printed else
                (declared_date, "declared document date") if declared_date else None)
    done: set[str] = set()
    for page in pages:
        rules = [r for r in RULES if doc_type in r.doc_types and (r.sections is None or page.section in r.sections)
                 and (r.every_match or r.name not in done)]
        rating = doc_type in _OFFER_DOCS | {DocumentType.RATING_RATIONALE}
        if not rules and not rating:
            continue
        rt = reading_text(page.words)
        for rule in rules:
            for m in rule.pattern.finditer(rt.text):
                _apply(rule, m, rt, page, out)
                if not rule.every_match:
                    done.add(rule.name)
                    break
        if rating:
            for m in _RATING_SENTENCE.finditer(rt.text):
                sentence = m.group("s")
                if re.search(r"\bIPO\s+grad", sentence, re.I):
                    continue
                entries = _ratings(sentence, m.group("agency"), doc_date)
                if not entries:
                    continue
                box = rt.box([m.span("s")])
                if box:
                    out.candidates.append(TextCandidate("issuer.credit_rating", entries,
                                                        re.sub(r"\s+", " ", sentence).strip(), None, None,
                                                        page.page_index, box, "rating.sentence"))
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
            bbox=list(c.bbox),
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
