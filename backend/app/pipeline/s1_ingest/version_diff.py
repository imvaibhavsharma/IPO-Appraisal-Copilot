"""
Version diff between declared versions of a document: DRHP → RHP → addendum, a revised price band ad (design §4.1).

The later version wins in resolution (s5_validate/resolver.py); the earlier version's readings are never deleted:
they are left out with kind `superseded_by_rhp` (a DRHP once the case has the RHP or an addendum) or `replaced` (a
document another one of the case declares it replaces, `replaces_id`). This module resolves the case's candidates
again in memory (resolver.resolutions: what the documents say, before any reviewer action, so a reviewer's
correction is never shown as a document change) and lists what changed, field by field:

- changed: the earlier reading and the field's resolved value do not agree, by the resolver's own rule
  (`resolver.agree`: numbers within half the coarser printed precision, text after case and spacing, lists as
  sets, dates exactly, ratings on agency, grade, outlook and term). Numbers also show the difference and the
  relative change from the earlier value.
- later in conflict: the later documents disagree among themselves, so the field has no value; the suggested
  reading is shown, marked as suggested, never as the value.
- only in the earlier version: the earlier document printed it and no later one does (a period or an item the
  later version no longer presents). The field stays without a value: an earlier version is never used.
- Period wording: a reading the earlier version heads with another wording of the same period (the Tonbo DRHP
  heads its FY25 profit and loss columns "As at March 31, 2025") is compared with the later value of the same
  field, basis and period end date, and the row's note shows both wordings.
- unchanged: the readings agree. Counted, not listed.
Each side carries its citation (document, PDF page index, printed page label, section). Nothing here changes a
record or raises an exception: a superseded value is expected, and the change is for the reviewer to read.

Inputs:   case ID (its candidates; its latest field records only to link each row)
Outputs:  VersionDiff (changes, unchanged count, the earlier and later documents)
Tests:    tests/test_version_diff.py (Tonbo DRHP 18,085,246 offer shares vs RHP 12,174,046 listed as a change)
Design:   docs/design.md §4.1, §9.1, §16.1, §16.2; idea-phase deck slide 9 (item 2)
Status:   done (see docs/file-ownership.md)
"""

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from app.pipeline.s5_validate.resolver import Cand, Resolution, agree, latest_fields, resolutions

KINDS = {"superseded_by_rhp": "DRHP superseded by the RHP", "replaced": "Earlier version replaced"}
CHANGED, IN_CONFLICT, ONLY_EARLIER = "changed", "later in conflict", "only in the earlier version"
STATUS_ORDER = {CHANGED: 0, IN_CONFLICT: 1, ONLY_EARLIER: 2}


@dataclass(frozen=True)
class Reading:
    value: Any
    raw_text: str | None
    candidate_id: str
    document_id: str
    file_name: str
    doc_type: str
    page_index: int | None
    page_label: str | None
    section: str | None
    cite: str

    @classmethod
    def of(cls, c: Cand) -> "Reading":
        return cls(c.value, c.raw_text, str(c.id), str(c.document_id), c.file_name, c.doc_type, c.page_index,
                   c.page_label, c.section, c.cite())


@dataclass
class VersionChange:
    field_name: str
    reporting_basis: str
    period_label: str | None
    record_id: str | None                     # the field's record, None when only the earlier version prints it
    record_version: int | None
    kind: str                                   # superseded_by_rhp | replaced
    status: str                                 # CHANGED | IN_CONFLICT | ONLY_EARLIER
    earlier: Reading
    later: Reading | None                       # the resolved value's reading; the suggested one when in conflict
    difference: Decimal | None = None           # later - earlier, numbers only
    relative_change: Decimal | None = None      # difference / |earlier|, numbers only, earlier not zero
    note: str | None = None                     # the two period wordings, when matched on the period end


@dataclass
class VersionDiff:
    changes: list[VersionChange] = field(default_factory=list)
    unchanged: int = 0
    documents: list[tuple[str, str]] = field(default_factory=list)   # (earlier file, kind), in order

    def counts(self) -> dict[str, int]:
        out = {s: 0 for s in STATUS_ORDER}
        for c in self.changes:
            out[c.status] += 1
        return {**out, "unchanged": self.unchanged}


def _numbers(earlier: Any, later: Any) -> tuple[Decimal | None, Decimal | None]:
    if not (isinstance(earlier, Decimal) and isinstance(later, Decimal)):
        return None, None
    diff = later - earlier
    return diff, (diff / abs(earlier) if earlier else None)


def diff_resolutions(resolved: list[Resolution], records: list[Any] = ()) -> VersionDiff:
    """resolved: every field group resolved from the documents (resolver.resolutions); records: the latest field
    records, only to link a row to its record. One row per field group and earlier document; a group whose earlier
    readings all agree with the later value counts as unchanged."""
    by_key = {(r.field_name, r.reporting_basis, r.period_label): r for r in records}
    by_end = {(r.field_name, r.basis, r.period.end): r for r in resolved if r.period is not None and r.chosen}
    out = VersionDiff()
    seen_docs: dict[str, str] = {}
    for res in resolved:
        earlier_by_doc: dict[str, list[tuple[Cand, str]]] = {}
        for c, kind, _ in res.left_out:
            if kind in KINDS:
                earlier_by_doc.setdefault(str(c.document_id), []).append((c, kind))
                seen_docs.setdefault(c.file_name or c.doc_type, kind)
        if not earlier_by_doc:
            continue
        note = None
        if not res.live and res.period is not None:          # printed only earlier, or under another period wording
            other = by_end.get((res.field_name, res.basis, res.period.end))
            if other is not None and other is not res:
                note = (f"period printed as {res.period.label!r} in the earlier version and {other.period.label!r} "
                        f"in the later")
                res = other
        rec = by_key.get((res.field_name, res.basis, res.period.label if res.period else None))
        for readings in earlier_by_doc.values():
            readings.sort(key=lambda ck: (ck[0].page_index or 0, str(ck[0].id)))
            if res.chosen is not None:
                differing = [(c, k) for c, k in readings if not agree(c, res.chosen)]
                if not differing:
                    out.unchanged += 1
                    continue
                (c, kind), status, later = differing[0], CHANGED, res.chosen
            else:
                (c, kind) = readings[0]
                status, later = (IN_CONFLICT, res.suggested) if res.conflict else (ONLY_EARLIER, None)
            diff, rel = _numbers(c.value, later.value) if later is not None else (None, None)
            out.changes.append(VersionChange(
                res.field_name, res.basis.value, res.period.label if res.period else None,
                str(rec.record_id) if rec is not None else None, rec.version if rec is not None else None, kind,
                status, Reading.of(c), Reading.of(later) if later is not None else None, diff, rel, note))
    out.changes.sort(key=lambda ch: (STATUS_ORDER[ch.status], ch.field_name, ch.reporting_basis,
                                     ch.period_label or ""))
    out.documents = list(seen_docs.items())
    return out


def case_diff(session: Session, case_id: Any) -> VersionDiff:
    """The case's version diff, from its candidates resolved in memory; reads only, writes nothing."""
    return diff_resolutions(resolutions(session, case_id), latest_fields(session, case_id))
