"""
Limits and headroom on the Policy checks screen (contract `LimitRow`): the rows of the IC Note's limits tables
(catalogue/ic_note_template.yaml `limit_rows`: the bank's limits and its regulatory limits), each read from the case's
latest records and evaluated by s7_policy/limits.evaluate_limits. Nothing is stored and nothing is decided here: the
same records the IC Note prints, put through the module that owns the rule.

- limit: the limit metric (the bank's percentage from its policy overlay x the bank figure, s6 bank_metrics).
- utilisation: the current exposure the bank's table uses for that limit, as on its document's date (the row's
  caveat says what it includes: the portfolio tentative exposure already includes pending IPO amounts, so pending
  is 0 and nothing is counted twice). A per-issue limit (the table's available is the limit itself) has nothing used
  before this application.
- amount tested: the expected allotment (metric allotment_amount_25x: the analyst's application / 25), the amount R6
  tests, because the policy's limits are in terms of allotment; never the application itself. No application set:
  0, and the headroom is the bank's amount available.
- A limit or current figure the version lacks, an exposure date that is not known, or a case with no as-of time:
  Manual review with the reason, never a guess.
- binding: the smallest headroom of the rows that have one.
- A row whose limit or current figure rests on a document above the user's clearance shows "Restricted
  (Confidential)" for its amounts (as on the Fields page); its status and reason stay.

Inputs:   DB session, case, CaseContext, user, rule set (its bank_limits give the clauses)
Outputs:  LimitRow dicts plus `table` (the IC Note table the row is printed in)
Tests:    tests/test_limits_view.py
Design:   docs/design.md §7.2, §8.1, §10.1
Status:   done (see docs/file-ownership.md)
"""

from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from app.api.audit_masking import AuditMask
from app.api.fields import MASKED
from app.api.serializers import CaseContext, dec, display_value, latest_versions
from app.models.calculated_metric import CalculatedMetric
from app.models.case import Case
from app.models.enums import Availability, PriceBasis, RuleStatus
from app.models.extracted_field import ExtractedField
from app.models.user import User
from app.pipeline.s7_policy.limits import LimitInput, evaluate_limits
from app.pipeline.s8_generate.ic_note import load_sections

AMOUNTS = ("limit", "utilisation", "pending", "amount_tested", "headroom")
NO_AMOUNT = "no amount tested: the headroom is the amount available"
ALLOTMENT = "allotment_amount_25x"                    # the expected allotment R6 tests (calculations.yaml)


def _tables() -> list[tuple[str, dict[str, Any]]]:
    return [(s["name"], r) for s in load_sections() for r in s.get("limit_rows") or ()]


def limit_rows(db: Session, case: Case, ctx: CaseContext, user: User, rules: Any) -> list[dict[str, Any]]:
    metrics = {m.metric: m for m in latest_versions(db, CalculatedMetric, case.id) if m.price_basis == PriceBasis.NONE}
    fields = {f.field_name: f for f in latest_versions(db, ExtractedField, case.id)
              if f.availability == Availability.AVAILABLE and isinstance(f.value, Decimal)}
    clauses = {name: clause for name, _, clause in getattr(rules, "bank_limits", ())}
    pinned = ctx.document(case.exposure_document_id)
    allotment = metrics.get(ALLOTMENT)
    amount = allotment.result if allotment is not None and allotment.result is not None else None
    mask = AuditMask(ctx, user)

    out = []
    for table, spec in _tables():
        lim = metrics.get(spec["limit"])
        cur = fields.get(spec["current"]) if spec.get("current") else None
        per_issue = not spec.get("current") and spec.get("available") == spec["limit"]
        limit = lim.result if lim is not None else None
        used = cur.value if cur is not None else (Decimal(0) if per_issue else None)
        src = ctx.document(cur.source_document_id) if cur is not None else pinned
        as_on = src.document_date if src is not None else None
        clause = clauses.get(spec.get("param", ""), "")

        if limit is None or used is None:
            missing = "limit" if limit is None else "current exposure"
            why = lim.note if lim is not None and lim.note else "not available in this version"
            status, reason, room = RuleStatus.MANUAL_REVIEW, f"{missing} {why}", None
        elif as_on is None or case.appraisal_as_of is None:
            status, room = RuleStatus.MANUAL_REVIEW, None
            reason = "the date of the exposure figure is not known" if as_on is None else "the case has no as-of time"
        else:
            row = evaluate_limits([LimitInput(spec["label"], clause, limit, used)], amount or Decimal(0),
                                  snapshot_as_on=as_on, as_of=case.appraisal_as_of)[0]
            status, reason, room = row.status, row.status_reason, row.headroom
            reason += f"; {NO_AMOUNT}" if amount is None else "; amount tested: the expected allotment (application / 25)"
        if spec.get("caveat"):
            reason += f"; current exposure: {spec['caveat']}"

        values = {"limit": limit, "utilisation": used, "pending": Decimal(0) if used is not None else None,
                  "amount_tested": amount or Decimal(0), "headroom": room}
        hidden = (lim is not None and mask.restricted("metric", lim.record_id)) or (
            cur is not None and mask.restricted("field", cur.record_id))
        out.append({"table": table, "name": spec["label"], "clause": clause,
                    **{k: None if hidden and k != "amount_tested" else dec(v) for k, v in values.items()},
                    "display": {k: MASKED if hidden and k != "amount_tested" else
                                (display_value(v, "INR") if v is not None else None) for k, v in values.items()},
                    "status": status.value, "status_reason": reason, "binding": False,
                    "snapshot_as_on": as_on.isoformat() if as_on else None,
                    "simulated": bool(src is not None and src.simulated), "_room": room})

    known = [r for r in out if r["_room"] is not None]
    if known:
        min(known, key=lambda r: r["_room"])["binding"] = True
    for r in out:
        del r["_room"]
    return out
