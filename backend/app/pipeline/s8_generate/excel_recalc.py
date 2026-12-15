"""
Recalculates the workbook in headless LibreOffice and reconciles every formula cell with Python (design §4.9).

- Recalculation: LibreOffice Calc (the Docker image installs libreoffice-calc) opens the IPO Working in an
  isolated profile set to recalculate every formula on load, and saves it as .xlsx; the cached values it writes
  are what Excel would show. openpyxl writes no cached values, so nothing from the generator is trusted.
- Reconciliation: every formula cell of the original workbook must have the Python value the generator recorded
  for it (excel_working.build_workbook(expected=...)): a metric's engine value, an anchor SUM of the allocation rows,
  a printed total's field value. A number matches within 1e-9 relative (xlsx stores doubles; the engine keeps
  Decimal); NM matches any text (IFERROR shows "NM", a guard may show its own words such as "No finance cost") but
  never a number; other text must be equal. A formula cell without a Python value, a missing result, or a
  difference is a mismatch.
- Any mismatch: one Excel mismatch exception (High, blocking, clear before final) listing the cells, and export is
  blocked: no file of that run is stored (orchestrator.run_generate). An open one with the same cells is not raised
  again; a later clean reconciliation resolves open Excel mismatch exceptions, citing the cell count.
- LibreOffice not installed (local runs without it): not reconciled, said in the run's notes; never reported as
  reconciled.

Inputs:   .xlsx bytes and the generator's expected values {(sheet, cell): Decimal | text}
Outputs:  Reconciliation (cells checked, mismatches); Excel mismatch exceptions; audit events
Tests:    tests/test_excel_recalc.py: any mismatch raises Excel mismatch and stops export; the real recalculation
          of a generated workbook matches the engine (when LibreOffice is installed)
Design:   docs/design.md §4.9
Status:   done (see docs/file-ownership.md)
"""

import io
import shutil
import subprocess
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from openpyxl import load_workbook
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.audit_chain import append_event
from app.models.base import utcnow
from app.models.enums import ExceptionStatus, ExceptionType, Severity
from app.models.exception import ExceptionRecord

ACTOR = "system:s8_generate"
NM = "NM"
REL_TOLERANCE = Decimal("1e-9")
ABS_TOLERANCE = Decimal("1e-9")
_RECALC_ALWAYS = """<?xml version="1.0" encoding="UTF-8"?>
<oor:items xmlns:oor="http://openoffice.org/2001/registry" xmlns:xs="http://www.w3.org/2001/XMLSchema"
 xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
<item oor:path="/org.openoffice.Office.Calc/Formula/Load"><prop oor:name="OOXMLRecalcMode" oor:op="fuse">
<value>0</value></prop></item>
<item oor:path="/org.openoffice.Office.Calc/Formula/Load"><prop oor:name="ODFRecalcMode" oor:op="fuse">
<value>0</value></prop></item>
</oor:items>
"""


def soffice_path() -> str | None:
    return shutil.which("soffice") or next((p for p in (r"C:\Program Files\LibreOffice\program\soffice.exe",
                                                        "/usr/bin/soffice", "/usr/lib/libreoffice/program/soffice")
                                            if Path(p).exists()), None)


def recalculate(xlsx: bytes, timeout: int = 180) -> bytes | None:
    """The workbook as LibreOffice recalculates and saves it; None when LibreOffice is not installed."""
    soffice = soffice_path()
    if soffice is None:
        return None
    with tempfile.TemporaryDirectory() as tmp:
        src, out, profile = Path(tmp) / "in", Path(tmp) / "out", Path(tmp) / "profile"
        src.mkdir()
        (profile / "user").mkdir(parents=True)
        (profile / "user" / "registrymodifications.xcu").write_text(_RECALC_ALWAYS, encoding="utf-8")
        (src / "working.xlsx").write_bytes(xlsx)
        subprocess.run([soffice, f"-env:UserInstallation={profile.as_uri()}", "--headless", "--calc",
                        "--convert-to", "xlsx:Calc MS Excel 2007 XML", "--outdir", str(out),
                        str(src / "working.xlsx")], check=True, timeout=timeout, capture_output=True)
        result = out / "working.xlsx"
        return result.read_bytes() if result.exists() else None


@dataclass(frozen=True)
class Mismatch:
    sheet: str
    cell: str
    expected: Any
    actual: Any
    reason: str

    def __str__(self) -> str:
        return f"{self.sheet}!{self.cell}: {self.reason} (Python {self.expected!s}, Excel {self.actual!s})"


@dataclass
class Reconciliation:
    checked: int = 0
    mismatches: list[Mismatch] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.mismatches


def _number(v: Any) -> Decimal | None:
    if isinstance(v, bool) or not isinstance(v, int | float | Decimal):
        return None
    try:
        return Decimal(repr(v)) if isinstance(v, float) else Decimal(v)
    except InvalidOperation:
        return None


EXCEL_EPOCH = date(1899, 12, 30)                       # day 0 of Excel's 1900 date system (as LibreOffice uses)


