"""
Confidential figures in the audit trail. The Fields page hides a value whose document is above the user's
clearance; the same figure also sits in the before and after values, the reason and the description of audit
events, so it is hidden there too, for the event list and the export alike.

Masking happens when an event is read. The stored event and its hash are never changed, and the chain is verified
on the stored events. What happened stays readable: only keys known to carry no figure (SHOWN) pass through on a
restricted event, so a key added later is hidden until it is listed here.

An event is restricted when a document behind its record is above the user's clearance: the event's own source, the
field's versions and candidates, or the records an exception or IC Note section is linked to. A bank figure with no
source (typed in by a reviewer) counts as Confidential. An exception that cannot be traced is hidden when the case
holds any document above the clearance, and so is an event about a whole case version (an Excel mismatch names the
figures that differ).

Inputs:   DB session (through CaseContext), user, Audit Events
Outputs:  {"before", "after", "reason"} as this user may see them
Tests:    tests/test_api_read.py
Design:   docs/design.md §10.1, §10.2
Status:   done (see docs/file-ownership.md)
"""

from collections import defaultdict
from functools import cached_property
from typing import Any

from sqlalchemy import select

from app.api import deps
from app.api.fields import MASKED
from app.api.record_views import _uuid
from app.api.serializers import CaseContext
from app.models.audit_event import AuditEvent
from app.models.calculated_metric import CalculatedMetric
from app.models.enums import Confidentiality
from app.models.exception import ExceptionRecord
from app.models.extracted_field import ExtractedField
from app.models.field_candidate import FieldCandidate
from app.models.ic_note_section import IcNoteSection
from app.models.user import User

BANK = "bank."                              # catalogue group of the bank's own figures
# Keys that never carry a figure from a document: identity, status and file metadata (the documents list shows it).
SHOWN = frozenset("""
    version field basis period validation_status confidence availability validation_basis code_version
    chosen_candidate_id suggested_candidate_id candidate_id id rank doc_type page_index kind record_id
    status type severity blocking clear_before_final check by section changed blocked cells fields failed_checks
    reviewer_status locked approved_record_versions changed_records rule_id deviation_reference
    file_name scope version_label document_date replaces_id source_owner confidentiality checksum simulated
    uploaded_by mime_type size_bytes page_count pages_needing_ocr storage_key malware_scan confidentiality_forced
    source_name url data_as_of retrieved_at
    version_number manifest_hash draft files report notes chain_ok first_bad_seq events_checked
    documents extracted_fields calculated_metrics compliance_tests exceptions
    approved_by approved_at from_case_version to_case_version why
    provider model prompt request_key tokens_in tokens_out cost_usd cached attempts
""".split())
NESTED = frozenset({"candidates", "left_out"})      # lists of records: masked key by key
FILE_RECORDS = frozenset({"document", "snapshot"})


def mask(value: Any) -> Any:
    """The value with everything outside SHOWN hidden."""
    if value is None:
        return None
    if isinstance(value, dict):
        return {k: v if v is None or k in SHOWN else mask(v) if k in NESTED else MASKED for k, v in value.items()}
    if isinstance(value, list):
        return [mask(v) for v in value]
    return MASKED


