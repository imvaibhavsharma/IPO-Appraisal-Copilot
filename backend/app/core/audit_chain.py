"""
Hash chain for append-only audit events. Each event stores the previous event's hash.

append_event() is the one way the application writes an Audit Event: it takes the last stored hash, hashes the
new event onto it and adds the row. On PostgreSQL a transaction-level advisory lock serialises appends so two
writers can never fork the chain; SQLite (local, tests) has a single writer.

Inputs:   event payload dict, previous hash; or a session and the event's fields
Outputs:  event hash; chain verification result; appended AuditEvent; verify_stored_chain(session)
Tests:    tests/test_audit_chain.py (implemented): editing any event breaks verification
Design:   docs/design.md §5.5
Status:   done (see docs/file-ownership.md)
"""

from collections.abc import Iterable
from importlib import metadata
from typing import TYPE_CHECKING, Any

from sqlalchemy import select, text

from app.core.hashing import manifest_hash

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from app.models.audit_event import AuditEvent

GENESIS = "0" * 64
_CHAIN_LOCK = 7_420_001          # PostgreSQL advisory lock key for the audit chain

try:
    CODE_VERSION = metadata.version("ipo-appraisal-copilot")
except metadata.PackageNotFoundError:  # running from a source checkout without an install
    CODE_VERSION = "0.1.0"


def event_hash(payload: dict, prev_hash: str) -> str:
    return manifest_hash({"prev": prev_hash, "payload": payload})


def verify_chain(events: Iterable[dict]) -> tuple[bool, int | None]:
    """events: dicts with keys payload, prev_hash, hash, in insertion order.
    Returns (ok, index_of_first_bad_event)."""
    prev = GENESIS
    for i, e in enumerate(events):
        if e["prev_hash"] != prev or event_hash(e["payload"], prev) != e["hash"]:
            return False, i
        prev = e["hash"]
    return True, None


def append_event(session: "Session", **fields: Any) -> "AuditEvent":
    """Add one Audit Event chained onto the last stored one. Fields are AuditEvent columns (actor, action,
    record_type, record_id, case_id, before_value, after_value, reason, ...); code_version defaults to the
    package version. The caller commits."""
    from app.models.audit_event import AuditEvent

    if session.get_bind().dialect.name == "postgresql":
        session.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": _CHAIN_LOCK})
    session.flush()                                   # earlier events in this session take their seq first
    prev = session.scalars(select(AuditEvent.hash).order_by(AuditEvent.seq.desc()).limit(1)).first() or GENESIS
    fields.setdefault("code_version", CODE_VERSION)
    event = AuditEvent(prev_hash=prev, **fields)
    event.hash = event_hash(event.hash_payload(), prev)
    session.add(event)
    session.flush()
    return event


def verify_stored_chain(session: "Session") -> tuple[bool, int | None]:
    """Verify every stored event in seq order; returns (ok, seq of the first bad event)."""
    from app.models.audit_event import AuditEvent

    rows = session.scalars(select(AuditEvent).order_by(AuditEvent.seq)).all()
    ok, bad = verify_chain({"payload": r.hash_payload(), "prev_hash": r.prev_hash, "hash": r.hash} for r in rows)
    return ok, (rows[bad].seq if bad is not None else None)