def _compare(expected: Any, actual: Any) -> str | None:
    """None when they match, else the reason."""
    if actual is None:
        return "no result"
    if isinstance(expected, Decimal):
        got = _number(actual)
        if got is None:
            return "text where Python has a number"
        if abs(got - expected) > max(abs(expected) * REL_TOLERANCE, ABS_TOLERANCE):
            return "values differ"
        return None
    if expected == NM:
        return None if isinstance(actual, str) else "a number where Python has NM"
    if isinstance(expected, date) and not isinstance(expected, datetime):   # a linked date field
        got = actual.date() if isinstance(actual, datetime) else actual if isinstance(actual, date) else None
        if got is None and isinstance(actual, str):                          # the Inputs cell holds ISO text
            try:
                got = date.fromisoformat(actual.strip())
            except ValueError:
                got = None
        if got is None and (n := _number(actual)) is not None and n == n.to_integral_value():
            got = EXCEL_EPOCH + timedelta(days=int(n))                     # the cell came back as a serial number
        if got is None:
            return "no date where Python has a date"
        return None if got == expected else "dates differ"
    return None if str(actual) == str(expected) else "text differs"


def reconcile(original: bytes, recalculated: bytes, expected: Mapping[tuple[str, str], Any]) -> Reconciliation:
    """Every formula cell of `original`, as recalculated, against the Python value recorded for it."""
    out = Reconciliation()
    formulas = load_workbook(io.BytesIO(original))
    values = load_workbook(io.BytesIO(recalculated), data_only=True)
    for ws in formulas.worksheets:
        for row in ws.iter_rows():
            for c in row:
                if not (isinstance(c.value, str) and c.value.startswith("=")):
                    continue
                out.checked += 1
                key = (ws.title, c.coordinate)
                actual = values[ws.title][c.coordinate].value if ws.title in values.sheetnames else None
                if key not in expected:
                    out.mismatches.append(Mismatch(ws.title, c.coordinate, None, actual, "no Python value"))
                    continue
                if reason := _compare(expected[key], actual):
                    out.mismatches.append(Mismatch(ws.title, c.coordinate, expected[key], actual, reason))
    return out


def check(xlsx: bytes, expected: Mapping[tuple[str, str], Any], *, timeout: int = 180) -> Reconciliation | None:
    """Recalculate and reconcile; None when LibreOffice is not installed (not reconciled)."""
    recalculated = recalculate(xlsx, timeout=timeout)
    return None if recalculated is None else reconcile(xlsx, recalculated, expected)


# --- exceptions ---------------------------------------------------------------------------------------------
def _open_mismatches(session: Session, case_id: Any) -> list[ExceptionRecord]:
    latest = (select(ExceptionRecord.record_id, func.max(ExceptionRecord.version).label("v"))
              .where(ExceptionRecord.case_id == case_id, ExceptionRecord.type == ExceptionType.EXCEL_MISMATCH)
              .group_by(ExceptionRecord.record_id).subquery())
    return [e for e in session.scalars(select(ExceptionRecord).join(
        latest, (ExceptionRecord.record_id == latest.c.record_id) & (ExceptionRecord.version == latest.c.v)))
        if e.status == ExceptionStatus.OPEN]


def record(session: Session, case_id: Any, result: Reconciliation, *, version_number: int,
           metric_of_cell: Mapping[tuple[str, str], tuple[str, int]] | None = None) -> ExceptionRecord | None:
    """Raise the Excel mismatch exception for a failed reconciliation, or resolve open ones after a clean one."""
    open_ = _open_mismatches(session, case_id)
    if result.ok:
        for exc in open_:
            closed = ExceptionRecord(
                record_id=exc.record_id, version=exc.version + 1, case_id=case_id, type=exc.type,
                severity=exc.severity, blocking=exc.blocking, clear_before_final=exc.clear_before_final,
                linked_records=exc.linked_records, description=exc.description, status=ExceptionStatus.RESOLVED,
                resolution={"action": "reconciled", "cells": result.checked, "version_number": version_number},
                rationale=f"LibreOffice recalculation of version {version_number}: all {result.checked} formula "
                          f"cells match Python", resolved_by=ACTOR, resolved_at=utcnow(), created_by=ACTOR)
            session.add(closed)
            session.flush()
            append_event(session, actor=ACTOR, case_id=case_id, record_type="exception", record_id=exc.record_id,
                         action="exception.resolved", before_value={"status": exc.status.value},
                         after_value={"status": closed.status.value, "rationale": closed.rationale})
        return None
    shown = "; ".join(str(m) for m in result.mismatches[:10])
    more = f"; and {len(result.mismatches) - 10} more" if len(result.mismatches) > 10 else ""
    description = (f"Excel mismatch: {len(result.mismatches)} of {result.checked} formula cells differ from Python "
                   f"after LibreOffice recalculation: {shown}{more}. Export blocked.")[:4000]
    if any(e.description == description for e in open_):
        return None
    links = [{"record_type": "metric", "record_id": rid, "version": v}
             for m in result.mismatches if (rv := (metric_of_cell or {}).get((m.sheet, m.cell))) for rid, v in [rv]]
    exc = ExceptionRecord(case_id=case_id, type=ExceptionType.EXCEL_MISMATCH, severity=Severity.HIGH, blocking=True,
                          clear_before_final=True, description=description, linked_records=links,
                          created_by=ACTOR)
    session.add(exc)
    session.flush()
    append_event(session, actor=ACTOR, case_id=case_id, record_type="exception", record_id=exc.record_id,
                 action="exception.raised", after_value={"type": exc.type.value, "severity": exc.severity.value,
                                                         "blocking": True, "cells": [f"{m.sheet}!{m.cell}" for m
                                                                                     in result.mismatches]})
    return exc
