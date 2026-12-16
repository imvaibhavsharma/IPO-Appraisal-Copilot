"""
The five required records, with the problem statement's field names (problem statement §5, "Output object"):

    Extracted Field Record    field_name, value, unit, period, source_file, page_section, confidence, validation_status
    Calculated Metric Record  metric, result, formula, inputs, period, unit, exception_status
    Compliance Test Record    rule, policy_clause, threshold, actual_value, status, reviewer_note
    IC Note Section           section_name, verified_facts, calculated_facts, narrative, sources, reviewer_status
    Audit Event               user_system_action, timestamp, before_after_value, reason, version

- Built from one frozen case version (its manifest), so the five lists match the outputs stamped with that version.
  IC Note sections are those of the version; audit events are every event of the case up to the export.
- Each record also carries the system fields the design adds (design §5.1–5.5) under `system`, never mixed into the
  required names.
- Money and ratios stay Decimal and are written as strings in JSON, never floats.
- Clearance is not applied here: this is a bank-side export for a user cleared for the case (the API masks).

Inputs:   a case ID (its latest case version) or a CaseVersion
Outputs:  RecordsExport (JSON via model_dump(mode="json")); scripts/export_records.py writes it to a file
Tests:    tests/test_records_schema.py: the required names exactly as printed, Decimal kept, built from the frozen version
Design:   docs/design.md §5.1–5.5
Status:   done (see docs/file-ownership.md)
"""

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

REQUIRED = {
    "Extracted Field Record": ["field_name", "value", "unit", "period", "source_file", "page_section", "confidence",
                               "validation_status"],
    "Calculated Metric Record": ["metric", "result", "formula", "inputs", "period", "unit", "exception_status"],
    "Compliance Test Record": ["rule", "policy_clause", "threshold", "actual_value", "status", "reviewer_note"],
    "IC Note Section": ["section_name", "verified_facts", "calculated_facts", "narrative", "sources", "reviewer_status"],
    "Audit Event": ["user_system_action", "timestamp", "before_after_value", "reason", "version"],
}


class _Record(BaseModel):
    model_config = ConfigDict(frozen=True)


class Period(_Record):
    type: str | None
    start: date | None
    end: date | None
    months: int | None
    label: str | None


class PageSection(_Record):
    page_index: int | None              # 0-based PDF page index
    page_label: str | None              # the page number printed on the page
    section: str | None
    bbox: list[float] | None            # PDF points, top-left origin


class SourceFile(_Record):
    document_id: str | None
    file_name: str | None


class ExtractedFieldRecord(_Record):
    field_name: str
    value: Decimal | str | date | list[Any] | dict[str, Any] | None
    unit: str | None
    period: Period | None
    source_file: SourceFile | None
    page_section: PageSection | None
    confidence: str | None
    validation_status: str
    system: dict[str, Any]


class CalculatedMetricRecord(_Record):
    metric: str
    result: Decimal | str | None        # "NM" when not meaningful
    formula: str
    inputs: list[Any]
    period: Period | None
    unit: str
    exception_status: str
    system: dict[str, Any]


class ComplianceTestRecord(_Record):
    rule: str
    policy_clause: str
    threshold: dict[str, Any]
    actual_value: dict[str, Any]
    status: str
    reviewer_note: str | None
    system: dict[str, Any]


class IcNoteSectionRecord(_Record):
    section_name: str
    verified_facts: list[Any]
    calculated_facts: list[Any]
    narrative: str
    sources: list[Any]
    reviewer_status: str
    system: dict[str, Any]


class AuditEventRecord(_Record):
    user_system_action: str
    timestamp: datetime
    before_after_value: dict[str, Any]
    reason: str | None
    version: int | None
    system: dict[str, Any]


class RecordsExport(_Record):
    case_id: str
    case_version: int
    manifest_hash: str
    extracted_fields: list[ExtractedFieldRecord]
    calculated_metrics: list[CalculatedMetricRecord]
    compliance_tests: list[ComplianceTestRecord]
    ic_note_sections: list[IcNoteSectionRecord]
    audit_events: list[AuditEventRecord]


def _str(v: Any) -> str | None:
    return None if v is None else str(v.value if hasattr(v, "value") and not isinstance(v, str) else v)


def _period(rec: Any) -> Period | None:
    if rec.period_type is None and rec.period_label is None:
        return None
    return Period(type=_str(rec.period_type), start=rec.period_start, end=rec.period_end, months=rec.period_months,
                  label=rec.period_label)


