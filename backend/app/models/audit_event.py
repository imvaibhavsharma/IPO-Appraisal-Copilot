"""
Audit Event (required record): user/system action, timestamp, before/after value, reason, version
(problem statement §5), plus record type and ID, source file, page/section, model and prompt version, code
version, previous event hash and event hash. Events are ordered by `seq`; each stores the hash of the one
before it (core/audit_chain.py), so editing or deleting a row breaks the chain. Append-only.

`hash_payload()` returns exactly what is hashed, so the chain can be verified from stored rows.

Inputs:   -
Outputs:  SQLAlchemy model `AuditEvent`
Tests:    tests/test_models.py (chain verifies after reload; a direct SQL edit is detected)
Design:   docs/design.md §5.5, §10.2
Status:   done (see docs/file-ownership.md)
"""

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, JSONType, utcnow


class AuditEvent(Base):
    __tablename__ = "audit_events"
    __append_only__ = True

    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)   # chain order
    event_id: Mapped[uuid.UUID] = mapped_column(default=uuid.uuid4, unique=True)
    case_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("cases.id"), index=True)

    actor: Mapped[str] = mapped_column(String(80))         # user ID or system component
    action: Mapped[str] = mapped_column(String(80))        # e.g. field.correct, exception.resolve
    timestamp: Mapped[datetime] = mapped_column(default=utcnow)
    record_type: Mapped[str] = mapped_column(String(60))
    record_id: Mapped[uuid.UUID | None]
    version: Mapped[int | None]                            # record version after the action
    before_value: Mapped[Any | None] = mapped_column(JSONType)
    after_value: Mapped[Any | None] = mapped_column(JSONType)
    reason: Mapped[str | None]                             # mandatory for human corrections (API enforces)

    source_document_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("documents.id"))
    page_ref: Mapped[dict[str, Any] | None]                # {"page_index", "page_label", "section"}
    model_id: Mapped[str | None] = mapped_column(String(120))
    prompt_version: Mapped[str | None] = mapped_column(String(40))
    code_version: Mapped[str | None] = mapped_column(String(40))

    prev_hash: Mapped[str] = mapped_column(String(64))
    hash: Mapped[str] = mapped_column(String(64), unique=True)

    def __init__(self, **kw: Any) -> None:
        # Set now, not at flush: the hash is computed before the row is written.
        kw.setdefault("event_id", uuid.uuid4())
        kw.setdefault("timestamp", utcnow())
        super().__init__(**kw)

    def hash_payload(self) -> dict[str, Any]:
        """Everything except seq and the hashes. Values hash the same before and after a database round
        trip: UUIDs, Decimals and timestamps become strings (UTC, ISO 8601)."""

        def s(v: Any) -> Any:
            return None if v is None else str(v)

        ts = self.timestamp
        return {
            "event_id": s(self.event_id),
            "case_id": s(self.case_id),
            "actor": self.actor,
            "action": self.action,
            "timestamp": ts.astimezone(UTC).isoformat() if ts else None,
            "record_type": self.record_type,
            "record_id": s(self.record_id),
            "version": self.version,
            "before_value": self.before_value,
            "after_value": self.after_value,
            "reason": self.reason,
            "source_document_id": s(self.source_document_id),
            "page_ref": self.page_ref,
            "model_id": self.model_id,
            "prompt_version": self.prompt_version,
            "code_version": self.code_version,
        }
