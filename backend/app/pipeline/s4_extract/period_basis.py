"""
Which reporting basis (consolidated or standalone) each financial period is on, from the offer document's own words.

A restated statement can mix bases across its columns: in the Tonbo RHP, June 2026, FY2026 and FY2025 are
consolidated and FY2024 is standalone, yet the column headers print "Consolidated" and "Standalone" over one
column each, with nothing on the page showing which columns each word covers (tables.header_gaps). The RHP says
it in words instead, and that is what is read here, as three kinds of statement about a period, strongest first:
- presented: "Fiscal 2025 and Fiscal 2024 is presented on a standalone basis". A blanket sentence that gives way to
  the tables ("unless stated otherwise, all financial statistics are presented on a standalone basis") is not one.
  The restated accounts' own definition is one where it splits the periods between the bases: "(i) the restated
  standalone statement of assets and liabilities as at March 31, 2026 ... (ii) the restated consolidated statement of
  assets and liabilities as at March 31, 2025 and March 31, 2024" (Annu Projects);
- beside: "we have included Restated Financial Information for Fiscal Years 2023, 2022, 2021 ... on a standalone basis"
  (GPT Healthcare, which also prints "Restated Consolidated" accounts of two of those years): the accounts whose name
  has no basis word are standalone. So every table is, for those periods, unless its title says consolidated;
- audited: the auditor's list of the financial statements the restated information is drawn from, "the audited
  consolidated financial statements of the Group as at and for the years ended March 31, 2026 and 2025";
- company: audited financial statements "of the Company" with no basis word, which are standalone: that is what the
  term means beside consolidated ones (Companies Act 2013, s.129). Later pages use it loosely, so it is the weakest;
- titled: where the auditor's list says nothing stronger than that of any period, the accounts' own titles are the only
  basis words printed: two or more statements titled "Restated Consolidated Statement of ..." and none titled standalone
  make those periods consolidated, and basis_disagreements reports it (Saraswati Saree);
- defined: the restated accounts' own definition with no basis word, "the restated statement of assets and liabilities as
  at September 30, 2025 ... of our Company", in a document that names no consolidated accounts anywhere (ICICI
  Prudential AMC): a company's own accounts are the standalone ones.
A definition with one basis for every period is only the accounts' name. It says nothing alone, and settles a period
for which statements of one kind disagree (Gaja's auditor lists both sets of accounts for Fiscal 2024).
Skipped: the collective name "Restated Consolidated Financial Information", which covers every period whatever its
basis; a definition that gives one period both bases; "were not consolidated", which is a verb; a list that also
names a subsidiary's own statements, and "the audited standalone statements of the Holding Company and its
subsidiary", which are inputs to a consolidation; and statements the document only points to on the company's website.

column_bases gives each body column of a table its basis with its evidence, in this order: the column's own header
word; what the document says for that period end (by the strongest kind, cited by page); the table's own title
("Summary of restated consolidated statement of cash flows"), only in a document that names no other basis for any
period; the basis of the same table's other periods, under the same condition; or nothing. A header
that contradicts the document, statements of one kind that disagree, or a consolidated title over a period known only
as "of the Company", give no basis and a reason: the reader puts such a column to Manual review, never picks one.
Where the auditor's list disagrees with an express "presented on" sentence, the sentence decides, and
basis_disagreements reports it. The LLM is not involved.

Inputs:   page texts (page index, text); a parsed Table
Outputs:  BasisStatement list; ColumnBasis per body column; disagreements to report
Tests:    tests/test_period_basis.py: Tonbo FY2024 standalone, other periods consolidated, columns resolved
Design:   docs/design.md §4.4, §4.5 (reporting basis)
Status:   done (see docs/file-ownership.md)
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date

from app.core.errors import NormalisationError
from app.models.enums import ReportingBasis
from app.pipeline.s2_parse.tables import STATEMENT_TITLE, Table
from app.pipeline.s5_validate.normalise import DATE_PATTERN, parse_date

_BASIS = {"consolidated": ReportingBasis.CONSOLIDATED, "standalone": ReportingBasis.STANDALONE}
_KINDS = ("beside", "presented", "audited", "titled", "company", "defined")
FY_END_MONTH, FY_END_DAY = 3, 31
_DATE = re.compile(DATE_PATTERN, re.I)
_FISCAL = r"(?:fiscals?(?:\s+years?)?|financial\s+years?|fys?)"
_ENDED = (r"(?:(?:the\s+)?(?:(?:three|six|nine|twelve|\d{1,2})(?:\s*\(\d{1,2}\))?[\s-]*months?|quarters?|half[\s-]years?"
          r"|(?:financial\s+|fiscal\s+)?years?|periods?|fiscals?)(?:[\s-]+periods?)?\s+end(?:ed|ing)|as\s+at)\s+(?:on\s+)?")
_MORE = r"(?:\s*,\s*(?:and\s+)?|(?:\s+|(?<=\d))and\s+|\s*&\s*)"      # "September 30, 2023and for" (BLS)
# One period, or a list sharing its lead word: "Fiscals 2026, 2025 and 2024", "years ended March 31, 2026 and 2025".
_ONE = (rf"(?:{_ENDED}{DATE_PATTERN}(?:{_MORE}(?:{DATE_PATTERN}|(?:19|20)\d{{2}}\b))*"
        rf"|{_FISCAL}\s*(?:19|20)\d{{2}}(?:{_MORE}(?:19|20)\d{{2}}\b)*)")
_PERIODS = re.compile(rf"{_ONE}(?:{_MORE}(?:for\s+)?(?:the\s+)?{_ONE})*", re.I)
_PRESENTED = re.compile(
    r"\s+(?:(?:is|are|has\s+been|have\s+been|was|were)\s+(?:presented|prepared)|which\s+(?:is|are))\s+on\s+an?\s+"
    r"(standalone|consolidated)\s+basis",
    re.I,
)
# "we have included Restated Financial Information for Fiscal Years 2023, 2022, 2021 and ..., on a standalone basis"
_INCLUDED = re.compile(r"\b(?:included|presented|prepared)\s+(?:the\s+|our\s+)?restated\s+financial\s+"
                       r"(?:information|statements)\s+(?:of\s+(?:the|our)\s+company\s+)?"
                       r"(?:as\s+(?:at|of|on)\s+(?:and\s+for\s+)?|for\s+)(?:the\s+)?", re.I)
_STANDALONE_THEN = re.compile(r"\s*,?\s*on\s+an?\s+standalone\s+basis\b", re.I)
_BLANKET = re.compile(r"(?:unless|except\s+(?:where|as))\b[^.;]*\b(?:stated|indicated|specified|mentioned|noted)\b", re.I)
_SOURCE = re.compile(                                   # a remark in brackets may stand before "of the Group"
    r"\bfinancial\s+statements\b(?:\s*\((standalone|consolidated)\))?(?:\s*\((?:[^()]|\([^()]*\)){1,500}\))?"
    r"\s+of\s+(?:the\s+|our\s+)?"
    r"(company|issuer|group|parent|holding\s+company|subsidiar(?:y|ies))\b([^.;]{0,90}?)\s+"
    r"(as\s+(?:at|of|on)\s+(?:and\s+for\s+)?|for\s+)(?:the\s+)?", re.I)
# "the restated standalone statement of assets and liabilities as at March 31, 2026 ... and (ii) the restated consolidated
# statement of assets and liabilities as at March 31, 2025 and March 31, 2024": the restated accounts' own definition
_DEFINED = re.compile(r"\brestated\s+(consolidated|standalone)\s+(?:ind\s?as\s+)?(?:summary\s+)?"
                      r"(?:statements?\s+of\s+assets\s+and\s+liabilities|balance\s+sheets?)\s+"
                      r"(?:of\s+(?:the|our)\s+(?:company|group)\s+)?as\s+(?:at|of|on)\s+", re.I)
# "Restated Consolidated Financial Information ... for the financial year ended on March 31, 2024", "from Standalone
# Restated Financial Information for the financial year ended on March 31, 2023 and 2022": wherever either is named
_NAMED_FOR = re.compile(r"\b(?:restated\s+(consolidated|standalone)|(consolidated|standalone)\s+restated)\s+(?:ind\s?as\s+)?"
                        r"(?:summary\s+)?(?:(?:financial\s+)?(?:statements?|information)(?:\s+of\s+assets\s+and\s+liabilities)?"
                        r"|balance\s+sheets?),?\s+(?:of\s+(?:the|our)\s+(?:company|group)\s+)?"
                        r"(?:as\s+(?:at|of|on)\s+(?:and\s+for\s+)?|for\s+)(?:the\s+)?", re.I)
_DEFINED_PLAIN = re.compile(r"\brestated\s+(?:ind\s?as\s+)?(?:summary\s+)?"
                            r"(?:statements?\s+of\s+assets\s+and\s+liabilities|balance\s+sheets?)\s+"
                            r"(?:of\s+(?:the|our)\s+company\s+)?as\s+(?:at|of|on)\s+", re.I)
_DEFINED_FOR = re.compile(r"\brestated\s+financial\s+(?:information|statements)\s+of\s+(?:the|our)\s+company\s+"
                          r"(?:as\s+(?:at|of|on)\s+(?:and\s+for\s+)?|for\s+)(?:the\s+)?", re.I)
_NO_SUBSIDIARY = re.compile(
    r"\bour\s+company\s+(?:does\s+not\s+have|has\s+no|did\s+not\s+have)\s+(?:any\s+)?"
    r"(?:(?:associate|holding|joint\s+venture)s?(?:\s+compan(?:y|ies))?\s*(?:,|and|or|/)\s*)*subsidiar(?:y|ies)\b",
    re.I,
)
_COMPARATIVE = re.compile(                              # the year before, named beside the year's own accounts (Platinum)
    r"\bcomparative\s+audited\s+(consolidated|standalone)\s+(?:ind\s?as\s+)?financial\s+statements\s+"
    r"(?:as\s+(?:at|of|on)\s+(?:and\s+for\s+)?|for\s+)(?:the\s+)?", re.I)
# "comparative information for the year ended March 31, 2022 included in such financial statements"
_COMPARATIVE_IN = re.compile(r"\bcomparative\s+(?:financial\s+)?information\s+(?:as\s+(?:at|of|on)\s+(?:and\s+for\s+)?|for\s+)"
                             r"(?:the\s+)?", re.I)
_ACCOUNTS_TITLE = re.compile(
    r"(?:annexure\s*[-–:]?\s*[\dIVXA-Z]{1,5}\s*[-–:.]?\s*)?restated\s+(consolidated|standalone)\s+(?:ind\s?as\s+)?"
    r"(?:summary\s+)?"
    r"(?:statements?\s+of\s+(assets\s+(?:and|&)\s+liabilities|profits?\s+(?:and|&)\s+loss|cash\s*flows?)|(balance\s+sheet|cash\s*flow))\b"
    r"[^.;,]{0,40}", re.I)
_BOTH_AUDITED = re.compile(                             # both sets for one year: the restated accounts' name settles which
    r"\baudited\s+(?:special\s+purpose\s+)?(?:ind\s?as\s+)?(?:consolidated\s+and\s+standalone|standalone\s+and\s+consolidated)\s+"
    r"(?:ind\s?as\s+)?financial\s+statements\s+(?:of\s+(?:the|our)\s+(?:company|issuer)\s+)?"
    r"(?:as\s+(?:at|of|on)\s+(?:and\s+for\s+)?|for\s+)(?:the\s+)?", re.I)
_AS_A_VERB = re.compile(r"\b(?:not|been|be|is|are|was|were)\s+consolidated\b", re.I)        # "... were not consolidated"
_RESTATED_NAME = re.compile(r"\brestated(?:\s+[a-z&]+){0,4}\s*$")     # "restated consolidated Ind AS | financial statements"
_AFTER = re.compile(rf"(?:(?:{_ENDED})?{DATE_PATTERN}(?:{_MORE}(?:{DATE_PATTERN}|(?:19|20)\d{{2}}\b))*|{_ONE})"
                    rf"(?:{_MORE}(?:for\s+)?(?:the\s+)?{_ONE})*", re.I)
_YEARS = re.compile(r"(?:19|20)\d{2}\b")
_HEADER_FY = re.compile(r"\b(?:fiscal|fy|financial year)\s*'?(\d{4}|\d{2})\b", re.I)


@dataclass(frozen=True)
class BasisStatement:
    period_end: date
    basis: ReportingBasis
    page_index: int
    quote: str
    kind: str = "presented"              # one of _KINDS, strongest first; or named, which only settles a tie


@dataclass(frozen=True)
class ColumnBasis:
    col: int
    period_end: date | None
    basis: ReportingBasis | None
    source: str                          # header | document | header+document | title | table | conflict | unknown
    evidence_pages: tuple[int, ...]
    reason: str


def period_ends(text: str) -> list[date]:
    """Every period end a list of periods names: dates as printed; a year alone takes the day and month of the date
    before it, or the fiscal year end after "Fiscal"."""
    out: list[date] = []
    last, pos = (FY_END_MONTH, FY_END_DAY), 0
    dates = {m.start(): m for m in _DATE.finditer(text)}
    while pos < len(text):
        if pos in dates:
            try:
                d = parse_date(dates[pos].group(0))
            except NormalisationError:
                return []
            out.append(d)
            last, pos = (d.month, d.day), dates[pos].end()
        elif re.match(_FISCAL, text[pos:], re.I) and (pos == 0 or not text[pos - 1].isalpha()):
            last, pos = (FY_END_MONTH, FY_END_DAY), pos + 2
        elif (m := _YEARS.match(text, pos)) and (pos == 0 or not text[pos - 1].isalnum()):
            out.append(date(int(m.group(0)), *last))
            pos = m.end()
        else:
            pos += 1
    return out


def _presented(text: str, page_index: int) -> list[BasisStatement]:
    out = []
    for m in _PRESENTED.finditer(text):
        lead = text[max(0, m.start() - 260):m.start()]
        spans = [p for p in _PERIODS.finditer(lead) if len(lead) - p.end() <= 1]       # the periods the verb is about
        sentence = max(lead.rfind(". "), lead.rfind("; ")) + 1
        if not spans or _BLANKET.search(lead[sentence:]):
            continue
        quote = lead[spans[0].start():] + m.group(0)
        out += [BasisStatement(end, _BASIS[m.group(1).lower()], page_index, quote) for end in period_ends(spans[0].group(0))]
    return out


def _beside(text: str, page_index: int) -> list[BasisStatement]:
    return [BasisStatement(end, ReportingBasis.STANDALONE, page_index, text[m.start():then.end()], "beside")
            for m in _INCLUDED.finditer(text)
            if (after := _AFTER.match(text, m.end())) and (then := _STANDALONE_THEN.match(text, after.end()))
            for end in period_ends(after.group(0))]


def _audited(text: str, page_index: int) -> tuple[list[BasisStatement], bool]:
    """(statements of the auditor's list on this page, whether the list names a subsidiary's own accounts)."""
    out, inputs = [], False
    lists: list[tuple[int, ReportingBasis]] = []          # where a set of accounts is named, and its basis
    for m in _SOURCE.finditer(text):
        after = _AFTER.match(text, m.end())
        if not after:
            continue
        lead = text[max(0, m.start() - 110):m.start()]
        lead = _AS_A_VERB.sub(" ", lead[max(lead.rfind(c) for c in (";", ". ", ")", ":", ",")) + 1:].lower())
        words = {w for w in _BASIS if re.search(rf"\b{w}\b", lead)} | ({m.group(1).lower()} if m.group(1) else set())
        if m.group(2).lower().startswith("subsidiar"):
            inputs = True
            continue
        stop = re.search(r"[.;]\s+(?=[A-Z(])", text[after.end():after.end() + 900])
        rest = text[after.end():after.end() + (stop.start() if stop else 900)].lower()
        if _RESTATED_NAME.search(lead) or "website" in rest or "www." in rest or len(words) > 1:
            continue
        with_others = re.search(r"\bits\s+(?:subsidiar|joint|associate)", m.group(3), re.I)
        if with_others and words == {"standalone"}:       # each company's own accounts, put together: inputs again
            inputs = True
            continue
        together = m.group(2).lower() == "group" or with_others
        if "audited" not in lead and (not words or m.group(4).lower().startswith("for")):
            continue                                      # "... for the year ended" alone may be a passing remark
        basis = (_BASIS[words.pop()] if words else ReportingBasis.CONSOLIDATED if together else ReportingBasis.STANDALONE)
        kind = "audited" if "consolidated" in lead or "standalone" in lead or m.group(1) or together else "company"
        quote = " ".join(text[m.start() - len(lead):after.end()].split())
        out += [BasisStatement(end, basis, page_index, quote, kind) for end in period_ends(after.group(0))]
        if kind == "audited":
            lists.append((after.end(), basis))
    for m in _COMPARATIVE.finditer(text):
        if (after := _AFTER.match(text, m.end())) and not re.search(r"website|www\.", text[after.end():after.end() + 200], re.I):
            out += [BasisStatement(end, _BASIS[m.group(1).lower()], page_index, text[m.start():after.end()], "audited")
                    for end in period_ends(after.group(0))]
    for m in _COMPARATIVE_IN.finditer(text):              # "such": the set of accounts named just before
        after = _AFTER.match(text, m.end())
        before = [basis for end, basis in lists if 0 <= m.start() - end <= 400]
        if after and before and re.match(r"\s*,?\s*(?:as\s+)?included\s+in\s+such\s+(?:\w+\s+){0,4}financial\s+statements",
                                         text[after.end():], re.I):
            out += [BasisStatement(end, before[-1], page_index, text[m.start():after.end()], "audited")
                    for end in period_ends(after.group(0))]
    for m in _BOTH_AUDITED.finditer(text):
        after = _AFTER.match(text, m.end())
        if after and not re.search(r"website|www\.", text[after.end():after.end() + 200], re.I):
            quote = text[m.start():after.end()]
            out += [BasisStatement(end, basis, page_index, quote, "audited")
                    for end in period_ends(after.group(0)) for basis in _BASIS.values()]
    return out, inputs


def _defined(text: str, page_index: int) -> list[BasisStatement]:
    """What the restated accounts are defined as. A definition that puts some periods on one basis and the rest on the
    other says so of each; one basis for all of them is a collective name ("named")."""
    ends: dict[str, set[date]] = {}
    quotes: dict[str, str] = {}
    for m in _DEFINED.finditer(text):
        if after := _AFTER.match(text, m.end()):
            basis = m.group(1).lower()
            ends.setdefault(basis, set()).update(period_ends(after.group(0)))
            quotes.setdefault(basis, text[m.start():after.end()])
    if len(ends) == 2 and set.intersection(*ends.values()):
        return []                                         # both sets of accounts are printed: neither is the one
    kind = "presented" if len(ends) == 2 else "named"
    return [BasisStatement(end, _BASIS[b], page_index, quotes[b], kind) for b, found in ends.items() for end in sorted(found)]


def _named_for(text: str, page_index: int) -> list[BasisStatement]:
    out = []
    for m in _NAMED_FOR.finditer(text):
        if after := _AFTER.match(text, m.end()):
            basis = _BASIS[(m.group(1) or m.group(2)).lower()]
            out += [BasisStatement(end, basis, page_index, text[m.start():after.end()]) for end in period_ends(after.group(0))]
    return out


def _by_turns(named: list[BasisStatement]) -> list[BasisStatement]:
    """The restated accounts of a group whose subsidiary is new: consolidated for its last year, standalone for those
    before (KRN, Tolins). The document says so where one page names both sets of accounts, each for its own periods. Such
    pages must agree on every period and outnumber those that name one period in both sets."""
    pages: dict[int, list[BasisStatement]] = {}
    for s in named:
        pages.setdefault(s.page_index, []).append(s)
    split, both = [], 0
    for found in pages.values():
        ends = [{s.period_end for s in found if s.basis == b} for b in _BASIS.values()]
        if all(ends) and not set.intersection(*ends):
            split.append(found)
        elif all(ends):
            both += 1
    said = [s for found in split for s in found]
    ends = [{s.period_end for s in said if s.basis == b} for b in _BASIS.values()]
    return said if len(split) > max(1, both) and not set.intersection(*ends) else []


def _titles(raw: str) -> set[tuple[str, str]]:
    """(basis word, statement) of each title of the restated accounts printed on a line of its own."""
    lines = [" ".join(line.split()) for line in raw.split("\n")]
    return {(m.group(1).lower(), "".join((m.group(2) or m.group(3)).lower().split())[:8])
            for line in lines if (m := _ACCOUNTS_TITLE.fullmatch(line))}


def _by_title(said: list[BasisStatement], titles: dict[tuple[str, str], int]) -> list[BasisStatement]:
    """The auditor's list with the accounts' own titles for basis, where it has no basis word of its own."""
    if not said or any(s.kind != "company" for s in said) or {b for b, _ in titles} != {"consolidated"} or len(titles) < 2:
        return said
    page = min(titles.values())
    quote = f"the restated accounts are titled consolidated (page index {page}); the auditor's list: "
    return [BasisStatement(s.period_end, ReportingBasis.CONSOLIDATED, s.page_index, quote + s.quote, "titled") for s in said]


def _by_name(named: list[BasisStatement], titles: dict[tuple[str, str], int]) -> list[BasisStatement]:
    """Where the document has no auditor's list that could be read, and no other sentence on any period's basis: the periods
    the restated accounts' own definition names, if it and the titles of at least two of those statements all say
    consolidated (BLS E-Services, SRM). Reported to the reviewer like the other use of the titles."""
    if {b for b, _ in titles} != {"consolidated"} or len(titles) < 2 or {s.basis for s in named} != {ReportingBasis.CONSOLIDATED}:
        return []
    page = min(titles.values())
    quote = f"no auditor's list was read; the restated accounts are titled consolidated (page index {page}) and defined so: "
    first = {s.period_end: s for s in reversed(named)}
    return [BasisStatement(end, ReportingBasis.CONSOLIDATED, s.page_index, quote + s.quote, "titled")
            for end, s in sorted(first.items())]


def _defined_plain(text: str, page_index: int) -> list[BasisStatement]:
    """The same definition with no basis word. Kept only where nothing in the document is consolidated, or where the
    issuer says it has no subsidiary and one stray phrase does (BMW Ventures' definition: "the restated consolidated
    statement of changes in equity")."""
    out = []
    for m in (*_DEFINED_PLAIN.finditer(text), *_DEFINED_FOR.finditer(text)):
        before = text[max(0, m.start() - 200):m.start()].lower()
        if (after := _AFTER.match(text, m.end())) and not re.search(r"\bgroup\b|\bsubsidiar|\bconsolidated\b", before):
            quote = text[m.start():after.end()]
            out += [BasisStatement(end, ReportingBasis.STANDALONE, page_index, quote, "defined")
                    for end in period_ends(after.group(0))]
    return out


_CONSOLIDATED_ACCOUNTS = re.compile(r"\bconsolidated\s+(?:(?:ind\s?as|summary|restated|audited|interim|condensed)\s+)*"
                                    r"(?:financial\s+(?:statements?|information)|statements?\s+of|balance\s+sheet)", re.I)
_OF_ANOTHER_COMPANY = re.compile(
    r"(?:\s+and\s+results)?\s+of\s+(?-i:[A-Z])[\w&.,()’'-]*(?:\s+[\w&.,()’'-]+){0,8}?\s+(?:Limited|Ltd)\b"
)


def _group_accounts(text: str) -> int:
    """How often consolidated accounts are named that can be the issuer's: "the audited consolidated financial statements
    of ICICI Bank Limited" (a promoter, a listed peer) are not. Restated accounts are only ever the issuer's."""
    count = 0
    for m in _CONSOLIDATED_ACCOUNTS.finditer(text):
        before = text[max(0, m.start() - 30):m.start()].lower()
        if re.search(r"pro[\s-]?forma\s*$", before) or re.match(r"s?,?\s+if\s+any\b", text[m.end():], re.I):
            continue    # as if a later acquisition had happened; what the articles or the law ask of any company
        count += "restated" in m.group(0).lower() or "restated" in before or not _OF_ANOTHER_COMPANY.match(text, m.end())
    return count


def find_basis_statements(pages: Iterable[tuple[int, str]]) -> list[BasisStatement]:
    out: list[BasisStatement] = []
    plain: list[BasisStatement] = []
    named: list[BasisStatement] = []
    group_accounts, alone = 0, False
    skipped: set[int] = set()
    titles: dict[tuple[str, str], int] = {}
    for page_index, raw in pages:
        text = " ".join(raw.split())
        low = text.lower()
        if "on a standalone basis" in low or "on a consolidated basis" in low:
            out += _presented(text, page_index) + _beside(text, page_index)
        if "financial statements" in low:
            found, inputs = _audited(text, page_index)
            out += found
            if inputs:
                skipped |= {page_index - 1, page_index, page_index + 1}
        if "restated consolidated" in low or "restated standalone" in low:
            out += _defined(text, page_index)
            for title in _titles(raw):
                titles.setdefault(title, page_index)
        if "restated" in low:
            plain += _defined_plain(text, page_index)
            named += _named_for(text, page_index)
        group_accounts += _group_accounts(text)
        alone = alone or bool(_NO_SUBSIDIARY.search(text))
    if not group_accounts or alone and group_accounts == 1:
        out += plain
    if not any(s.kind == "presented" for s in out):
        out += _by_turns(named)
    express = [s for s in out if s.kind != "named"]
    out = (_by_title(express, titles) or _by_name([*out, *named], titles)) + [s for s in out if s.kind == "named"]
    return [s for s in out if s.kind in ("presented", "named") or s.basis != ReportingBasis.STANDALONE
            or s.page_index not in skipped]


def basis_by_period(statements: Iterable[BasisStatement]) -> dict[date, tuple[ReportingBasis | None, tuple[int, ...]]]:
    """Period end -> (basis, pages citing it), by the strongest kind of statement made about it. Where statements of
    that kind disagree, both sets of accounts were audited: it is the one the restated accounts are named after, else
    None."""
    seen: dict[date, dict[str, dict[ReportingBasis, set[int]]]] = {}
    for s in statements:
        seen.setdefault(s.period_end, {}).setdefault(s.kind, {}).setdefault(s.basis, set()).add(s.page_index)
    out = {}
    for end, kinds in seen.items():
        by_basis = next((kinds[k] for k in _KINDS if k in kinds), None)
        if by_basis is None:                              # only a collective name: says nothing about one period
            continue
        if len(by_basis) > 1 and len(named := kinds.get("named", {})) == 1:
            by_basis = named
        if len(by_basis) > 1:
            out[end] = (None, tuple(sorted(set().union(*by_basis.values()))))
            continue
        [basis] = by_basis
        out[end] = (basis, tuple(sorted(set().union(*(k.get(basis, set()) for k in kinds.values())))))
    return out


def basis_disagreements(statements: Iterable[BasisStatement]) -> list[tuple[int, str]]:
    """(page, what to tell the reviewer) for each period the auditor's list puts on another basis than the one the
    document says it presents, and once where the accounts' titles alone gave the basis."""
    statements = list(statements)
    by_kind: dict[tuple[str, date], dict[ReportingBasis, set[int]]] = {}
    for s in statements:
        by_kind.setdefault((s.kind, s.period_end), {}).setdefault(s.basis, set()).add(s.page_index)
    out = [(s.page_index, f"reporting basis: {s.quote}; consolidated used")
           for s in [s for s in statements if s.kind == "titled"][:1]]
    for (kind, end), by_basis in sorted(by_kind.items(), key=lambda kv: kv[0][1]):
        said = by_kind.get(("presented", end), {})
        if kind != "audited" or len(said) != 1:
            continue
        [(basis, pages)] = said.items()
        for other, listed in by_basis.items():
            if other != basis:
                out.append((min(listed), f"reporting basis of the period ended {end:%d %b %Y}: the document presents it on "
                                         f"a {basis.value.lower()} basis (page index {', '.join(map(str, sorted(pages)))}), "
                                         f"the auditor's list calls it {other.value.lower()}; {basis.value.lower()} used"))
    return out


def header_period_end(header: Iterable[str]) -> date | None:
    """The period end a column header names: the last date printed, or Fiscal/FY year (31 March)."""
    text = " ".join(header)
    dates = [m.group(0) for m in _DATE.finditer(text)]
    if dates:
        try:
            return parse_date(dates[-1])
        except NormalisationError:
            return None
    m = _HEADER_FY.search(text)
    if m:
        year = int(m.group(1)) if len(m.group(1)) == 4 else 2000 + int(m.group(1))
        return date(year, FY_END_MONTH, FY_END_DAY)
    return None


def _header_basis(header: Iterable[str]) -> ReportingBasis | None:
    words = {w for w in re.findall(r"[a-z]+", " ".join(header).lower()) if w in _BASIS}
    return _BASIS[words.pop()] if len(words) == 1 else None


def title_basis(table: Table) -> ReportingBasis | None:
    """The basis word in the title printed above the table ("Restated Consolidated Statement of Cash Flows")."""
    lines = table.heading.split("\n")
    titles = [a if STATEMENT_TITLE.search(a) else f"{a} {b}" for a, b in zip(lines, [*lines[1:], ""], strict=True)
              if STATEMENT_TITLE.search(a if a.endswith(".") else f"{a} {b}") and len(a) < 160]
    found = {b for t in titles if (b := _header_basis([t]))}
    return found.pop() if len(found) == 1 else None


def column_bases(table: Table, statements: Iterable[BasisStatement],
                 ends: dict[int, date] | None = None) -> list[ColumnBasis]:
    """Basis of every body column that holds values, with its evidence. `ends`: period ends the caller read for
    columns whose header prints none of its own (a bare year under a "Fiscal" banner)."""
    statements = list(statements)
    if title_basis(table) == ReportingBasis.CONSOLIDATED:  # the other set of accounts
        statements = [s for s in statements if s.kind != "beside"]
    by_period = basis_by_period(statements)
    named_bases = {s.basis for s in statements}
    statements = [s for s in statements if s.kind != "named"]
    mixed = len({s.basis for s in statements}) > 1
    titled = title_basis(table)
    alone = titled == ReportingBasis.STANDALONE             # its own figures, beside the consolidated statements
    loose = {s.period_end for s in statements} - {s.period_end for s in statements if s.kind != "company"}
    if titled == ReportingBasis.CONSOLIDATED and not any(s.basis == titled for s in statements):
        by_period = {end: ((None, pages) if end in loose else (basis, pages)) for end, (basis, pages) in by_period.items()}
    if titled and (mixed or any(s.basis != titled for s in statements)):
        titled = None                                   # a collective name says nothing about one period there
    used = sorted({c.col for c in table.cells()})
    out = []
    for c in used:
        header = table.columns[c] if c < len(table.columns) else ()
        end = header_period_end(header) or (ends or {}).get(c)
        printed = None if c in table.header_gaps else _header_basis(header)
        doc_basis, pages = by_period.get(end, (None, ())) if end else (None, ())
        if alone and end and doc_basis != ReportingBasis.STANDALONE and printed in (None, ReportingBasis.STANDALONE):
            out.append(ColumnBasis(c, end, ReportingBasis.STANDALONE, "title", (table.page_index,),
                                   "printed in the table's title"))
        elif end and end in by_period and doc_basis is None and not printed:
            out.append(ColumnBasis(c, end, None, "conflict", pages,
                                   f"the document states both bases for the period ended {end:%d %b %Y}"))
        elif printed and doc_basis and printed != doc_basis:
            out.append(ColumnBasis(c, end, None, "conflict", pages,
                                   f"header says {printed}, the document says {doc_basis} for {end:%d %b %Y}"))
        elif printed:                                    # where the document has both, the header says which this is
            out.append(ColumnBasis(c, end, printed, "header+document" if doc_basis else "header", pages,
                                   "printed in the column header"))
        elif doc_basis:
            out.append(ColumnBasis(c, end, doc_basis, "document", pages,
                                   f"the document states the period ended {end:%d %b %Y} is {doc_basis}"))
        elif titled and end and end not in by_period:
            out.append(ColumnBasis(c, end, titled, "title", (table.page_index,), "printed in the table's title"))
        else:
            why = "no period end in the header" if end is None else f"no basis stated for {end:%d %b %Y}"
            out.append(ColumnBasis(c, end, None, "unknown", (), why))
    known = {b.basis for b in out if b.basis}
    if len(known) == 1 and named_bases <= known and title_basis(table) in (None, *known):
        [basis] = known
        cited = tuple(sorted({p for b in out if b.basis for p in b.evidence_pages}))
        out = [ColumnBasis(b.col, b.period_end, basis, "table", cited,
                           f"the same table's other periods are {basis} and the document names no other basis")
               if b.source == "unknown" and b.period_end else b for b in out]
    return out
