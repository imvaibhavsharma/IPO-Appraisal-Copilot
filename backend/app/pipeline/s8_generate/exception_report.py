"""
Exception Report grouped by type and severity, every row with its linked records and source page.

- Built from one frozen case version and stamped with its manifest hash, like the IPO Working and the IC Note.
  The Excel reconciliation and the narrative guard run on the frozen version, so what they raise cannot be in its
  manifest: those exceptions go on a sheet of their own ("Raised after this version"), never mixed in or left out,
  and an open one keeps the report in Draft.
- Source page of a row: the suggested reading of a conflict, else the first linked record with a page. Every
  linked record is listed with its own page on the "Linked records" sheet: both sides of a conflict, and for a
  calculated figure the fields it was computed from. An exception with no page says so; none is invented.
- Closed exceptions show their resolution, rationale, reviewer and time.
- The PDF is the same workbook through LibreOffice. Without LibreOffice, or if it fails, the xlsx is still stored
  and the event's notes say why there is no PDF.

Called after run_generate (api/jobs.py), also when the export is blocked: the report then explains the block.

Inputs:   case ID (its latest case version, the exceptions and the records they are linked to), storage
Outputs:  exception_report.xlsx and .pdf in storage; audit event outputs.report_generated
Tests:    tests/test_exception_report.py, tests/test_api_jobs.py
Design:   docs/design.md §9.2
Status:   done (see docs/file-ownership.md)
"""

import io
import subprocess
import tempfile
import uuid
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font
from openpyxl.worksheet.worksheet import Worksheet
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.audit_chain import append_event
from app.core.hashing import sha256_bytes
from app.core.storage import Storage
from app.models.calculated_metric import CalculatedMetric
from app.models.case import Case
from app.models.case_version import CaseVersion
from app.models.document import CaseDocument, Document
from app.models.enums import ExceptionStatus, ExceptionType, ReportingBasis, Severity
from app.models.exception import ExceptionRecord
from app.models.extracted_field import ExtractedField
from app.models.field_candidate import FieldCandidate
from app.models.ic_note_section import IcNoteSection
from app.models.user import User
from app.pipeline.s8_generate.excel_recalc import soffice_path
from app.pipeline.s8_generate.excel_working import BOLD, HEAD_FILL, _field_labels, _finish, _header, _title, label
from app.pipeline.s8_generate.freeze import _latest, draft_reasons, load_frozen
from app.pipeline.s8_generate.ic_note import display
from app.pipeline.s8_generate.stamping import Stamp, make_stamp

ACTOR = "system:s8_generate"
ACTION = "outputs.report_generated"
TEMPLATE_VERSION = "exception-report.1"
SUGGESTED = "Suggested reading"
LATER = "Raised after this version"
NOT_FOUND = "No source page: the value was not found in the case's documents"
CUT = " … (cut: longer than an Excel cell holds)"
CELL_MAX = 32_767
NO_PAGE = "No source page: not about a page of a document"
COLUMNS = ["No.", "Type", "Severity", "Status", "Blocking", "Description", "Linked records", "Document",
           "Printed page", "PDF page", "Resolution", "Rationale", "Reviewer", "Closed at", "Exception ID", "Version"]
WIDTHS = {1: 5, 2: 13, 3: 9, 4: 10, 5: 9, 6: 44, 7: 32, 8: 20, 9: 8, 10: 6, 11: 11, 12: 24, 13: 12, 14: 12, 15: 38,
          16: 8}
PRINTED = "N"                                                # the PDF leaves out the last two columns (IDs)
LINK_COLUMNS = ["No.", "Exception", "Record type", "Record", "Basis", "Period", "Value", "Document", "Printed page",
                "PDF page", "Section", "Record ID", "Version"]
