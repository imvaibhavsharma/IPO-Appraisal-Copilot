"""
Labels RHP/DRHP pages with their section from the table of contents and the section headings.

The Tonbo RHP prints no running header, so the rules use what every SEBI ICDR offer document has instead:
- the TABLE OF CONTENTS near the front: each entry's title and printed page number (wrapped titles joined);
- the heading that opens each section: a bold, upper-case line near the top of its first page.
A contents entry starts on the page whose heading matches its title and whose printed label matches its page
number; failing that, on the page with that printed label; failing that, on the first page with the heading
(after the previous entry). A page takes the last entry started on or before it. Matching an upper-case bold
heading avoids sub-headings such as "The Offer" inside Terms of the Offer, and the contents order avoids
cross-references.

Titles map to labels through catalogue/sections.yaml: an exact heading, else a wording pattern matched against the
whole title ("Summary of [restated] [consolidated] financial information"), so an issuer's own wording is found while
another company's accounts ("G6 FINANCIAL STATEMENTS") are not. Front matter before the first entry is "Cover page". A
section outside the catalogue (Definitions, Offer procedure, ...) still ends the previous one: its pages are
labelled by rule with no section, so the LLM fallback only sees pages the rules could not place at all. With
no readable contents page, only catalogue headings count, and the front matter is the pages before the printed page 1.

Other documents (ads, anchor letter, filings, snapshots, policy) are not split into sections: every page gets
the label sections.yaml gives their document type. Templates and previous IC notes get none. Each document is
classified once (one audit event); a second call returns its pages unchanged.

Inputs:   Page text (PDF bytes from storage, Page rows from s2_parse)
Outputs:  section label or None per page (Page.section, Page.section_method = rule)
Tests:    tests/test_classify_rules.py: known headers map to the sections; real RHP matches gold and contents
Design:   docs/design.md §4.3
Status:   done (see docs/file-ownership.md)
"""

import re
from collections import Counter
from collections.abc import Container
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import pymupdf
import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.audit_chain import append_event
from app.core.storage import Storage
from app.models.audit_event import AuditEvent
from app.models.document import Document
from app.models.enums import ClassificationMethod, DocumentType
from app.models.page import Page

ACTOR = "system:s3_classify"
SECTIONS_PATH = Path(__file__).resolve().parents[2] / "catalogue" / "sections.yaml"
COVER = "Cover page"
OFFER_DOCUMENTS = {DocumentType.RHP, DocumentType.DRHP}
TOC_SEARCH_PAGES = 20
HEADING_BAND = 0.35            # share of the page height, from the top, searched for headings
MAX_HEADING_LINES = 3          # a wrapped heading spans at most this many lines

_TOC_LINE = re.compile(r"^(.*?\S)\s*(?:\.{3,}|\.*…[.…]*)\s*(\d{1,4})\s*$")      # leaders printed as dots or as "…"
_TOC_FULL = re.compile(r"^(.*[A-Z)])\s+(\d{1,4})$")        # a title as wide as the page leaves no room for leaders
_SECTION_PREFIX = re.compile(r"^SECTION\s+[IVXLC]+\s*[-:.]?\s*")


@dataclass(frozen=True)
class TocEntry:
    title: str                 # normalised
    page: str                  # printed page number


@dataclass(frozen=True)
class Assignment:
    section: str | None
    heading: str | None
    method: ClassificationMethod


def _misspelt(title: str, known: str) -> bool:
    """Whether a title is a known heading with one letter left out, put in or changed: "RESTATED FINANCIAL INFORMAION"."""
    a, b = title.split(), known.split()
    odd = [(x, y) for x, y in zip(a, b, strict=False) if x != y]
    if len(a) != len(b) or len(odd) != 1 or min(map(len, odd[0])) < 6:
        return False
    x, y = sorted(odd[0], key=len)
    at = next((i for i, (p, q) in enumerate(zip(x, y, strict=False)) if p != q), len(x))
    return x[at:] == y[at + 1:] if len(x) < len(y) else x[at + 1:] == y[at + 1:]


@dataclass(frozen=True)
class SectionCatalogue:
    labels: list[str]
    by_heading: dict[str, str]
    by_doc_type: dict[str, str]
    patterns: tuple[tuple[re.Pattern, str], ...] = ()

    def label(self, title: str | None) -> str | None:
        """The section a normalised title starts: its exact heading, else the one section whose pattern it matches."""
        if title is None or title in self.by_heading:
            return self.by_heading.get(title)
        hits = {label for pattern, label in self.patterns if pattern.fullmatch(title)} \
            or {label for known, label in self.by_heading.items() if _misspelt(title, known)}
        return hits.pop() if len(hits) == 1 else None

    def __contains__(self, title: str) -> bool:
        return self.label(title) is not None


def normalize_heading(text: str) -> str:
    t = text.replace("’", "'").replace("‘", "'").replace("–", "-").replace("—", "-")
    t = re.sub(r"\s+", " ", t).strip().upper()
    return _SECTION_PREFIX.sub("", t).rstrip(" .")


