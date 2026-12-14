"""
Freezes the case into a Case Version: the manifest of every record (ID and version) an output may use, and its
hash (design §1 principle 10, §4.9, §5.6).

- The manifest lists the latest version of every Extracted Field Record, Calculated Metric Record, Compliance
  Test Record and Exception of the case, and every document of the case (ID and checksum), sorted, with the rules
  and template versions. Its hash is app.core.hashing.manifest_hash.
- Freezing again with nothing changed returns the same Case Version; any change gives the next version number.
  A Case Version is never edited (the model refuses); only its approval status moves.
- load_frozen() returns exactly the record versions the manifest names, so an output built from it never mixes
  two versions, whatever has happened to the case since.
- draft_reasons(): the frozen exceptions still open that are Critical, blocking, or must be cleared before outputs
  leave Draft. Any one puts the Draft watermark on every output of the version (stamping.py).

Inputs:   case ID (its stored records)
Outputs:  Case Version; Frozen (the records it names); audit event case.frozen
Tests:    tests/test_generate.py: same records give the same version; a change gives the next; outputs read only
          the frozen versions
Design:   docs/design.md §3, §4.9, §5.6
Status:   done (see docs/file-ownership.md)
"""

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select, tuple_
from sqlalchemy.orm import Session

from app.core.audit_chain import append_event
from app.core.hashing import manifest_hash
from app.models.calculated_metric import CalculatedMetric
from app.pipeline.s6_calculate.records import is_retired
from app.models.case import Case
from app.models.case_version import CaseVersion
from app.models.compliance_test import ComplianceTest
from app.models.document import CaseDocument, Document
from app.models.enums import ExceptionStatus, Severity
from app.models.exception import ExceptionRecord
from app.models.extracted_field import ExtractedField

ACTOR = "system:s8_generate"
RECORDS = {"extracted_fields": ExtractedField, "calculated_metrics": CalculatedMetric,
           "compliance_tests": ComplianceTest, "exceptions": ExceptionRecord}


def _latest(session: Session, model: Any, case_id: Any) -> list[Any]:
    latest = (select(model.record_id, func.max(model.version).label("v"))
              .where(model.case_id == case_id).group_by(model.record_id).subquery())
    return list(session.scalars(select(model).join(latest, (model.record_id == latest.c.record_id)
                                                   & (model.version == latest.c.v))))


def build_manifest(session: Session, case_id: Any) -> dict[str, Any]:
    case = session.get(Case, case_id)
    if case is None:
        raise LookupError(f"case {case_id} not found")
    manifest: dict[str, Any] = {
        "case_id": str(case_id),
        "appraisal_as_of": case.appraisal_as_of.isoformat() if case.appraisal_as_of else None,
        "rules_version": case.rules_version, "template_version": case.template_version,
        "documents": sorted([str(d.id), d.checksum, d.doc_type.value]
                            for d in session.scalars(select(Document).join(
                                CaseDocument, CaseDocument.document_id == Document.id)
                                .where(CaseDocument.case_id == case_id))),
    }
    for name, model in RECORDS.items():
        manifest[name] = sorted([str(r.record_id), r.version] for r in _latest(session, model, case_id)
                                if not (model is CalculatedMetric and is_retired(r)))
    return manifest


def freeze(session: Session, case_id: Any, *, created_by: str = ACTOR) -> CaseVersion:
    """The Case Version of the case's records as they stand: the latest one if nothing changed, else a new one."""
    manifest = build_manifest(session, case_id)
    digest = manifest_hash(manifest)
    last = session.scalars(select(CaseVersion).where(CaseVersion.case_id == case_id)
                           .order_by(CaseVersion.version_number.desc()).limit(1)).first()
    if last is not None and last.manifest_hash == digest:
        return last
    cv = CaseVersion(case_id=case_id, version_number=(last.version_number + 1) if last else 1, manifest=manifest,
                     manifest_hash=digest, created_by=created_by)
    session.add(cv)
    session.flush()
    append_event(session, actor=created_by, action="case.frozen", record_type="case_version", record_id=cv.id,
                 after_value={"version_number": cv.version_number, "manifest_hash": digest,
                              **{k: len(manifest[k]) for k in ("documents", *RECORDS)}})
    return cv


@dataclass
class Frozen:
    version: CaseVersion
    fields: list[ExtractedField]
    metrics: list[CalculatedMetric]
    tests: list[ComplianceTest]
    exceptions: list[ExceptionRecord]


def load_frozen(session: Session, cv: CaseVersion) -> Frozen:
    def rows(name: str) -> list[Any]:
        model = RECORDS[name]
        pairs = [(uuid.UUID(r), v) for r, v in cv.manifest.get(name, [])]
        if not pairs:
            return []
        found = list(session.scalars(select(model).where(tuple_(model.record_id, model.version).in_(pairs))))
        if len(found) != len(pairs):
            raise LookupError(f"case version {cv.version_number}: {len(pairs) - len(found)} {name} not found")
        at = {pair: i for i, pair in enumerate(pairs)}             # manifest order, not the database's
        return sorted(found, key=lambda r: at[(r.record_id, r.version)])

    return Frozen(cv, rows("extracted_fields"), rows("calculated_metrics"), rows("compliance_tests"),
                  rows("exceptions"))


def draft_reasons(frozen: Frozen) -> list[ExceptionRecord]:
    """Open exceptions that keep outputs in Draft: Critical, blocking, or to be cleared before final."""
    return sorted((e for e in frozen.exceptions if e.status == ExceptionStatus.OPEN
                   and (e.severity == Severity.CRITICAL or e.blocking or e.clear_before_final)),
                  key=lambda e: (e.severity != Severity.CRITICAL, not e.blocking, e.description))