LINK_WIDTHS = {1: 5, 2: 10, 3: 11, 4: 34, 5: 13, 6: 9, 7: 30, 8: 24, 9: 8, 10: 6, 11: 22, 12: 38, 13: 8}
LINK_PRINTED = "K"
_TYPES = {t: i for i, t in enumerate(ExceptionType)}         # the taxonomy's order (design §9.2)
_SEVERITIES = {s: i for i, s in enumerate(Severity)}         # Critical first
_SHOWN = 8                                                   # linked records named in one cell; the sheet has all


@dataclass(frozen=True)
class Linked:
    """One record an exception points to, with the page it was read from (document None: no page)."""

    kind: str
    name: str
    record_id: str
    version: int | None = None
    basis: str | None = None
    period: str | None = None
    value: str | None = None
    document: str | None = None
    page_label: str | None = None
    pdf_page: int | None = None              # 1-based; None for a spreadsheet (page_label is then the cell)
    section: str | None = None

    def __str__(self) -> str:
        detail = ", ".join(x for x in (self.basis, self.period) if x)
        return f"{self.kind}: {self.name}{f' ({detail})' if detail else ''}"


@dataclass(frozen=True)
class Report:
    files: dict[str, str]                    # format -> storage key
    notes: list[str]


def _basis(rec: Any) -> str | None:
    return None if rec.reporting_basis == ReportingBasis.NOT_APPLICABLE else rec.reporting_basis.value


class _Records:
    """The case's records by ID and version, to follow an exception's links to their pages."""

    def __init__(self, session: Session, case_id: Any, documents: Iterable[Document]):
        def rows(model: Any) -> dict[str, dict[int, Any]]:
            out: dict[str, dict[int, Any]] = {}
            for r in session.scalars(select(model).where(model.case_id == case_id)):
                out.setdefault(str(r.record_id), {})[r.version] = r
            return out

        self.docs = {d.id: d for d in documents}
        self.fields, self.metrics, self.sections = rows(ExtractedField), rows(CalculatedMetric), rows(IcNoteSection)
        self.candidates = {str(c.id): c for c in session.scalars(select(FieldCandidate)
                                                                 .where(FieldCandidate.case_id == case_id))}

    @staticmethod
    def _at(versions: dict[int, Any] | None, version: Any) -> Any:
        """The version the link names, else the latest stored."""
        return None if not versions else versions.get(version) or versions[max(versions)]

    def _cited(self, kind: str, rec: Any, record_id: Any, version: int | None, unit: str | None) -> Linked:
        d = self.docs.get(rec.source_document_id)
        pdf = d is not None and d.mime_type == "application/pdf" and rec.page_index is not None
        return Linked(kind, _field_labels().get(rec.field_name) or label(rec.field_name), str(record_id), version,
                      _basis(rec), rec.period_label,
                      None if rec.value is None else display(rec.value, unit),
                      None if d is None else d.file_name + (" (Simulated data)" if d.simulated else ""),
                      None if d is None else rec.page_label, rec.page_index + 1 if pdf else None,
                      None if d is None else rec.section)

    def _document(self, rid: str) -> Document | None:
        try:
            return self.docs.get(uuid.UUID(rid))
        except ValueError:
            return None

    def _field(self, rid: str, version: Any, kind: str = "Field") -> list[Linked]:
        f = self._at(self.fields.get(rid), version)
        if f is None:
            return []
        out = [self._cited(kind, f, f.record_id, f.version, f.unit)]
        c = self.candidates.get(str(f.suggested_candidate_id))
        if f.source_document_id is None and c is not None:          # a conflict: no value yet, a suggested reading
            out.append(self._cited(SUGGESTED, c, c.id, None, c.base_unit))
        return out

    def _metric(self, rid: str, version: Any, seen: set[str]) -> list[Linked]:
        m = self._at(self.metrics.get(rid), version)
        if m is None or rid in seen:
            return []
        seen.add(rid)
        price = "" if m.price_basis.value == "None" else f", {m.price_basis.value.lower()}"
        out = [Linked("Metric", label(m.metric) + price, rid, m.version, _basis(m), m.period_label,
                      display(m.result, m.unit) if m.result is not None else m.exception_status.value)]
        for i in m.inputs or ():
            key = str(i.get("record_id"))
            if i.get("kind") == "metric":
                out += self._metric(key, i.get("version"), seen)
            elif key not in seen:
                seen.add(key)
                out += self._field(key, i.get("version"), "Input")
        return out

    def of(self, exc: ExceptionRecord) -> list[Linked]:
        out: list[Linked] = []
        seen: set[str] = set()
        for link in exc.linked_records or ():
            kind, rid, version = link.get("record_type"), str(link.get("record_id")), link.get("version")
            if kind == "field":
                out += self._field(rid, version)
            elif kind == "field_candidate" and (c := self.candidates.get(rid)) is not None:
                out.append(self._cited("Candidate", c, c.id, None, c.base_unit))
            elif kind == "metric":
                out += self._metric(rid, version, seen)
            elif kind == "ic_note_section" and (s := self._at(self.sections.get(rid), version)) is not None:
                out.append(Linked("IC Note section", s.section_name, rid, s.version))
            elif kind == "document" and (d := self._document(rid)) is not None:     # e.g. a stale market snapshot
                name = d.file_name + (" (Simulated data)" if d.simulated else "")
                out.append(Linked("Document", name, rid, version, document=name))
            else:                                                   # still listed: never dropped without a trace
                out.append(Linked(str(kind), str(link.get("label") or "record not found"), rid, version))
        suggested = {x.record_id for x in out if x.kind == SUGGESTED}             # listed once, as the suggestion
        return [x for x in out if not (x.kind == "Candidate" and x.record_id in suggested)]


