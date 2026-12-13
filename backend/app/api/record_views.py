"""
Serialisers for the records the pipeline computes: Calculated Metric, Exception and IC Note Section (contract
shapes in docs/api-contract.md). Like serializers.py, nothing here computes a business value: results, statuses
and narrative come from stored records; this module only looks up labels, citations and record versions.

IC Note paragraphs: a section stores its fact references and narrative, not rendered paragraphs. The API shows
one Extracted paragraph (each verified fact a segment linked to its record), one Calculated paragraph (each metric
a segment linked to its record) and the AI narrative as stored; numbers always come from records, never from text.

Inputs:   CaseContext, rows
Outputs:  `RecordContext`, `calculated_metric`, `exception_record`, `ic_note_section`
Tests:    tests/test_api_read.py (shapes match frontend/src/mocks key for key)
Design:   docs/api-contract.md (Metrics, Exceptions, IC Note), docs/design.md §4.9, §5.2, §5.4, §9.2
Status:   in progress (see docs/file-ownership.md)
"""

import uuid
from functools import cached_property
from typing import Any

from sqlalchemy import select

from app.api.serializers import (CaseContext, citation, dec, display_value, idstr, iso, jsonable, key_label, label,
                                 latest_versions, period)
from app.models.calculated_metric import CalculatedMetric
from app.models.compliance_test import ComplianceTest
from app.models.enums import MetricExceptionStatus
from app.models.exception import ExceptionRecord
from app.models.extracted_field import ExtractedField
from app.models.field_candidate import FieldCandidate
from app.models.ic_note_section import IcNoteSection
from app.pipeline.s6_calculate.issuer_reported import CAVEAT, LABEL, reported_only_fields

# Same wording as backend/scripts/make_frontend_mocks.py. TODO: a `label:` per metric in catalogue/calculations.yaml
# so the mocks, the API and the outputs read one list (as for fields; ask Vaibhav).
METRIC_LABELS = {"revenue_growth_yoy": "Revenue growth (YoY)", "revenue_cagr": "Revenue CAGR",
                 "pat_margin": "PAT margin", "fresh_issue_shares": "Fresh issue shares",
                 "post_issue_shares": "Post-issue shares", "issue_size": "Issue size",
                 "market_cap_post_issue": "Market cap (post-issue)", "pe": "P/E",
                 "free_float_post_issue": "Free float (post-issue)", "anchor_share_of_issue": "Anchor share of issue",
                 "bank_holding_post_allotment": "Bank holding after allotment",
                 "stop_loss_trigger_price": "Stop-loss trigger price",
                 "industry_group_exposure_after": "Industry or group exposure after allotment"}
RECOMMENDATION = "Recommendation"
HUMAN_ONLY = "Written and signed by a human; the system never recommends"
NO_FACTS = "No verified facts yet for this section"


def metric_label(metric: str) -> str:
    return METRIC_LABELS.get(metric) or key_label(metric).replace(" yoy", " (YoY)")


