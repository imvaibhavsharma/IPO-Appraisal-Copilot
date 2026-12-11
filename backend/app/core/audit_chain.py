"""
Hash chain for append-only audit events. Each event stores the previous event's hash.

Inputs:   event payload dict, previous hash
Outputs:  event hash; chain verification result
Tests:    tests/test_audit_chain.py (implemented): editing any event breaks verification
Design:   docs/design.md §5.5
Status:   done (see docs/file-ownership.md)
"""

from collections.abc import Iterable

from app.core.hashing import manifest_hash

GENESIS = "0" * 64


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