@lru_cache
def load_sections(path: Path = SECTIONS_PATH) -> SectionCatalogue:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    labels = [s["label"] for s in data["sections"]]
    by_heading = {normalize_heading(h): s["label"] for s in data["sections"] for h in s.get("headings") or []}
    by_doc_type = {DocumentType(k).value: v for k, v in (data.get("document_sections") or {}).items()}
    patterns = tuple((re.compile(p), s["label"]) for s in data["sections"] for p in s.get("patterns") or [])
    return SectionCatalogue(labels, by_heading, by_doc_type, patterns)


def parse_toc(lines: list[str]) -> list[TocEntry]:
    """Contents entries (title ..... page); an upper-case line without a page number continues into the next. A line
    without leaders ("... RESULTS OF OPERATIONS 280") is an entry if its number fits between its neighbours' pages."""
    entries: list[TocEntry] = []
    pending: list[str] = []
    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        if (m := _TOC_LINE.match(line)) is not None:
            for k in range(len(pending) - 1, -1, -1):
                full = _TOC_FULL.match(pending[k])
                if full and int(entries[-1].page if entries else 0) <= int(full.group(2)) <= int(m.group(2)):
                    entries.append(TocEntry(normalize_heading(" ".join([*pending[:k], full.group(1)])), full.group(2)))
                    pending = pending[k + 1:]
                    break
            entries.append(TocEntry(normalize_heading(" ".join([*pending, m.group(1)])), m.group(2)))
            pending = []
        elif line == line.upper() and any(c.isalpha() for c in line) and normalize_heading(line) not in (
                "TABLE OF CONTENTS", "CONTENTS"):
            pending = [*pending, line][-(MAX_HEADING_LINES - 1):]
        else:
            pending = []
    return entries


def _plain_toc(lines: list[str]) -> list[TocEntry]:
    """The entries of a contents page printed without any leaders ("THE OFFER 87", Technocraft Ventures): upper-case
    lines ending in a page number that never goes down. A title's second line follows the number, unless the number
    stands between the title's two lines. An entry's own number is no part of its title ("7 DIVIDEND POLICY 173"), and
    the name of a section ("SECTION V FINANCIAL INFORMATION") is no second line (Rajnandini)."""
    rows = [x.strip() for x in lines]
    words = [bool(re.search(r"[A-Z]{3}", x)) and x == x.upper() for x in rows]
    found: list[tuple[str, int]] = []
    i = 0
    while i < len(rows):
        line = rows[i]
        alone = re.fullmatch(r"(?:\d{1,2}\s+)?(\d{1,4})", line)
        if words[i] and (m := _TOC_FULL.match(line)):
            found.append((m.group(1), int(m.group(2))))
        elif alone and 0 < i < len(rows) - 1 and words[i - 1] and words[i + 1] \
                and not any(_TOC_FULL.match(rows[k]) for k in (i - 1, i + 1)):
            if found and not rows[i - 1].startswith("SECTION "):          # its first line was taken for a second one
                found[-1] = (found[-1][0].removesuffix(f" {rows[i - 1]}"), found[-1][1])
            found.append((f"{rows[i - 1]} {rows[i + 1]}", int(alone.group(1))))
            i += 1
        elif found and words[i] and not line.startswith("SECTION "):
            found[-1] = (f"{found[-1][0]} {line}", found[-1][1])
        i += 1
    if any(b < a for (_, a), (_, b) in zip(found, found[1:], strict=False)):
        return []
    return [TocEntry(re.sub(r"^\d{1,2}\s+(?=[A-Z])", "", normalize_heading(title)), str(page)) for title, page in found]


def printed_rows(page: pymupdf.Page) -> list[str]:
    """The page's lines as printed, left to right: a justified line may be stored word by word."""
    rows: list[tuple[float, list[tuple]]] = []
    for w in sorted(page.get_text("words"), key=lambda w: ((w[1] + w[3]) / 2, w[0])):
        y = (w[1] + w[3]) / 2
        if rows and y - rows[-1][0] <= 3:
            rows[-1][1].append(w)
        else:
            rows.append((y, [w]))
    return [" ".join(w[4] for w in sorted(r, key=lambda w: w[0])) for _, r in rows]


def find_toc(doc: pymupdf.Document) -> tuple[int | None, list[TocEntry]]:
    """The contents page (0-based) among the first pages and its entries, continued onto following pages."""
    for i in range(min(TOC_SEARCH_PAGES, doc.page_count)):
        lines = printed_rows(doc.load_page(i))
        if not any(normalize_heading(line) in ("TABLE OF CONTENTS", "CONTENTS") for line in lines):
            continue
        read = parse_toc
        if len(entries := read(lines)) < 3:
            read = _plain_toc
            if len(entries := read(lines)) < 12:
                continue
        j = i + 1
        while j < doc.page_count and len(more := read(printed_rows(doc.load_page(j)))) >= 3:
            entries += more
            j += 1
        return i, entries
    return None, []


