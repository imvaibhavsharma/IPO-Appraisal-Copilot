"""
Policy Rule: one versioned rule row loaded from catalogue/policy_rules.yaml (via s7_policy/loader.py).
A rule edit never updates a row: it creates a new rules_version under maker-checker approval, and a case
keeps the rules_version it ran with. Append-only.

Inputs:   -
Outputs:  SQLAlchemy model `PolicyRule`
Tests:    tests/test_models.py
Design:   docs/design.md §4.8, §5.6, §8
Status:   done (see docs/file-ownership.md)
"""

from datetime import datetime
from typing import Any

from sqlalchemy import String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, IdMixin, utcnow


class PolicyRule(IdMixin, Base):
    __tablename__ = "policy_rules"
    __table_args__ = (UniqueConstraint("rules_version", "rule_id"),)
    __append_only__ = True

    rules_version: Mapped[str] = mapped_column(String(40), index=True)
    policy_version: Mapped[str] = mapped_column(String(40))        # "UNCONFIRMED" caps the conclusion
    rule_id: Mapped[str] = mapped_column(String(20))
    description: Mapped[str]
    clause: Mapped[str] = mapped_column(String(200))
    input_ref: Mapped[str] = mapped_column(String(120))           # e.g. metric.market_cap_post_issue
    operator: Mapped[str] = mapped_column(String(40))             # from the evaluator's fixed operator set
    threshold: Mapped[dict[str, Any]]
    price_band: Mapped[str] = mapped_column(String(40))
    on_missing: Mapped[str] = mapped_column(String(40))
    active: Mapped[bool] = mapped_column(default=True)
    created_by: Mapped[str] = mapped_column(String(80), default="system:s7_policy")
    approved_by: Mapped[str | None] = mapped_column(String(80))   # checker; must differ from the maker
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