class RecordContext:
    """Latest fields, metrics and rules of one case, by record ID, for labels, versions and lineage."""

    def __init__(self, ctx: CaseContext):
        self.ctx, self.db, self.case_id = ctx, ctx.db, ctx.case_id

    @cached_property
    def fields(self) -> dict[str, ExtractedField]:
        return {str(r.record_id): r for r in latest_versions(self.db, ExtractedField, self.case_id)}

    @cached_property
    def metrics(self) -> dict[str, CalculatedMetric]:
        return {str(r.record_id): r for r in latest_versions(self.db, CalculatedMetric, self.case_id)}

    @cached_property
    def rules(self) -> dict[str, ComplianceTest]:
        return {str(r.record_id): r for r in latest_versions(self.db, ComplianceTest, self.case_id)}

    def simulated_metric(self, m: CalculatedMetric, _seen: frozenset = frozenset()) -> bool:
        """A metric is simulated when any input traces back to a simulated document (bank figures)."""
        for inp in m.inputs or ():
            rid = str(inp.get("record_id")) if inp.get("record_id") else None
            if inp.get("kind") == "field" and rid in self.fields:
                doc = self.ctx.document(self.fields[rid].source_document_id)
                if doc is not None and doc.simulated:
                    return True
            elif inp.get("kind") == "metric" and rid in self.metrics and rid not in _seen:
                if self.simulated_metric(self.metrics[rid], _seen | {rid}):
                    return True
        return False

    @cached_property
    def _reported(self) -> dict[tuple[str, str], ExtractedField]:
        """(metric, period label) -> the issuer's own printed figure shown beside it (reported_only fields)."""
        beside = reported_only_fields()
        out = {}
        for r in self.fields.values():
            if r.field_name in beside and r.period_label and r.value is not None:
                out[(beside[r.field_name], r.period_label)] = r
        return out

    def issuer_reported(self, m: CalculatedMetric) -> dict | None:
        if m.exception_status != MetricExceptionStatus.NON_COMPARABLE_PERIOD or not m.period_label:
            return None
        f = self._reported.get((m.metric, m.period_label))
        if f is None:
            return None
        printed = None
        cands = self.ctx.candidates_of(f)
        chosen = next((c for c in cands if c.id == f.chosen_candidate_id), None)
        if chosen is not None:
            printed = chosen.raw_text
        return {"label": LABEL, "caveat": CAVEAT, "field_key": f.field_name, "value": dec(f.value),
                "display_value": display_value(f.value, f.unit or "ratio"), "printed": printed,
                "record_id": str(f.record_id), "version": f.version, "source": citation(f, self.ctx)}

    def link_label(self, link: dict) -> str | None:
        rid, kind = str(link.get("record_id")), link.get("record_type")
        if kind == "field" and rid in self.fields:
            return label(self.fields[rid].field_name)
        if kind == "metric" and rid in self.metrics:
            return metric_label(self.metrics[rid].metric)
        if kind == "rule" and rid in self.rules:
            return self.rules[rid].rule_id
        if kind == "document":
            doc = self.ctx.document(_uuid(rid))
            return doc.file_name if doc else None
        return link.get("label")


def _uuid(v: Any) -> uuid.UUID | None:
    try:
        return v if isinstance(v, uuid.UUID) else uuid.UUID(str(v))
    except (ValueError, TypeError):
        return None


# --- metrics ---------------------------------------------------------------------------------------------------
def calculated_metric(m: CalculatedMetric, rc: RecordContext) -> dict:
    return {"record_id": str(m.record_id), "version": m.version, "metric": m.metric, "label": metric_label(m.metric),
            "result": dec(m.result), "display_value": display_value(m.result, m.unit), "is_nm": m.is_nm,
            "exception_status": m.exception_status.value, "unit": m.unit, "formula": m.formula,
            "excel_formula": m.excel_formula, "inputs": jsonable(m.inputs or []), "period": period(m),
            "reporting_basis": m.reporting_basis.value, "price_basis": m.price_basis.value,
            "calc_code_version": m.calc_code_version, "note": m.note, "issuer_reported": rc.issuer_reported(m),
            "simulated": rc.simulated_metric(m), "created_at": iso(m.created_at)}


# --- exceptions ------------------------------------------------------------------------------------------------
def _exception_source(exc: ExceptionRecord, rc: RecordContext) -> dict | None:
    """Where to look: the Conflict's suggested reading, else the first linked field or candidate with a source."""
    for link in exc.linked_records or ():
        rid = str(link.get("record_id"))
        if link.get("record_type") == "field" and rid in rc.fields:
            f = rc.fields[rid]
            if f.suggested_candidate_id:
                c = rc.db.get(FieldCandidate, f.suggested_candidate_id)
                if c is not None:
                    return citation(c, rc.ctx)
            if f.source_document_id:
                return citation(f, rc.ctx)
    for link in exc.linked_records or ():
        if link.get("record_type") == "candidate" and (cid := _uuid(link.get("record_id"))):
            c = rc.db.get(FieldCandidate, cid)
            if c is not None:
                return citation(c, rc.ctx)
    return None


def exception_record(exc: ExceptionRecord, rc: RecordContext, actor_name) -> dict:
    links = [{"record_type": link.get("record_type"), "record_id": idstr(link.get("record_id")),
              "version": link.get("version"), "label": rc.link_label(link)}
             for link in exc.linked_records or () if isinstance(link, dict)]
    return {"exception_id": str(exc.record_id), "version": exc.version, "type": exc.type.value,
            "severity": exc.severity.value, "blocking": exc.blocking, "clear_before_final": exc.clear_before_final,
            "status": exc.status.value, "description": exc.description, "linked_records": links,
            "source": _exception_source(exc, rc), "resolution": jsonable(exc.resolution),
            "rationale": exc.rationale, "resolved_by": actor_name(exc.resolved_by) if exc.resolved_by else None,
            "resolved_at": iso(exc.resolved_at), "created_at": iso(exc.created_at)}