class AuditMask:
    """Decides, for one user and one case, which events are restricted. Loads the case's records once."""

    def __init__(self, ctx: CaseContext, user: User):
        self.ctx, self.db, self.user = ctx, ctx.db, user

    def __call__(self, e: AuditEvent) -> dict:
        if not self._restricted(e):
            return {"before": e.before_value, "after": e.after_value, "reason": e.reason}
        reason = e.reason if e.record_type in FILE_RECORDS or e.reason is None else MASKED
        return {"before": mask(e.before_value), "after": mask(e.after_value), "reason": reason}

    def restricted(self, kind: str, record_id: Any) -> bool:
        """Whether a record ("field", "metric", "ic_note_section", "exception", ...) rests on a document above the
        user's clearance. The same rule as for events, for the screens that show the records themselves."""
        if deps.is_cleared(self.user, Confidentiality.CONFIDENTIAL):
            return False
        return bool(self._record(kind, record_id, frozenset()))

    def _restricted(self, e: AuditEvent) -> bool:
        if deps.is_cleared(self.user, Confidentiality.CONFIDENTIAL):
            return False
        return self._above(e.source_document_id) or bool(self._record(e.record_type, e.record_id, frozenset()))

    def _above(self, document_id: Any) -> bool:
        doc = self.ctx.document(document_id)
        return doc is not None and not deps.is_cleared(self.user, doc.confidentiality)

    def _record(self, kind: str | None, record_id: Any, seen: frozenset) -> bool | None:
        """Whether a record rests on a document above the clearance; None when it cannot be traced."""
        rid = str(record_id)
        if rid in seen:
            return False
        seen = seen | {rid}
        if kind == "field":
            return self._fields.get(rid)
        if kind == "field_candidate":
            return self._above(self._candidates[rid]) if rid in self._candidates else None
        if kind == "document":
            return self._above(_uuid(rid))
        if kind == "metric":
            return self._any(self._metrics.get(rid), seen)
        if kind == "ic_note_section":
            return self._any(self._sections.get(rid), seen)
        if kind == "exception":
            found = self._any(self._exceptions.get(rid), seen)
            return self._case_holds_restricted if found is None else found       # nothing to trace: hide it
        if kind == "case_version":                              # built from every record of the case
            return self._case_holds_restricted
        return None

    def _any(self, links: set[tuple[str, str]] | None, seen: frozenset) -> bool | None:
        found = [self._record(k, r, seen) for k, r in links or ()]
        return True if True in found else None if not found or None in found else False

    @cached_property
    def _case_holds_restricted(self) -> bool:
        return any(self._above(d) for d in list(self.ctx.documents))

    def _rows(self, model: type) -> list:
        return list(self.db.scalars(select(model).where(model.case_id == self.ctx.case_id)))

    @cached_property
    def _candidates(self) -> dict[str, Any]:
        return {str(c.id): c.source_document_id for c in self._rows(FieldCandidate)}

    @cached_property
    def _fields(self) -> dict[str, bool]:
        """Every version and candidate of a field counts: the event may be about an earlier one."""
        out: dict[str, bool] = defaultdict(bool)
        for r in self._rows(ExtractedField):
            docs = {r.source_document_id, *(c.source_document_id for c in self.ctx.candidates_of(r))} - {None}
            out[str(r.record_id)] |= any(self._above(d) for d in docs) or (not docs and r.field_name.startswith(BANK))
        return dict(out)

    @cached_property
    def _metrics(self) -> dict[str, set[tuple[str, str]]]:
        out: dict[str, set[tuple[str, str]]] = defaultdict(set)
        for m in self._rows(CalculatedMetric):
            out[str(m.record_id)] |= {(i["kind"], str(i["record_id"])) for i in m.inputs or () if i.get("record_id")}
        return out

    @cached_property
    def _sections(self) -> dict[str, set[tuple[str, str]]]:
        out: dict[str, set[tuple[str, str]]] = defaultdict(set)
        for s in self._rows(IcNoteSection):
            out[str(s.record_id)] |= {("field", str(f.get("record_id"))) for f in s.verified_facts or ()}
            out[str(s.record_id)] |= {("metric", str(f.get("record_id"))) for f in s.calculated_facts or ()}
        return out

    @cached_property
    def _exceptions(self) -> dict[str, set[tuple[str, str]]]:
        out: dict[str, set[tuple[str, str]]] = defaultdict(set)
        for x in self._rows(ExceptionRecord):
            out[str(x.record_id)] |= {(str(link.get("record_type")), str(link.get("record_id")))
                                      for link in x.linked_records or () if isinstance(link, dict)}
        return out