def source_of(linked: Iterable[Linked]) -> Linked | None:
    """The page a row points to: a conflict's suggested reading, else the first record read from a document."""
    cited = [x for x in linked if x.document]
    return next((x for x in cited if x.kind == SUGGESTED), cited[0] if cited else None)


def order(exceptions: Iterable[ExceptionRecord]) -> list[ExceptionRecord]:
    return sorted(exceptions, key=lambda e: (_TYPES[e.type], _SEVERITIES[e.severity],
                                             e.status != ExceptionStatus.OPEN, e.description, str(e.record_id)))


# --- workbook ------------------------------------------------------------------------------------------------
def _write(ws: Worksheet, values: Iterable[Any]) -> None:
    """One wrapped row. Text stays text: a description starting with "=" is never read as a formula, control
    characters from a PDF are dropped, and text longer than a cell holds is cut and says so."""
    row = ws.max_row + 1
    for c, v in enumerate(values, start=1):
        if isinstance(v, str):
            v = ILLEGAL_CHARACTERS_RE.sub("", v)
            v = v if len(v) <= CELL_MAX else v[:CELL_MAX - len(CUT)] + CUT
        cell = ws.cell(row, c, v)
        if isinstance(v, str):
            cell.data_type = "s"
        cell.alignment = Alignment(wrap_text=True, vertical="top", horizontal="left")


def _printable(ws: Worksheet, last: str | None = None) -> None:
    """Landscape A4, one page wide. last: the last printed column of a table (its title and header repeat)."""
    ws.page_setup.orientation, ws.page_setup.paperSize = "landscape", ws.PAPERSIZE_A4
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    ws.page_margins.left = ws.page_margins.right = 0.4
    if last:
        ws.print_title_rows, ws.print_area = "1:2", f"A1:{last}{ws.max_row}"
        for cell in ws[2]:
            cell.alignment = Alignment(wrap_text=True, vertical="top")


def _closed(exc: ExceptionRecord, names: dict[str, str]) -> list[Any]:
    if exc.status == ExceptionStatus.OPEN:
        return [None] * 4
    action = str((exc.resolution or {}).get("action") or "").replace("_", " ").capitalize()
    by = exc.resolved_by or ""
    at = exc.resolved_at
    if at is not None and at.tzinfo is not None:
        at = at.astimezone(UTC)
    return [action or exc.status.value, exc.rationale, "System" if by.startswith("system:") else names.get(by, by),
            f"{at:%Y-%m-%d %H:%M} UTC" if at is not None else None]


