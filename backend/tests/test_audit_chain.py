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


def test_append_event_chains_onto_the_last_stored_event(session):
    from app.core.audit_chain import append_event, verify_stored_chain

    first = append_event(session, actor="user:analyst", action="case.create", record_type="case")
    second = append_event(session, actor="system:s1_ingest", action="document.ingested", record_type="document",
                          after_value={"file_name": "rhp.pdf"})
    session.commit()
    assert first.prev_hash == GENESIS and second.prev_hash == first.hash
    assert second.code_version
    assert verify_stored_chain(session) == (True, None)