# --- IC Note ---------------------------------------------------------------------------------------------------
def latest_sections(db, case_id: Any, case_version_id: Any) -> list[IcNoteSection]:
    """The latest version of each section stored for this case version, in template order."""
    rows = db.scalars(select(IcNoteSection).where(IcNoteSection.case_id == case_id,
                                                  IcNoteSection.case_version_id == case_version_id))
    latest: dict[Any, IcNoteSection] = {}
    for r in rows:
        if r.record_id not in latest or r.version > latest[r.record_id].version:
            latest[r.record_id] = r
    return sorted(latest.values(), key=lambda s: s.order)


def _pid(section: IcNoteSection, tag: str) -> str:
    return str(uuid.uuid5(section.record_id, tag))


def _segments(items: list[tuple[str, str | None, str]]) -> list[dict]:
    """[(label, display, fact_id)] -> 'Label: value; Label: value.' with each value linked to its record."""
    out: list[dict] = []
    for i, (lbl, shown, fact_id) in enumerate(items):
        out.append({"text": f"{lbl}: ", "fact_id": None})
        out.append({"text": shown or "Not available", "fact_id": fact_id})
        out.append({"text": "; " if i < len(items) - 1 else ".", "fact_id": None})
    return out


def ic_note_section(s: IcNoteSection, rc: RecordContext, actor_name) -> dict:
    verified, calculated, paragraphs = [], [], []
    for ref in s.verified_facts or ():
        f = rc.fields.get(str(ref.get("record_id")))
        if f is not None:
            verified.append({"record_id": str(f.record_id), "version": ref.get("version"), "key": f.field_name,
                             "display_value": display_value(f.value, f.unit), "source": citation(f, rc.ctx)})
    for ref in s.calculated_facts or ():
        m = rc.metrics.get(str(ref.get("record_id")))
        if m is not None:
            calculated.append({"record_id": str(m.record_id), "version": ref.get("version"), "key": m.metric,
                               "display_value": display_value(m.result, m.unit), "price_basis": m.price_basis.value})
    human = s.section_name == RECOMMENDATION
    if not human:
        if verified:
            paragraphs.append({"paragraph_id": _pid(s, "Extracted"), "tag": "Extracted", "segments": _segments(
                [(label(v["key"]), v["display_value"], v["record_id"]) for v in verified])})
        if calculated:
            paragraphs.append({"paragraph_id": _pid(s, "Calculated"), "tag": "Calculated", "segments": _segments(
                [(metric_label(c["key"]) + ("" if c["price_basis"] == "None" else f" ({c['price_basis'].lower()})"),
                  c["display_value"], c["record_id"]) for c in calculated])})
        if s.narrative:
            paragraphs.append({"paragraph_id": _pid(s, "AI narrative"), "tag": "AI narrative",
                               "segments": [{"text": s.narrative, "fact_id": None}]})
    sources = []
    seen = set()
    for v in verified:
        src = v["source"]
        if src and (src["document_id"], src["page_index"]) not in seen:
            seen.add((src["document_id"], src["page_index"]))
            sources.append(src)
    bound = [{"record_id": str(b.get("record_id")), "version": b.get("version")}
             for b in s.approved_record_versions or ()]
    return {"section_id": str(s.record_id), "version": s.version, "order": s.order, "section_name": s.section_name,
            "reviewer_status": s.reviewer_status.value, "paragraphs": paragraphs, "verified_facts": verified,
            "calculated_facts": calculated, "sources": sources, "locked": s.locked,
            "approval": None if not s.approved_by else {"approved_by": actor_name(s.approved_by),
                                                        "approved_at": iso(s.approved_at), "bound_versions": bound},
            "changes_since_approval": _changes(bound, rc) if s.approved_by else [],
            "requires_human": human,
            "empty_reason": HUMAN_ONLY if human else (None if paragraphs else NO_FACTS)}


def _changes(bound: list[dict], rc: RecordContext) -> list[dict]:
    """Records the approval was bound to that have a newer version now (design §4.10)."""
    out = []
    for b in bound:
        rid = b["record_id"]
        rec, kind = (rc.fields.get(rid), "field") if rid in rc.fields else (rc.metrics.get(rid), "metric")
        if rec is None or rec.version == b["version"]:
            continue
        out.append({"record_type": kind, "record_id": rid,
                    "label": label(rec.field_name) if kind == "field" else metric_label(rec.metric),
                    "from_version": b["version"], "to_version": rec.version, "reason": None})
    return out