def _exceptions_sheet(ws: Worksheet, title: str, rows: list[tuple[int, ExceptionRecord, list[Linked]]],
                      names: dict[str, str], stamp: Stamp) -> None:
    _title(ws, title, stamp)
    _header(ws, 2, COLUMNS)
    sizes = Counter((e.type, e.severity) for _, e, _ in rows)
    group = None
    for no, e, linked in rows:
        if group != (e.type, e.severity):
            group = (e.type, e.severity)
            ws.append([f"{e.type.value}, {e.severity.value}: {sizes[group]}"])
            ws.cell(ws.max_row, 1).font = BOLD
            for c in range(1, len(COLUMNS) + 1):
                ws.cell(ws.max_row, c).fill = HEAD_FILL
        src = source_of(linked)
        shown = [str(x) for x in linked[:_SHOWN]]
        if len(linked) > _SHOWN:
            shown.append(f"and {len(linked) - _SHOWN} more (Linked records sheet)")
        page = [src.document, src.page_label, src.pdf_page] if src else [
            NOT_FOUND if e.type == ExceptionType.MISSING_FIELD else NO_PAGE, None, None]
        _write(ws, [no, e.type.value, e.severity.value, e.status.value, "Yes" if e.blocking else "No", e.description,
                    "\n".join(shown) or "None", *page, *_closed(e, names), str(e.record_id), e.version])
    if not rows:
        ws.cell(3, 1, "No exceptions in this version")
    _finish(ws, stamp, WIDTHS)
    _printable(ws, PRINTED)


def build_workbook(exceptions: Iterable[ExceptionRecord], later: Iterable[ExceptionRecord], records: _Records,
                   names: dict[str, str], stamp: Stamp) -> bytes:
    """exceptions: those of the frozen version; later: raised or closed since it was frozen."""
    frozen, later = order(exceptions), order(later)
    rows = [(i, e, records.of(e)) for i, e in enumerate([*frozen, *later], start=1)]
    wb = Workbook()

    ws = wb.active
    ws.title = "Summary"
    ws.cell(1, 1, f"Exception Report: {stamp.issuer}").font = Font(bold=True, size=14)
    for k, v in stamp.lines():
        ws.append([k, v])
        ws.cell(ws.max_row, 1).font = BOLD
    ws.append([])
    top = ws.max_row + 2
    _header(ws, top, ["Type", *(s.value for s in Severity), "Total", "Open"])
    for t in ExceptionType:
        of_type = [e for e in frozen if e.type == t]
        if of_type:
            by = Counter(e.severity for e in of_type)
            ws.append([t.value, *(by[s] for s in Severity), len(of_type),
                       sum(e.status == ExceptionStatus.OPEN for e in of_type)])
    ws.append(["All types", *(sum(e.severity == s for e in frozen) for s in Severity), len(frozen),
               sum(e.status == ExceptionStatus.OPEN for e in frozen)])
    for cell in ws[ws.max_row]:
        cell.font = BOLD
    for row in ws.iter_rows(min_row=top, min_col=2, max_col=7):
        for cell in row:
            cell.alignment = Alignment(horizontal="center")
    if later:
        ws.append([])
        ws.append([f"{len(later)} more raised or closed after this version was frozen: see \"{LATER}\""])
    _finish(ws, stamp, {1: 26, 2: 10, 3: 10, 4: 10, 5: 10, 6: 10, 7: 10})
    _printable(ws)
    ws.freeze_panes = None

    _exceptions_sheet(wb.create_sheet("Exceptions"), "Exceptions by type and severity",
                      rows[:len(frozen)], names, stamp)
    if later:
        _exceptions_sheet(wb.create_sheet(LATER), "Raised or closed after this version was frozen",
                          rows[len(frozen):], names, stamp)

    ws = wb.create_sheet("Linked records")
    _title(ws, "Every record an exception is linked to, with its source page", stamp)
    _header(ws, 2, LINK_COLUMNS)
    n = 0
    for no, _, linked in rows:
        for x in linked:
            n += 1
            _write(ws, [n, no, x.kind, x.name, x.basis, x.period, x.value, x.document, x.page_label, x.pdf_page,
                        x.section, x.record_id, x.version])
    _finish(ws, stamp, LINK_WIDTHS)
    _printable(ws, LINK_PRINTED)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def to_pdf(xlsx: bytes, timeout: int = 180) -> bytes | None:
    """The workbook as a PDF through headless LibreOffice; None when LibreOffice is not installed."""
    soffice = soffice_path()
    if soffice is None:
        return None
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "exception_report.xlsx"
        src.write_bytes(xlsx)
        subprocess.run([soffice, f"-env:UserInstallation={(Path(tmp) / 'profile').as_uri()}", "--headless",
                        "--convert-to", "pdf", "--outdir", tmp, str(src)], check=True, timeout=timeout,
                       capture_output=True)
        pdf = Path(tmp) / "exception_report.pdf"
        return pdf.read_bytes() if pdf.exists() else None


