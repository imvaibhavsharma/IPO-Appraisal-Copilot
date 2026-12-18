"""
Audit log export with the problem statement's columns: source file, page/section, original value, revised value,
reviewer, rationale, timestamp, version.

- case_events() is the one definition of a case's audit trail: the event list, the CSV and the workbook all read
  it, so they always show the same events. Some pipeline events carry no case ID; those logged on the case, one of
  its case versions or one of its documents are the case's too.
- The CSV is made on request, as the user may see it (api/audit.py masks figures above the clearance).
- The workbook ("Audit Trail" output) is made with the other outputs and stamped with their case version and
  manifest hash. It holds the events up to that moment; its own event comes after. Sheets: Summary (stamp and the
  hash chain's result), Reviewer adjustments (what people changed, in plain words) and Audit Trail (every event,
  values as stored, with each event's place in the hash chain, one line per event, after a plain-words
  "what happened" column).
- The chain is one chain across all cases, so the result covers every stored event. The first bad event is marked,
  and everything after it is "not verified": the break says nothing about which later events are genuine.

Inputs:   audit events of the case, its latest case version, storage
Outputs:  CSV text; audit_trail.xlsx in storage; audit event outputs.audit_exported
Tests:    tests/test_audit_export.py, tests/test_api_read.py
Design:   docs/design.md §5.5
Status:   done (see docs/file-ownership.md)
"""

import csv
import io
import json
from decimal import Decimal, InvalidOperation
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from app.core.audit_chain import append_event, verify_stored_chain
from app.core.hashing import sha256_bytes
from app.core.storage import Storage
from app.models.audit_event import AuditEvent
from app.models.case import Case
from app.models.case_version import CaseVersion
from app.models.document import CaseDocument, Document
from app.models.exception import ExceptionRecord
from app.models.extracted_field import ExtractedField
from app.models.user import User
from app.pipeline.s8_generate.excel_working import BOLD, RED, _field_labels, _finish, _header, _title, label
from app.pipeline.s8_generate.exception_report import Report, _printable, _write
from app.pipeline.s8_generate.freeze import draft_reasons, load_frozen
from app.pipeline.s8_generate.stamping import Stamp, make_stamp

ACTOR = "system:s8_generate"
ACTION = "outputs.audit_exported"
TEMPLATE_VERSION = "audit-trail.1"
# Problem statement, audit log columns (design §5.5).
COLUMNS = ["source file", "page/section", "original value", "revised value", "reviewer", "rationale", "timestamp",
           "version"]
_WIDTHS = {1: 22, 2: 20, 3: 36, 4: 44, 5: 18, 6: 30, 7: 27, 8: 8}
_NOT_READ = {"version", "code_version", "chosen_candidate_id", "approved_record_versions"}   # no meaning to a reader
Document_ = Callable[[Any], Document | None]
Shown = Callable[[AuditEvent], dict[str, Any]]


def as_stored(e: AuditEvent) -> dict[str, Any]:
    return {"before": e.before_value, "after": e.after_value, "reason": e.reason}


def case_events(session: Session, case_id: Any) -> list[AuditEvent]:
    """Every audit event of the case, in chain order."""
    versions = select(CaseVersion.id).where(CaseVersion.case_id == case_id)
    documents = select(CaseDocument.document_id).where(CaseDocument.case_id == case_id)
    return list(session.scalars(select(AuditEvent).where(or_(
        AuditEvent.case_id == case_id,
        and_(AuditEvent.case_id.is_(None), or_(
            and_(AuditEvent.record_type == "case", AuditEvent.record_id == case_id),
            and_(AuditEvent.record_type == "case_version", AuditEvent.record_id.in_(versions)),
            AuditEvent.source_document_id.in_(documents))))).order_by(AuditEvent.seq)))


def names_of(session: Session) -> dict[str, str]:
    """Actor string -> the name shown for it; a system component is shown as it is stored."""
    return {f"user:{u.id}": u.name for u in session.scalars(select(User))}