def extracted_field(f: Any, file_names: dict[Any, str]) -> ExtractedFieldRecord:
    has_page = f.page_index is not None or f.page_label is not None
    return ExtractedFieldRecord(
        field_name=f.field_name, value=f.value, unit=f.unit, period=_period(f),
        source_file=None if f.source_document_id is None else SourceFile(
            document_id=str(f.source_document_id), file_name=file_names.get(f.source_document_id)),
        page_section=PageSection(page_index=f.page_index, page_label=f.page_label, section=f.section,
                                 bbox=f.bbox) if has_page else None,
        confidence=_str(f.confidence), validation_status=_str(f.validation_status),
        system={"record_id": str(f.record_id), "version": f.version, "unit_as_printed": f.unit_as_printed,
                "reporting_basis": _str(f.reporting_basis), "availability": _str(f.availability),
                "validation_basis": _str(f.validation_basis), "note": f.note})


def calculated_metric(m: Any) -> CalculatedMetricRecord:
    return CalculatedMetricRecord(
        metric=m.metric, result="NM" if m.is_nm else m.result, formula=m.formula, inputs=list(m.inputs or []),
        period=_period(m), unit=m.unit, exception_status=_str(m.exception_status),
        system={"record_id": str(m.record_id), "version": m.version, "excel_formula": m.excel_formula,
                "reporting_basis": _str(m.reporting_basis), "price_basis": _str(m.price_basis),
                "calc_code_version": m.calc_code_version, "note": m.note})


def compliance_test(t: Any) -> ComplianceTestRecord:
    return ComplianceTestRecord(
        rule=f"{t.rule_id}: {t.rule_description}", policy_clause=f"{t.policy_clause} (policy version {t.policy_version})",
        threshold=dict(t.threshold or {}), actual_value=dict(t.actual_value or {}), status=_str(t.status),
        reviewer_note=t.reviewer_note,
        system={"record_id": str(t.record_id), "version": t.version, "status_reason": t.status_reason,
                "inputs_used": list(t.inputs_used or []), "reporting_basis": _str(t.reporting_basis),
                "rules_version": t.rules_version, "deviation_reference": t.deviation_reference})


def ic_note_section(s: Any) -> IcNoteSectionRecord:
    return IcNoteSectionRecord(
        section_name=s.section_name, verified_facts=list(s.verified_facts or []),
        calculated_facts=list(s.calculated_facts or []), narrative=s.narrative, sources=list(s.sources or []),
        reviewer_status=_str(s.reviewer_status),
        system={"record_id": str(s.record_id), "version": s.version, "order": s.order, "locked": s.locked,
                "approved_by": s.approved_by, "approved_at": s.approved_at and s.approved_at.isoformat()})


def audit_event(e: Any) -> AuditEventRecord:
    return AuditEventRecord(
        user_system_action=f"{e.actor}: {e.action}", timestamp=e.timestamp,
        before_after_value={"before": e.before_value, "after": e.after_value}, reason=e.reason, version=e.version,
        system={"seq": e.seq, "record_type": e.record_type, "record_id": e.record_id and str(e.record_id),
                "source_document_id": e.source_document_id and str(e.source_document_id), "page_ref": e.page_ref,
                "model_id": e.model_id, "prompt_version": e.prompt_version, "code_version": e.code_version,
                "prev_hash": e.prev_hash, "hash": e.hash})


def export(session: Session, case_id: Any, cv: Any = None) -> RecordsExport:
    """The five required records of a case version (default: the latest)."""
    from app.models.audit_event import AuditEvent
    from app.models.case_version import CaseVersion
    from app.models.document import Document
    from app.models.ic_note_section import IcNoteSection
    from app.pipeline.s8_generate.freeze import load_frozen

    if cv is None:
        cv = session.scalars(select(CaseVersion).where(CaseVersion.case_id == case_id)
                             .order_by(CaseVersion.version_number.desc()).limit(1)).first()
        if cv is None:
            raise LookupError(f"case {case_id} has no case version: generate the outputs first")
    frozen = load_frozen(session, cv)
    ids = {f.source_document_id for f in frozen.fields if f.source_document_id is not None}
    file_names = {d.id: d.file_name for d in session.scalars(select(Document).where(Document.id.in_(ids)))} if ids \
        else {}
    sections: dict[Any, Any] = {}
    for s in session.scalars(select(IcNoteSection).where(IcNoteSection.case_version_id == cv.id)):
        if s.record_id not in sections or s.version > sections[s.record_id].version:
            sections[s.record_id] = s
    events = session.scalars(select(AuditEvent).where(AuditEvent.case_id == case_id).order_by(AuditEvent.seq))
    return RecordsExport(
        case_id=str(case_id), case_version=cv.version_number, manifest_hash=cv.manifest_hash,
        extracted_fields=[extracted_field(f, file_names) for f in sorted(frozen.fields, key=lambda f: f.field_name)],
        calculated_metrics=[calculated_metric(m) for m in sorted(frozen.metrics, key=lambda m: m.metric)],
        compliance_tests=[compliance_test(t) for t in sorted(frozen.tests, key=lambda t: t.rule_id)],
        ic_note_sections=[ic_note_section(s) for s in sorted(sections.values(), key=lambda s: s.order)],
        audit_events=[audit_event(e) for e in events])