# --- generate ------------------------------------------------------------------------------------------------
def generate(session: Session, storage: Storage, case_id: Any, *, generated_at: datetime | None = None) -> Report:
    """Build, store and log the report of the case's latest case version. The caller commits."""
    cv = session.scalars(select(CaseVersion).where(CaseVersion.case_id == case_id)
                         .order_by(CaseVersion.version_number.desc()).limit(1)).first()
    if cv is None:
        raise LookupError(f"case {case_id} has no case version: generate the outputs first")
    frozen = load_frozen(session, cv)
    held = {(e.record_id, e.version) for e in frozen.exceptions}
    later = [e for e in _latest(session, ExceptionRecord, case_id) if (e.record_id, e.version) not in held]
    known = {e.record_id for e in frozen.exceptions}
    docs = list(session.scalars(select(Document).join(CaseDocument, CaseDocument.document_id == Document.id)
                                .where(CaseDocument.case_id == case_id)))
    legal = next((f.value for f in frozen.fields if f.field_name == "issuer.legal_name"
                  and isinstance(f.value, str)), None)
    reasons = draft_reasons(replace(frozen, exceptions=[*frozen.exceptions,
                                                        *(e for e in later if e.record_id not in known)]))
    names = {f"user:{u.id}": u.name for u in session.scalars(select(User))}
    stamp = make_stamp(case=session.get(Case, case_id), version=cv, draft=reasons, documents=docs,
                       template_version=TEMPLATE_VERSION, generated_at=generated_at or datetime.now(UTC), issuer=legal,
                       names=names)
    files = {"xlsx": build_workbook(frozen.exceptions, later, _Records(session, case_id, docs), names, stamp)}
    notes: list[str] = []
    try:
        pdf = to_pdf(files["xlsx"])
        if pdf is None:
            notes.append("LibreOffice not installed: no PDF of the Exception Report")
        else:
            files["pdf"] = pdf
    except (subprocess.SubprocessError, OSError) as e:          # never lose the xlsx over its PDF
        notes.append(f"PDF of the Exception Report failed: {type(e).__name__}")
    keys = {}
    for fmt, data in files.items():                             # write-once storage: one key per content
        keys[fmt] = f"outputs/{case_id}/v{cv.version_number}/{sha256_bytes(data)[:16]}-exception_report.{fmt}"
        storage.put(keys[fmt], data)
    append_event(session, actor=ACTOR, action=ACTION, record_type="case_version", record_id=cv.id, case_id=case_id,
                 after_value={"report": "Exception Report", "version_number": cv.version_number,
                              "manifest_hash": cv.manifest_hash, "draft": stamp.draft,
                              "files": {k: sha256_bytes(v) for k, v in files.items()}, "notes": notes})
    return Report(keys, notes)
