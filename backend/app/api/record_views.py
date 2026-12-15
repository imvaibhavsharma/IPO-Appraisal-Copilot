"""
Serialisers for the records the pipeline computes: Calculated Metric, Exception and IC Note Section (contract
shapes in docs/api-contract.md). Like serializers.py, nothing here computes a business value: results, statuses
and narrative come from stored records; this module only looks up labels, citations and record versions.

IC Note paragraphs: a section stores its fact references and narrative, not rendered paragraphs. The API shows
one Extracted paragraph (each verified fact a segment linked to its record), one Calculated paragraph (each metric
a segment linked to its record) and the AI narrative as stored; numbers always come from records, never from text.

Inputs:   CaseContext, rows
Outputs:  `RecordContext`, `calculated_metric`, `exception_record`, `ic_note_section`, `compliance_test`
Tests:    tests/test_api_read.py (shapes match frontend/src/mocks key for key)
Design:   docs/api-contract.md (Metrics, Exceptions, IC Note), docs/design.md §4.9, §5.2, §5.4, §9.2
Status:   in progress (see docs/file-ownership.md)
"""

import re
import uuid
from decimal import Decimal
from functools import cached_property
from typing import Any

from sqlalchemy import select

from app.api.serializers import (MASKED, CaseContext, citation, dec, display_value, idstr, iso, jsonable, key_label, label,
                                 latest_versions, period)
