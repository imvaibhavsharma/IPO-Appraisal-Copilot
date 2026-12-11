from app.core.audit_chain import GENESIS, event_hash, verify_chain


def _chain(payloads):
    events, prev = [], GENESIS
    for p in payloads:
        h = event_hash(p, prev)
        events.append({"payload": p, "prev_hash": prev, "hash": h})
        prev = h
    return events


def test_valid_chain():
    assert verify_chain(_chain([{"a": 1}, {"b": 2}, {"c": 3}])) == (True, None)


def test_tampered_event_detected():
    events = _chain([{"a": 1}, {"b": 2}, {"c": 3}])
    events[1]["payload"]["b"] = 999
    assert verify_chain(events) == (False, 1)
