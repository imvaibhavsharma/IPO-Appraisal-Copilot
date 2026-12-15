"""
The reviewer's confirmation of the policy version (decision 15 Dec 2026): lifts the Manual review cap that an
unconfirmed policy puts on the conclusion, for one exact rule set.

- The bank's policy extract prints no version, approval or effective date, so the loaded rules stay UNCONFIRMED
  (Data Document: "policy version uncertain → block automated compliance conclusion"). A reviewer who has checked
  the version with the bank records it: the version label, its date if known, and a reason. The record is an
  audit event ("policy.version_confirmed": append-only, hash-chained, with the reviewer and the reason), never an
  edit of the rules file.
- A confirmation holds only for the rule set it was given on: the rules version and a fingerprint of every rule
  (id, input, operator, threshold, band handling, clause). Any later change to the rules or the bank's overlay
  needs a new confirmation; the old one is shown as not applying.
- The confirmation changes nothing but the cap: rule statuses, Manual review items and failures stay as they are.

Inputs:   DB session, case ID, the case's loaded RuleSet
Outputs:  the applying confirmation (dict) or None; is_confirmed(...)
Tests:    tests/test_policy_confirmation.py
Design:   docs/design.md §8.2, §14.1
Status:   done (see docs/file-ownership.md)
"""

import hashlib
import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.audit_event import AuditEvent

ACTION = "policy.version_confirmed"


def fingerprint(rules: Any) -> str:
    """SHA-256 of the rule set's content: a confirmation applies to exactly these rules."""
    body = [{"id": r.id, "input": r.input, "operator": r.operator, "threshold": dict(r.threshold),
             "price_band": r.price_band, "clause": r.clause, "years_basis": r.years_basis,
             "alternative": dict(r.alternative) if r.alternative else None} for r in rules.rules]
    raw = json.dumps({"rules_version": rules.rules_version, "rules": body,
                      "bank_limits": [list(x) for x in getattr(rules, "bank_limits", ())]}, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def latest(session: Session, case_id: Any) -> AuditEvent | None:
    return session.scalars(select(AuditEvent).where(AuditEvent.case_id == case_id, AuditEvent.action == ACTION)
                           .order_by(AuditEvent.seq.desc())).first()


def confirmation(session: Session, case_id: Any, rules: Any) -> dict[str, Any] | None:
    """The latest confirmation, with `applies` False when the rules have changed since it was given."""
    ev = latest(session, case_id)
    if ev is None:
        return None
    after = dict(ev.after_value or {})
    return {**after, "confirmed_by": ev.actor, "reason": ev.reason, "seq": ev.seq,
            "applies": after.get("fingerprint") == fingerprint(rules)}


def is_confirmed(session: Session, case_id: Any, rules: Any) -> bool:
    if rules.confirmed:
        return True
    c = confirmation(session, case_id, rules)
    return bool(c and c["applies"])