from app.models.audit_event import AuditEvent
from app.models.calculated_metric import CalculatedMetric
from app.models.compliance_test import ComplianceTest
from app.models.enums import MetricExceptionStatus, PriceBasis, ReportingBasis, SectionReviewStatus
from app.models.exception import ExceptionRecord
from app.models.extracted_field import ExtractedField
from app.models.field_candidate import FieldCandidate
from app.models.ic_note_section import IcNoteSection
from app.pipeline.s6_calculate.issuer_reported import CAVEAT, LABEL, reported_only_fields
from app.pipeline.s6_calculate.records import is_retired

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

    def __init__(self, ctx: CaseContext, user: Any = None):
        """user: whose clearance decides what is hidden (None: nothing is, for internal callers)."""
        self.ctx, self.db, self.case_id, self.user = ctx, ctx.db, ctx.case_id, user

    @cached_property
    def _mask(self) -> Any:
        from app.api.audit_masking import AuditMask        # imports this module

        return AuditMask(self.ctx, self.user)

    def hidden(self, kind: str, record_id: Any) -> bool:
        """Whether this record rests on a document above the user's clearance (as on the Fields page)."""
        kind = {"candidate": "field_candidate"}.get(kind, kind)          # an exception's link names it so
        return self.user is not None and record_id is not None and self._mask.restricted(kind, record_id)

    @cached_property
    def fields(self) -> dict[str, ExtractedField]:
        return {str(r.record_id): r for r in latest_versions(self.db, ExtractedField, self.case_id)}

    @cached_property
    def metrics(self) -> dict[str, CalculatedMetric]:
        return {str(r.record_id): r for r in latest_versions(self.db, CalculatedMetric, self.case_id)
                if not is_retired(r)}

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
    hide = rc.hidden("metric", m.record_id)
    return {"record_id": str(m.record_id), "version": m.version, "metric": m.metric, "label": metric_label(m.metric),
            "result": None if hide else dec(m.result),
            "display_value": MASKED if hide else display_value(m.result, m.unit), "is_nm": m.is_nm,
            "exception_status": m.exception_status.value, "unit": m.unit, "formula": m.formula,
            "excel_formula": m.excel_formula, "inputs": jsonable(m.inputs or []), "period": period(m),
            "reporting_basis": m.reporting_basis.value, "price_basis": m.price_basis.value,
            "calc_code_version": m.calc_code_version, "note": MASKED if hide and m.note else m.note,
            "issuer_reported": rc.issuer_reported(m),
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
    hide = any(rc.hidden(str(link.get("record_type")), link.get("record_id"))       # its text may quote them
               for link in exc.linked_records or () if isinstance(link, dict))
    return {"exception_id": str(exc.record_id), "version": exc.version, "type": exc.type.value,
            "severity": exc.severity.value, "blocking": exc.blocking, "clear_before_final": exc.clear_before_final,
            "status": exc.status.value, "description": MASKED if hide else exc.description, "linked_records": links,
            "source": _exception_source(exc, rc), "resolution": jsonable(exc.resolution),
            "rationale": MASKED if hide and exc.rationale else exc.rationale,
            "resolved_by": actor_name(exc.resolved_by) if exc.resolved_by else None,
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


def paragraph_id(section: IcNoteSection, tag: str) -> str:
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
            shown = MASKED if rc.hidden("field", f.record_id) else display_value(f.value, f.unit)
            verified.append({"record_id": str(f.record_id), "version": ref.get("version"), "key": f.field_name,
                             "display_value": shown, "source": citation(f, rc.ctx)})
    for ref in s.calculated_facts or ():
        m = rc.metrics.get(str(ref.get("record_id")))
        if m is not None:
            shown = MASKED if rc.hidden("metric", m.record_id) else display_value(m.result, m.unit)
            calculated.append({"record_id": str(m.record_id), "version": ref.get("version"), "key": m.metric,
                               "display_value": shown, "price_basis": m.price_basis.value})
    human = s.section_name == RECOMMENDATION
    if not human:
        if verified:
            paragraphs.append({"paragraph_id": paragraph_id(s, "Extracted"), "tag": "Extracted", "segments": _segments(
                [(label(v["key"]), v["display_value"], v["record_id"]) for v in verified])})
        if calculated:
            paragraphs.append({"paragraph_id": paragraph_id(s, "Calculated"), "tag": "Calculated", "segments": _segments(
                [(metric_label(c["key"]) + ("" if c["price_basis"] == "None" else f" ({c['price_basis'].lower()})"),
                  c["display_value"], c["record_id"]) for c in calculated])})
        if s.narrative:
            paragraphs.append({"paragraph_id": paragraph_id(s, "AI narrative"), "tag": "AI narrative",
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
            "withdrawn_because": _withdrawn_because(s, rc),
            "requires_human": human,
            "empty_reason": HUMAN_ONLY if human else (None if paragraphs else NO_FACTS)}


def _withdrawn_because(s: IcNoteSection, rc: RecordContext) -> list[str]:
    """Why a regeneration withdrew this section's approval (printed text, template or record versions differ), from
    its audit event; a correction's withdrawal is listed by changes_since_approval instead."""
    if s.reviewer_status != SectionReviewStatus.CHANGES_SINCE_APPROVAL:
        return []
    ev = rc.db.scalars(select(AuditEvent).where(AuditEvent.record_id == s.record_id,
                                                AuditEvent.action == "ic_note.section_withdrawn")
                       .order_by(AuditEvent.seq.desc()).limit(1)).first()
    return [str(x) for x in ((ev.after_value or {}).get("why") or [])] if ev is not None else []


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


# --- compliance tests (contract: ComplianceTest) ---------------------------------------------------------------
_METRIC_STATUSES = {s.value for s in MetricExceptionStatus}
_LAST_N_FY = re.compile(r"^(?P<key>.+)_last_(?P<n>\d+)_fy$")


def _metric_for(rc: RecordContext, name: str, band: str, basis: ReportingBasis) -> CalculatedMetric | None:
    price = PriceBasis.NONE if band == "value" else PriceBasis(band)
    found = [m for m in rc.metrics.values() if m.metric == name and m.price_basis == price
             and m.reporting_basis in (basis, ReportingBasis.NOT_APPLICABLE)]
    found.sort(key=lambda m: (m.period_label is not None, m.period_end or ""))
    return found[0] if found else None


def _threshold(t: ComplianceTest, rule: Any, unit: str | None) -> dict:
    out = jsonable(dict(t.threshold or {}))
    raw = (t.threshold or {}).get("value")
    if raw is None:
        return out                                     # R1: rating and outlooks, shown as they are
    v = Decimal(str(raw))
    op = out.get("operator")
    if op == "monitoring_condition":
        out["display_value"] = f"{display_value(v, 'ratio')} of the acquisition price"
    elif op == "all_gt" and rule is not None and (m := _LAST_N_FY.match(rule.input)):
        out["display_value"] = (f"{label(m['key'])} above {display_value(v, unit or 'INR')} in each of the last "
                                f"{m['n']} full years")
    else:
        out["display_value"] = display_value(v, (t.threshold or {}).get("unit") or unit)
    return out


def _input_hidden(u: dict, t: ComplianceTest, rc: RecordContext) -> bool:
    """An input of a rule test (by record ID, or by metric key and price basis as the evaluator stores it)."""
    kind, rid = u.get("kind"), u.get("record_id")
    if rid is None and kind == "metric":
        band = u.get("price_basis") or "None"
        m = _metric_for(rc, str(u.get("key")), "value" if band == "None" else band, t.reporting_basis)
        rid = m.record_id if m is not None else None
    elif rid is None and kind == "field":
        f = next((x for x in rc.fields.values() if x.field_name == u.get("key")), None)
        rid = f.record_id if f is not None else None
    return rid is not None and rc.hidden(str(kind), rid)


def _masked_actual(actual: Any) -> Any:
    if isinstance(actual, dict):
        return {k: {**v, "value": None, "display_value": MASKED} if isinstance(v, dict) and "value" in v
                else _masked_actual(v) if isinstance(v, dict) else MASKED for k, v in actual.items()}
    return MASKED


def compliance_test(t: ComplianceTest, rc: RecordContext, rule: Any) -> dict:
    """`rule` is the loaded rule definition (s7_policy.loader.Rule) for price-band handling and the input name."""
    actual, unit, simulated = {}, None, False
    av = t.actual_value or {}
    metric = rule.input.removeprefix("metric.") if rule is not None and rule.input.startswith("metric.") else None
    if metric:
        for band, v in av.items():
            m = _metric_for(rc, metric, band, t.reporting_basis)
            unit = unit or (m.unit if m else None)
            simulated = simulated or (m is not None and rc.simulated_metric(m))
            is_status = v in _METRIC_STATUSES
            actual[band] = {"value": None if is_status else v, "status": v if is_status else None,
                            "display_value": None if is_status or v is None else display_value(Decimal(v),
                                                                                              m.unit if m else None),
                            "record_id": idstr(m.record_id) if m else None}
    elif rule is not None and rule.operator == "all_gt":
        used = [rc.fields[str(u["record_id"])] for u in t.inputs_used or ()
                if u.get("kind") == "field" and str(u.get("record_id")) in rc.fields]
        for lbl, v in av.items():
            year, _, other = lbl.partition(" (")
            basis = other.rstrip(")") or None
            f = next((x for x in used if x.period_label == year
                      and (basis is None or x.reporting_basis.value == basis)), None)
            unit = unit or (f.unit if f else None)
            actual[lbl] = {"value": v, "display_value": display_value(Decimal(v), f.unit if f else "INR") if v else None,
                           "record_id": idstr(f.record_id) if f else None}
    else:
        actual = jsonable(av)
    for u in t.inputs_used or ():
        f = rc.fields.get(str(u.get("record_id"))) if u.get("kind") == "field" else None
        doc = rc.ctx.document(f.source_document_id) if f is not None else None
        simulated = simulated or bool(doc is not None and doc.simulated)
    inputs = jsonable(t.inputs_used or [])
    if rc.user is not None and any(_input_hidden(u, t, rc) for u in t.inputs_used or () if isinstance(u, dict)):
        actual = _masked_actual(actual)                          # rests on the bank's figures: status stays
        inputs = [{**u, "value": None} if isinstance(u, dict) and "value" in u else u for u in inputs]
    return {"record_id": str(t.record_id), "version": t.version, "rule_id": t.rule_id,
            "rule_description": t.rule_description, "policy_clause": t.policy_clause,
            "policy_version": t.policy_version, "rules_version": t.rules_version,
            "threshold": _threshold(t, rule, unit), "actual_value": actual, "status": t.status.value,
            "status_reason": t.status_reason, "reviewer_note": t.reviewer_note,
            "inputs_used": inputs, "reporting_basis": t.reporting_basis.value,
            "price_band_handling": rule.price_band if rule is not None else None,
            "deviation_reference": t.deviation_reference, "deviation_approved_by": t.deviation_approved_by,
            "simulated": simulated, "evaluated_at": iso(t.created_at)}