def _time(t: datetime) -> str:
    t = t if t.tzinfo is not None else t.replace(tzinfo=UTC)
    return t.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _json(v: Any) -> str | None:
    return v if v is None or isinstance(v, str) else json.dumps(v, ensure_ascii=False, sort_keys=True)


def row(e: AuditEvent, document: Document_, names: dict[str, str], shown: Shown = as_stored) -> list[Any]:
    """One event in the problem statement's columns, values as stored."""
    doc, ref, seen = document(e.source_document_id), e.page_ref or {}, shown(e)
    page = ref.get("page_label") or (f"PDF page {ref['page_index'] + 1}" if ref.get("page_index") is not None else "")
    where = " / ".join(x for x in (page, ref.get("section") or "") if x)
    return [doc.file_name if doc else None, where or None, _json(seen["before"]), _json(seen["after"]),
            names.get(e.actor, e.actor), seen["reason"] or None, _time(e.timestamp), e.version]


def to_csv(rows: Iterable[list[Any]]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(COLUMNS)
    w.writerows(["" if v is None else v for v in r] for r in rows)
    return "﻿" + buf.getvalue()                       # BOM: Excel reads the file as UTF-8


# --- workbook ------------------------------------------------------------------------------------------------
def _plain(v: Any) -> str | None:
    """A before or after value as a reader would say it: the value itself, else its settings by name."""
    if not isinstance(v, dict):
        return _json(v)
    if "value" in v:
        x = v["value"]
        if x is None:
            return v.get("validation_status")              # a conflict has no value yet
        return "; ".join(map(str, x)) if isinstance(x, list) and not any(isinstance(i, dict) for i in x) else _json(x)
    return "; ".join(f"{k.replace('_', ' ')}: {_json(x)}" for k, x in v.items()
                     if x is not None and k not in _NOT_READ) or None


def _record_names(session: Session, case_id: Any) -> dict[str, str]:
    labels = _field_labels()
    out = {str(f.record_id): (labels.get(f.field_name) or label(f.field_name)) +
           (f" ({f.period_label})" if f.period_label else "")
           for f in session.scalars(select(ExtractedField).where(ExtractedField.case_id == case_id))}
    out |= {str(x.record_id): f"{x.type.value}: {x.description}"
            for x in session.scalars(select(ExceptionRecord).where(ExceptionRecord.case_id == case_id))}
    return out


def _record_name(e: AuditEvent, names: dict[str, str]) -> str:
    after = e.after_value if isinstance(e.after_value, dict) else {}
    return names.get(str(e.record_id)) or after.get("section") or after.get("rule_id") \
        or e.record_type.replace("_", " ").capitalize()


_READS = {"text_fields": "Cover and offer text", "table_fields": "Financial tables", "kpis": "KPI table",
          "peers": "Peer comparison table", "board": "Board of directors", "headings": "Strengths and strategies",
          "anchor": "Anchor allocation", "promoter_rows": "Promoter shareholding",
          "promoter_offered": "Shares the promoters offer", "exposure": "Bank exposure file", "tables": "Tables"}
_SECTION_STEPS = {"section_approved": "approved", "changes_requested": "changes requested", "section_edited": "edited",
                  "section_withdrawn": "approval withdrawn", "approval_carried": "approval carried over"}
_ISSUE = {"ofs": "offer for sale", "fresh": "fresh issue", "both": "fresh issue and offer for sale"}
_FIELD_STEPS = {"correct": "corrected", "select_candidate": "source chosen", "confirm": "confirmed"}
_HIDDEN = ("hash", "checksum", "storage_key", "request_key", "job_id", "_id", "code_version", "files")


def _short(v: Any, limit: int = 60) -> str:
    if isinstance(v, dict):
        v = v.get("value", v)
    if isinstance(v, list):
        return f"{len(v)} item(s)" if any(isinstance(i, dict) for i in v) else "; ".join(map(str, v))[:limit]
    text = _json(v) or ""
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _crore(v: Any) -> str:
    try:
        return f"Rs {Decimal(str(v)) / Decimal(10_000_000):,.2f} crore"
    except (InvalidOperation, ValueError):
        return str(v)


def _details(after: dict[str, Any], keep: int = 3) -> str:
    items = [f"{k.replace('_', ' ')} {_short(x, 40)}" for k, x in after.items()
             if x not in (None, "", [], {}) and not any(h in k for h in _HIDDEN) and k not in _NOT_READ]
    return ", ".join(items[:keep])


def _who(e: AuditEvent) -> str:
    return "the reviewer" if e.actor.startswith("user:") else "the system"


def describe(e: AuditEvent, document: Document_, records: dict[str, str]) -> str:
    """The event in plain words, for a reader; the stored values stay in their own columns, unchanged."""
    try:
        return _describe(e, document, records)
    except Exception:  # noqa: BLE001  (a description never stops the export)
        return e.action.replace("_", " ").replace(".", ": ")


def _describe(e: AuditEvent, document: Document_, records: dict[str, str]) -> str:
    a = e.after_value if isinstance(e.after_value, dict) else {}
    b = e.before_value if isinstance(e.before_value, dict) else {}
    group, _, step = e.action.partition(".")
    name = records.get(str(e.record_id)) or a.get("field") or ""
    doc = document(e.source_document_id)
    on = f" ({doc.file_name})" if doc is not None else ""
    if e.action == "case.created":
        issue = _ISSUE.get(str(a.get("issue_type")), a.get("issue_type"))
        when = str(a.get("appraisal_as_of") or "").replace("T", " ")
        when = when[:16] + " IST" if when.endswith("+05:30") else when
        return f"Case created: {a.get('issuer_name')}, {a.get('ipo_type')}, {issue}, appraisal as of {when}"
    if e.action == "case.amount_tested":
        return f"Application amount set to {_crore(a.get('amount_tested'))} (was {b.get('amount_tested') or 'not set'})"
    if e.action == "case.run_requested":
        return f"Analysis run requested, from {a.get('from_stage', 'the start')}"
    if e.action == "case.state_changed":
        return f"Case state: {b.get('state')} → {a.get('state')}"
    if e.action == "case.exposure_pinned":
        return f"Bank exposure file used for this case: {a.get('file_name')}"
    if e.action == "case.frozen":
        return (f"Case version {a.get('version_number')} frozen: {a.get('documents')} documents, "
                f"{a.get('extracted_fields')} fields, {a.get('calculated_metrics')} metrics, "
                f"{a.get('compliance_tests')} policy tests")
    if e.action == "case.approved":
        return f"Case approved (case version {a.get('version_number', e.version)})"
    if e.action == "case.archived":
        return "Case archived (read-only, kept for the record)"
    if e.action == "case.run_failed":
        return f"Analysis run failed: {_short(a.get('error') or a, 120)}"
    if e.action == "document.ingested":
        sim = ", Simulated data" if a.get("simulated") else ""
        pages = f", {a['page_count']} pages" if a.get("page_count") else ""
        return (f"Document added: {a.get('file_name')} ({a.get('version_label') or a.get('doc_type')}{pages}, "
                f"{a.get('confidentiality')}{sim})")
    if e.action == "document.parsed":
        return f"Document read{on}: {a.get('pages')} pages, {a.get('pages_needing_ocr', 0)} needing OCR"
    if e.action == "document.classified":
        return f"Sections found{on}: {len(a.get('sections') or {})} sections from the table of contents"
    if e.action == "document.date_read":
        return f"Document date read{on}: {a.get('document_date')}"
    if e.action == "document.vision_read":
        issues = len(a.get("issues") or [])
        return (f"Tables read a second time, from the page images{on}: {a.get('candidates', 0)} value(s) found"
                + (f", {issues} not read and raised for review" if issues else ""))
    if group == "document" and step.endswith("_read"):
        what = _READS.get(step.removesuffix("_read"), step.removesuffix("_read").replace("_", " ").capitalize())
        issues = len(a.get("issues") or [])
        return (f"{what} read{on}: {a.get('candidates', 0)} value(s) found"
                + (f", {issues} not read and raised for review" if issues else ""))
    if e.action == "field.resolved":
        return f"Value set: {name} = {_short(a)}"
    if e.action == "field.conflict":
        return f"Conflict: the sources disagree on {name}; raised for the reviewer"
    if e.action == "field.availability":
        return f"{name}: {a.get('availability')}" + (f" ({a['note']})" if a.get("note") else "")
    if e.action == "field.confidence_changed":
        return f"Confidence of {name}: {b.get('confidence')} → {a.get('confidence')}"
    if group == "field":
        verb = _FIELD_STEPS.get(step, step.replace("_", " "))
        return f"{name}: {verb} by {_who(e)}: {_plain(e.before_value) or 'none'} → {_plain(e.after_value)}"
    if e.action == "exception.raised":
        return f"Exception raised: {name or a.get('type')}"
    if e.action in ("exception.resolved", "exception.accepted_as_risk"):
        verb = "resolved" if e.action.endswith("resolved") else "accepted as a risk"
        return f"Exception {verb}: {name}"
    if e.action == "metrics.calculated":
        return f"{a.get('written', a.get('results'))} metrics calculated"
    if e.action == "policy.tested":
        return f"{a.get('written', len(a.get('rules') or []))} policy rules tested"
    if e.action == "policy.version_confirmed":
        return "Investment policy version confirmed by the reviewer"
    if e.action == "policy.deviation_recorded":
        return f"Policy deviation recorded: {_details(a)}"
    if e.action == "llm.called":
        return f"AI model asked to draft {a.get('section')} ({a.get('provider')}: {a.get('model')})"
    if e.action == "outputs.generated":
        return f"Outputs generated for case version {a.get('version_number')}" + (" (Draft)" if a.get("draft") else "")
    if e.action in ("outputs.report_generated", "outputs.audit_exported"):
        return f"{a.get('report')} generated for case version {a.get('version_number')}"
    if e.action == "outputs.blocked":
        return f"Outputs blocked: {_details(a) or 'see the stored value'}"
    if group == "ic_note" and step in _SECTION_STEPS:
        return f"IC Note section {a.get('section') or name}: {_SECTION_STEPS[step]}"
    if group == "confidential":
        return f"Confidential output {step.replace('_', ' ')}ed" if step == "download" else \
            f"Confidential: {step.replace('_', ' ')}"
    rest = _details(a)
    return e.action.replace("_", " ").replace(".", ": ").capitalize() + (f": {rest}" if rest else "")


def _place(seq: int, bad: int | None) -> str:
    return "Verified" if bad is None or seq < bad else "Broken here" if seq == bad else "Not verified: after the break"


def build_workbook(events: list[AuditEvent], *, document: Document_, names: dict[str, str],
                   records: dict[str, str], first_bad: int | None, checked: int, stamp: Stamp) -> bytes:
    """events: the case's; first_bad and checked: the result for the whole chain."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Summary"
    people = [e for e in events if e.actor.startswith("user:") and e.reason]
    chain = f"Intact: all {checked} stored events verified" if first_bad is None else (
        f"BROKEN at event {first_bad}: an event was edited or deleted; events from there on are not verified")
    ws.cell(1, 1, f"Audit Trail: {stamp.issuer}").font = Font(bold=True, size=14)
    for k, v in [*stamp.lines(), ("Hash chain", chain), ("Events of this case", len(events)),
                 ("Reviewer adjustments", len(people)), ("Last event included", events[-1].seq if events else None)]:
        _write(ws, [k, v])
        ws.cell(ws.max_row, 1).font = BOLD
        if k == "Hash chain" and first_bad is not None:
            ws.cell(ws.max_row, 2).font = RED
    _finish(ws, stamp, {1: 26, 2: 90}, freeze=None)
    _printable(ws)

    ws = wb.create_sheet("Reviewer adjustments")
    _title(ws, "What people changed, with their reasons", stamp)
    _header(ws, 2, [*COLUMNS, "record", "action", "event"])
    for e in people:
        cells = row(e, document, names)
        cells[2:4] = _plain(e.before_value), _plain(e.after_value)
        _write(ws, [*cells, _record_name(e, records), e.action, e.seq])
    _finish(ws, stamp, {**_WIDTHS, 9: 34, 10: 22, 11: 8})
    _printable(ws, "K")

    ws = wb.create_sheet("Audit Trail")
    _title(ws, "Every event, values as stored", stamp)
    _header(ws, 2, ["what happened", *COLUMNS, "action", "record type", "event", "chain", "record ID", "hash",
                    "previous hash"])
    for e in events:
        place = _place(e.seq, first_bad)
        _write(ws, [describe(e, document, records), *row(e, document, names), e.action, e.record_type, e.seq, place,
                    None if e.record_id is None else str(e.record_id), e.hash, e.prev_hash])
        if place == "Broken here":
            ws.cell(ws.max_row, 13).font = RED
    for line in ws.iter_rows(min_row=3):                     # one line per event; the full value is in the cell
        for cell in line:
            cell.alignment = Alignment(wrap_text=False, vertical="top", horizontal="left")
    _finish(ws, stamp, {1: 70, **{c + 1: w for c, w in _WIDTHS.items()}, 10: 24, 11: 16, 12: 8, 13: 14, 14: 38,
                        15: 66, 16: 66})
    _printable(ws, "M")
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def generate(session: Session, storage: Storage, case_id: Any, *, generated_at: datetime | None = None) -> Report:
    """Build, store and log the audit trail with the case's latest case version. The caller commits."""
    cv = session.scalars(select(CaseVersion).where(CaseVersion.case_id == case_id)
                         .order_by(CaseVersion.version_number.desc()).limit(1)).first()
    if cv is None:
        raise LookupError(f"case {case_id} has no case version: generate the outputs first")
    frozen = load_frozen(session, cv)
    docs = list(session.scalars(select(Document).join(CaseDocument, CaseDocument.document_id == Document.id)
                                .where(CaseDocument.case_id == case_id)))
    legal = next((f.value for f in frozen.fields if f.field_name == "issuer.legal_name"
                  and isinstance(f.value, str)), None)
    stamp = make_stamp(case=session.get(Case, case_id), version=cv, draft=draft_reasons(frozen), documents=docs,
                       template_version=TEMPLATE_VERSION, generated_at=generated_at or datetime.now(UTC), issuer=legal,
                       names=names_of(session))
    ok, bad = verify_stored_chain(session)
    checked = session.scalar(select(func.count()).select_from(AuditEvent)) or 0
    data = build_workbook(case_events(session, case_id), stamp=stamp, names=names_of(session),
                          document=lambda i: None if i is None else session.get(Document, i),
                          records=_record_names(session, case_id), first_bad=bad, checked=checked)
    digest = sha256_bytes(data)
    key = f"outputs/{case_id}/v{cv.version_number}/{digest[:16]}-audit_trail.xlsx"
    storage.put(key, data)
    notes = [] if ok else [f"Audit trail: the hash chain is broken at event {bad}"]
    append_event(session, actor=ACTOR, action=ACTION, record_type="case_version", record_id=cv.id, case_id=case_id,
                 after_value={"report": "Audit Trail", "version_number": cv.version_number,
                              "manifest_hash": cv.manifest_hash, "draft": stamp.draft, "files": {"xlsx": digest},
                              "chain_ok": ok, "first_bad_seq": bad, "events_checked": checked, "notes": notes})
    return Report({"xlsx": key}, notes)
