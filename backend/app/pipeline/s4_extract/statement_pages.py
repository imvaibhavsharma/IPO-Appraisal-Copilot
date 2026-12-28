"""
Which pages of a section the table finder needs to run on.

Finding tables costs up to two seconds a page, and the restated section of a large RHP is hundreds of pages of notes
(Oravel Stays: 347 pages, about 11 minutes); the statements themselves are a dozen. A page is worth parsing when its
printed lines carry the statements' own row labels beside figures:

- three different fields of the wanted statements (one is enough for the statements read from prose, which are short
  tables: accounting ratios, capitalisation), or a statement's title over a table of figures;
- the page on either side of such a page, and further on while a field is printed or, for up to three pages, a table of
  figures with no notes heading: a statement runs over page breaks, often with its labels broken over lines ("Cash and
  cash equivalents at the / beginning of the period").

Reading order: read_tables stops at the notes. A notes heading on a page left out here still counts: the page is
reported in `notes_before`, so an untitled note table further on is never taken for a statement.

Inputs:   the section's pages in order: (page index, words of the text layer)
Outputs:  StatementPages: the pages to parse and those the notes had begun before
Tests:    tests/test_statement_pages.py: notes pages left out; a continued statement kept whole; notes remembered
Design:   docs/design.md §4.4
Status:   done (see docs/file-ownership.md)
"""

from collections.abc import Iterable
from dataclasses import dataclass, field
from functools import lru_cache

from app.pipeline.s2_parse.tables import _lines_of, is_value
from app.pipeline.s4_extract.table_reader import RowLabels, line_kind, load_row_labels, match_fields

_ENOUGH = 3                                             # different fields that make a page a statement's
_TABLE_LINES = 5                                        # lines of two or more figures that make a table
_RUNS_ON = 3                                            # pages a statement is followed over without a field read


@dataclass(frozen=True)
class StatementPages:
    pages: tuple[int, ...]
    notes_before: frozenset[int] = field(default_factory=frozenset)


@lru_cache(maxsize=4)
def _labels() -> RowLabels:
    return load_row_labels()


def printed_lines(words: Iterable[tuple]) -> list[tuple[str, int]]:
    """Each printed line as (the words before its first figure, how many figures it prints)."""
    out = []
    for ws in _lines_of([tuple(w) for w in words]):
        texts = [w[4] for w in sorted(ws, key=lambda w: w[0])]
        at = next((i for i, t in enumerate(texts) if i and is_value(t) and any(ch.isdigit() for ch in t)), len(texts))
        out.append((" ".join(texts[:at]), sum(1 for t in texts[at:] if is_value(t))))
    return out


def statement_pages(pages: Iterable[tuple[int, Iterable[tuple]]], only: Iterable[str],
                    row_labels: RowLabels | None = None) -> StatementPages:
    """The pages of a section to parse for the statements `only`."""
    row_labels = row_labels or _labels()
    only = set(only)
    labels = {k: v for k, v in row_labels.labels.items() if only & set(row_labels.statement_of[k])}
    enough = 1 if only <= row_labels.prose else _ENOUGH
    found: list[tuple[int, int, bool, bool, bool]] = []  # page, fields on it, a wanted title, a notes heading, a table
    for index, words in pages:
        fields, titled, notes, rows = set(), False, False, 0
        for label, figures in printed_lines(words):
            rows += figures > 1
            if not label:
                continue
            if figures:
                fields.update(match_fields(label, labels, row_labels.suffixes, row_labels.patterns))
            else:
                kind = line_kind(label, row_labels)
                titled, notes = titled or kind in only, notes or kind == "notes"
        found.append((index, len(fields), titled, notes, rows >= _TABLE_LINES))
    keep = {i for i, (_, n, titled, _, table) in enumerate(found) if n >= enough or (titled and (n or table))}
    for i in sorted(keep):
        for step in (-1, 1):
            k, bare = i + step, 0
            while 0 <= k < len(found) and k not in keep and abs(found[k][0] - found[k - step][0]) == 1:
                keep.add(k)
                _, n, _, notes, table = found[k]
                bare += not n
                if not n and (notes or not table or step < 0 or bare >= _RUNS_ON):
                    break
                k += step
    out, notes_before, seen_notes = [], set(), False
    for i, (index, _, _, notes, _) in enumerate(found):
        if i in keep:
            if seen_notes:
                notes_before.add(index)
            out.append(index)
            seen_notes = False
        else:
            seen_notes = seen_notes or notes
    return StatementPages(tuple(out), frozenset(notes_before))
