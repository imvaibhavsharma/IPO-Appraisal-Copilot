"""
Stores rule results as Compliance Test Records, append-only (design §4.8, §5.3).

- One record per rule. A result equal to the latest version (status, reason, threshold, actual values, inputs,
  basis, versions) writes nothing; a different one writes the next version of the same record. A reviewer's note
  or approved deviation on the latest version is carried to the next one, never dropped.
- evaluate_case() evaluates R1–R7 on the case's latest fields and the metrics just calculated, on the case's primary
  basis, with every field in conflict or of Low confidence counted as uncertain (Manual review, never Pass).

Inputs:   case ID; the case's latest Extracted Field Records; Results from s6_calculate/records.calculate_case
Outputs:  Compliance Test Records; audit event policy.tested
Tests:    tests/test_generate.py: stored once; a changed result gives a new version
Design:   docs/design.md §4.8, §5.3
Status:   done (see docs/file-ownership.md)
"""

import json
from collections.abc import Iterable
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.audit_chain import append_event
from app.models.case import Case
from app.models.compliance_test import ComplianceTest
from app.models.enums import Confidence, ValidationStatus
from app.pipeline.s5_validate.availability import primary_basis
from app.pipeline.s5_validate.resolver import field_values, latest_fields
from app.pipeline.s6_calculate.engine import Results
from app.pipeline.s7_policy.evaluator import RuleResult, evaluate_rules
from app.pipeline.s7_policy.loader import RuleSet, load_rules

ACTOR = "system:s7_policy"


def latest_tests(session: Session, case_id: Any) -> list[ComplianceTest]:
    latest = (select(ComplianceTest.record_id, func.max(ComplianceTest.version).label("v"))
              .where(ComplianceTest.case_id == case_id).group_by(ComplianceTest.record_id).subquery())
    return list(session.scalars(select(ComplianceTest).join(
        latest, (ComplianceTest.record_id == latest.c.record_id) & (ComplianceTest.version == latest.c.v))))


def _canon(x: Any) -> str:
    return json.dumps(x, sort_keys=True, default=str)


def _content(r: Any) -> tuple:
    return (r.status.value, r.status_reason, _canon(r.threshold), _canon(r.actual_value), _canon(r.inputs_used),
            r.reporting_basis.value, r.policy_version, r.rules_version, r.policy_clause)


def store_results(session: Session, case_id: Any, results: Iterable[RuleResult], *,
                  actor: str = ACTOR) -> list[ComplianceTest]:
    current = {t.rule_id: t for t in latest_tests(session, case_id)}
    out, written = dict(current), 0
    for r in results:
        prev = current.get(r.rule_id)
        if prev is not None and _content(prev) == _content(r):
            continue
        rec = ComplianceTest(
            case_id=case_id, rule_id=r.rule_id, rule_description=r.rule_description, policy_clause=r.policy_clause,
            policy_version=r.policy_version, threshold=r.threshold, actual_value=json.loads(_canon(r.actual_value)),
            status=r.status, status_reason=r.status_reason, inputs_used=json.loads(_canon(r.inputs_used)),
            reporting_basis=r.reporting_basis, rules_version=r.rules_version,
            deviation_reference=r.deviation_reference or (prev.deviation_reference if prev else None),
            deviation_approved_by=r.deviation_approved_by or (prev.deviation_approved_by if prev else None),
            reviewer_note=prev.reviewer_note if prev else None, created_by=actor)
        if prev is not None:
            rec.record_id, rec.version = prev.record_id, prev.version + 1
        session.add(rec)
        out[r.rule_id] = rec
        written += 1
    session.flush()
    if written:
        append_event(session, actor=actor, action="policy.tested", record_type="case", record_id=case_id,
                     after_value={"rules": sorted(out), "written": written})
    return sorted(out.values(), key=lambda t: t.rule_id)


def board_of(case: Case | None) -> str | None:
    return case.ipo_type.value if case is not None and case.ipo_type is not None else None


def evidence_pages(session: Session, case_id: Any, sections: Iterable[str]) -> dict[str, list[dict[str, Any]]]:
    """The offer document's pages in each section (RHP first, then an addendum or the DRHP), as references a
    checklist rule cites."""
    from app.models.document import CaseDocument, Document
    from app.models.enums import DocumentType
    from app.models.page import Page

    sections = set(sections)
    if not sections:
        return {}
    order = {DocumentType.RHP: 0, DocumentType.RHP_ADDENDUM: 1, DocumentType.DRHP: 2}
    docs = sorted((d for d in session.scalars(select(Document).join(CaseDocument, CaseDocument.document_id == Document.id)
                                              .where(CaseDocument.case_id == case_id)) if d.doc_type in order),
                  key=lambda d: order[d.doc_type])
    out: dict[str, list[dict[str, Any]]] = {}
    for section in sorted(sections):
        for d in docs:
            pages = session.scalars(select(Page).where(Page.document_id == d.id, Page.section == section)
                                    .order_by(Page.page_index)).all()
            if pages:
                out[section] = [{"kind": "section", "section": section, "document_id": str(d.id),
                                 "page_index": p.page_index, "page_label": p.printed_label} for p in pages]
                break
    return out


def evaluate_case(session: Session, case_id: Any, metrics: Results, *, rules: RuleSet | None = None) -> list[ComplianceTest]:
    case = session.get(Case, case_id)
    rules = rules or load_rules(board=board_of(case))
    records = latest_fields(session, case_id)
    uncertain = {r.field_name for r in records
                 if r.validation_status == ValidationStatus.CONFLICT or r.confidence == Confidence.LOW}
    as_of = case.appraisal_as_of.date() if case and case.appraisal_as_of else None
    if as_of is None:
        raise ValueError("the case has no appraisal as-of time")
    evidence = evidence_pages(session, case_id, {s for r in rules.rules for s in r.evidence})
    results = evaluate_rules(rules, metrics=metrics, fields=field_values(records), as_of=as_of,
                             uncertain_keys=uncertain, primary_basis=primary_basis(records), evidence=evidence)
    return store_results(session, case_id, results)