def heading_lines(page: pymupdf.Page) -> list[tuple[str, bool]]:
    """Text lines in the top band of the page, in reading order, each with whether all its text is bold."""
    clip = pymupdf.Rect(page.rect.x0, page.rect.y0, page.rect.x1, page.rect.y0 + page.rect.height * HEADING_BAND)
    out = []
    for block in page.get_text("dict", clip=clip)["blocks"]:
        for line in block.get("lines", []):
            spans = [s for s in line["spans"] if s["text"].strip()]
            if spans:
                text = "".join(s["text"] for s in line["spans"]).strip()
                bold = all(s["flags"] & 16 or "bold" in s["font"].lower() for s in spans)
                out.append((text, bold))
    return out


def find_headings(lines: list[tuple[str, bool]], titles: Container[str]) -> list[str]:
    """Titles printed as bold upper-case lines (a wrapped title may span up to three lines), in page order."""
    def heading_like(text: str, bold: bool) -> bool:
        return bold and text == text.upper() and any(c.isalpha() for c in text)

    found, i = [], 0
    while i < len(lines):
        for span in range(MAX_HEADING_LINES, 0, -1):
            chunk = lines[i:i + span]
            if len(chunk) == span and all(heading_like(t, b) for t, b in chunk):
                title = normalize_heading(" ".join(t for t, _ in chunk))
                if title in titles:
                    found.append(title)
                    i += span
                    break
        else:
            i += 1
    return found


def _front_pages(page_labels: list[str | None]) -> int:
    """How many pages stand before the printed page 1, for a document whose contents page cannot be read (a picture)."""
    at = next(((i, int(x)) for i, x in enumerate(page_labels[:12]) if x and x.isdigit()), None)
    return max(0, at[0] - at[1] + 1) if at else 0


def classify(page_labels: list[str | None], headings: list[list[str]], toc: list[TocEntry],
             catalogue: SectionCatalogue, *, toc_page: int | None) -> list[Assignment]:
    """One Assignment per page from printed labels, headings found per page, and the contents entries."""
    n = len(page_labels)
    starts: dict[int, str] = {}                         # page -> last title starting there
    if toc:
        prev = toc_page + 1 if toc_page is not None else 0
        for entry in toc:
            hits = [i for i in range(prev, n) if entry.title in headings[i]]
            on_label = [i for i in range(prev, n) if page_labels[i] == entry.page]
            pick = [i for i in hits if page_labels[i] == entry.page] or on_label[:1] or hits[:1]
            if pick:
                starts[pick[0]] = entry.title
                prev = pick[0]
    else:
        for i, found in enumerate(headings):
            known = [h for h in found if h in catalogue]
            if known:
                starts[i] = known[-1]

    out = [Assignment(None, None, ClassificationMethod.NONE)] * n
    if not starts:
        return out
    first = min(starts)
    front = first if toc else min(first, _front_pages(page_labels))
    out[:front] = [Assignment(COVER, None, ClassificationMethod.RULE)] * front
    current: str | None = None
    for i in range(first, n):
        current = starts.get(i, current)
        out[i] = Assignment(catalogue.label(current), current, ClassificationMethod.RULE)
    return out


def _classified(session: Session, document: Document) -> bool:
    return session.scalars(select(AuditEvent.seq).where(
        AuditEvent.action == "document.classified", AuditEvent.record_id == document.id).limit(1)).first() is not None


def classify_document(session: Session, storage: Storage, document: Document) -> list[Page]:
    """Set Page.section by rule for a document already parsed by s2; once per document, audited."""
    catalogue = load_sections()
    doc_label = catalogue.by_doc_type.get(DocumentType(document.doc_type).value)
    offer = document.doc_type in OFFER_DOCUMENTS and document.mime_type == "application/pdf"
    if not offer and doc_label is None:
        return []
    pages = list(session.scalars(select(Page).where(Page.document_id == document.id).order_by(Page.page_index)))
    if not pages or _classified(session, document):
        return pages
    toc: list[TocEntry] = []
    toc_page = None
    if offer:
        with pymupdf.open(stream=storage.get(document.storage_path), filetype="pdf") as doc:
            toc_page, toc = find_toc(doc)
            titles = {e.title for e in toc} or catalogue
            headings = [find_headings(heading_lines(doc.load_page(i)), titles) for i in range(doc.page_count)]
        assignments = classify([p.printed_label for p in pages], headings, toc, catalogue, toc_page=toc_page)
    else:
        assignments = [Assignment(doc_label, None, ClassificationMethod.RULE)] * len(pages)
    for page, a in zip(pages, assignments, strict=True):
        if a.method == ClassificationMethod.RULE:
            page.section, page.section_method = a.section, a.method
    session.flush()
    counts = Counter(a.section for a in assignments if a.section)
    append_event(session, actor=ACTOR, action="document.classified", record_type="document",
                 record_id=document.id, source_document_id=document.id,
                 after_value={"toc_entries": len(toc), "toc_page": toc_page, "pages": len(pages),
                              "sections": dict(sorted(counts.items())),
                              "outside_catalogue": sum(a.method == ClassificationMethod.RULE and not a.section
                                                       for a in assignments),
                              "unlabelled": sum(a.method == ClassificationMethod.NONE for a in assignments)})
    return pages
