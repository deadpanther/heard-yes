"""Short-term memory: write-through persistence, restart, the session cache, and working memory
(triage-extracted visit details in the scheduling request)."""

import gc
from contextlib import closing
from datetime import date, datetime, timedelta

import pytest

from app.agent.identity import verify_patient
from app.agent.persistence import dump_state, load_session, load_state
from app.agent.state import Turn
from app.db.database import connect
from tests.helpers import (
    Clock, make_orchestrator, make_session, make_store, response, text, tool_use, triaged, user_texts,
)

MARIA = ("Maria", "Gonzalez", "1978-03-14")
ECZEMA = triaged(intents=["discover_doctors"], reason="eczema treatment", specialty="Dermatology")


def first_slot(orch, doc_id, **kw) -> datetime:
    return datetime.fromisoformat(orch.next_available(doc_id=doc_id, limit=1, **kw)[0]["start_time"])


# ---- persistence -------------------------------------------------------------------

def test_state_round_trips_through_json(db):
    orch, state = make_orchestrator(db)
    verify_patient(state.identity, *MARIA, db_path=db)
    orch.merge_request(reason="checkup", preferred_days="tue, thu")
    orch.list_appointments()
    orch.prepare_booking("DOC-002", first_slot(orch, "DOC-002"))
    restored = load_state(dump_state(state), state.conversation.transcript)
    assert restored == state and restored.scheduling.known_app_ids  # sets, frozen dataclasses, pending
    assert "transcript" not in dump_state(state)


def test_session_survives_restart_and_fresh_agent_gets_full_transcript(db):
    store, _, _ = make_store(db, [response(text("Doctor Novak and Doctor Mendez treat eczema."))], [ECZEMA])
    session = store.create()
    session.greet()
    session.send("who is available for eczema treatment?")
    before = session.session

    restarted, client, _ = make_store(db, [response(text("Which doctor would you like?"))],
                                      [triaged(earliest_time="10:00", latest_time="10:00")])
    again = restarted[session.session_id]
    after = again.session
    assert again is not session and after.conversation.transcript == before.conversation.transcript
    assert (after.identity, after.scheduling, after.conversation.active_agent) == (
        before.identity, before.scheduling, "scheduling")

    again.send("can you book an appointment for me at 10AM?")
    catch_up = user_texts(client.calls[0])[0]
    assert catch_up.startswith("Conversation since you last spoke:")
    for line in ("Thank you for calling", "Caller: who is available for eczema treatment?",
                 "Doctor Novak and Doctor Mendez", "Caller: can you book an appointment for me at 10AM?"):
        assert line in catch_up
    assert '"reason": "eczema treatment"' in catch_up
    stored = load_session(db, session.session_id)
    assert stored.conversation.transcript == after.conversation.transcript
    assert stored.scheduling.request.earliest_time == "10:00"


def test_cache_evicts_by_size_and_idle_time_and_reloads_from_db(db):
    now = [0.0]
    store, _, _ = make_store(db, max_sessions=1, idle_ttl_seconds=60, monotonic=lambda: now[0])
    a, b = store.create(), store.create()
    a.greet(), b.greet()
    a_id, b_id = a.session_id, b.session_id
    assert list(store) == [b_id]  # size 1: a evicted
    assert store[a_id] is a  # still referenced elsewhere (e.g. a voice receiver): same object
    del b
    gc.collect()
    b2 = store.get(b_id)  # as the routes and the voice lookup call it; nothing holds b: restored from SQLite
    assert b2.session.conversation.transcript[0].text.startswith("Thank you for calling")

    now[0] += 61
    assert store.get("unknown-id") is None and len(store) == 0  # idle sessions dropped
    assert store[b_id] is b2


def test_unknown_or_unreadable_session_is_a_miss(db):
    store, _, _ = make_store(db)
    assert store.get("nope") is None and "nope" not in store
    with pytest.raises(KeyError):
        del store["nope"]


# ---- working memory ----------------------------------------------------------------

def test_triage_visit_details_land_in_request_without_tool_calls(db):
    session, client, _ = make_session(
        db, [response(text("Doctors Novak and Mendez treat eczema.")), response(text("Which doctor?"))],
        [ECZEMA, triaged(earliest_time="10:00", latest_time="10 AM", preferred_days=["thu"], time_of_day="morning")])
    session.send("who is available for eczema treatment?")
    assert '"reason": "eczema treatment"' in user_texts(client.calls[0])[-1]  # merged before the agent ran
    session.send("can you book me at 10AM, Thursday morning?")
    request = session.session.scheduling.request
    assert (request.reason, request.specialty, request.earliest_time, request.latest_time,
            request.preferred_days, request.time_of_day) == (
        "eczema treatment", "Dermatology", "10:00", None, "thu", "morning")  # bad time dropped; None never erases
    assert not any(b.type == "tool_use" for c in client.script for b in c.content)
    assert session.session.caller_details()["preferred_days"] == "thu"


def test_eczema_call_regression_reason_reaches_prepare_booking(db):
    """The reported call: the reason given while exploring must not be asked for again."""
    session, client, _ = make_session(db)
    slot = session.orchestrator.next_available(doc_id="DOC-009", limit=1)[0]["start_time"]
    client.script = [
        response(text("Hello! How can I help you today?")),
        response(text("Doctor Emily Novak and Doctor Laura Mendez both treat eczema.")),
        response(text("Which doctor would you like, Doctor Novak or Doctor Mendez?")),
        response(tool_use("p", "prepare_booking", doc_id="DOC-009", start_time=slot)),  # no reason given
        response(text("I found an opening with Doctor Mendez.")),
    ]
    session.triage_model.results = [
        triaged(intents=["greeting"]), ECZEMA,
        triaged(intents=["book_appointment"], earliest_time="10:00", latest_time="10:00"),
        triaged(intents=["book_appointment"]),
    ]
    for line in ("hello", "who is available for eczema treatment?",
                 "can you book an appointment for me at 10AM?", "Laura"):
        reply = session.send(line)

    pending = session.session.scheduling.pending
    assert pending.doc_id == "DOC-009" and pending.reason == "eczema treatment"
    assert "To confirm, that's Doctor Laura Mendez" in reply and "reason" not in reply.lower()
    laura_turn = user_texts(client.calls[3])[-1]  # what the agent saw when the caller said "Laura"
    assert '"reason": "eczema treatment"' in laura_turn and '"earliest_time": "10:00"' in laura_turn


def test_reason_is_optional_and_recorded_as_not_stated(db):
    """Eval regression (m03, t01, t06...): a missing reason blocked the hold. Now it never blocks."""
    orch, state = make_orchestrator(db)
    verify_patient(state.identity, *MARIA, db_path=db)
    prepared = orch.prepare_booking("DOC-002", first_slot(orch, "DOC-002"))
    assert prepared["prepared"] == "book" and state.scheduling.pending.reason is None
    state.conversation.transcript = [*state.conversation.transcript, Turn("caller", "yes")]
    state.conversation.confirmation = "yes"
    app_id = orch.confirm()["app_id"]
    with closing(connect(db)) as conn:
        assert conn.execute("SELECT reason FROM appointments WHERE app_id = ?", (app_id,)).fetchone()[0] == "Not stated"


# ---- restored pending actions --------------------------------------------------------

def _pending_then_restart(db, clock):
    store, client, _ = make_store(db, clock=clock)
    session = store.create()
    session.greet()
    verify_patient(session.session.identity, *MARIA, db_path=db)
    slot = first_slot(session.orchestrator, "DOC-002", from_date=date.today() + timedelta(days=2)).isoformat(
        timespec="minutes")
    client.script = [response(tool_use("p", "prepare_booking", doc_id="DOC-002", start_time=slot, reason="checkup")),
                     response(text("Shall I book it?"))]
    session.triage_model.results = [triaged()]
    session.send("Book Doctor Okafor's first opening")
    clock.now += timedelta(minutes=30)  # the 5-minute hold is long gone
    restarted, client2, _ = make_store(db, [response(tool_use("c", "confirm_pending_action")),
                                            response(text("Done.")), response(text("Done."))],
                                       [triaged(confirms_pending="yes")], clock=clock)
    return restarted[session.session_id], slot


def test_restored_pending_booking_with_expired_hold_books_if_slot_still_free(db):
    session, slot = _pending_then_restart(db, Clock())
    assert session.session.scheduling.pending.start_time == slot
    reply = session.send("Yes")
    txn = session.session.scheduling.ledger[-1]
    assert txn.verified and txn.start_time == slot and txn.app_id in reply


def test_restored_pending_booking_with_expired_hold_fails_safely_if_slot_taken(db):
    clock = Clock()
    session, slot = _pending_then_restart(db, clock)
    other, _ = make_orchestrator(db, session_id="other-caller", clock=clock)
    other.prepare_booking("DOC-002", datetime.fromisoformat(slot), "x")  # grabs it
    session.send("Yes")
    result = next(m for m in session.agents["scheduling"].history if hasattr(m, "results")).results[0]
    assert result.is_error and "hold expired and that slot is gone" in result.content
    assert session.session.scheduling.pending is None and session.session.scheduling.ledger == []


def test_session_idle_past_ttl_comes_back_unverified(db):
    """A leaked session id must not act as the verified patient long after the call."""
    from app.agent.identity import verify_patient
    from app.agent.persistence import persist_turn
    from app.agent.state import SessionState

    state = SessionState.new("old-call")
    verify_patient(state.identity, "Maria", "Gonzalez", "1978-03-14", db)
    persist_turn(db, state, 0, None, datetime(2026, 1, 1, 9, 0))
    fresh = load_session(db, "old-call", timedelta(minutes=30), now=datetime(2026, 1, 1, 9, 20))
    stale = load_session(db, "old-call", timedelta(minutes=30), now=datetime(2026, 1, 1, 9, 31))
    assert fresh.identity.verified_patient_id == "PAT-1001"
    assert stale.identity.verified_patient_id is None


def test_restored_idle_session_stays_unverified_through_the_next_turn(db):
    """Through the real store: the old session comes back unverified, and nothing re-verifies it
    from the stored name and date of birth."""
    from app.agent.tools.base import ToolError

    old = Clock(datetime.now() - timedelta(hours=2))
    store, _, _ = make_store(db, clock=old)
    session = store.create()
    verify_patient(session.session.identity, "Maria", "Gonzalez", "1978-03-14", db)
    session.greet()  # written through with the old timestamp

    restarted, _, _ = make_store(db, [response(text("How can I help?"))], [triaged(intents=["view_appointments"])])
    again = restarted[session.session_id]
    assert again.session.identity.verified_patient_id is None
    again.send("What appointments do I have?")
    assert again.session.identity.verified_patient_id is None
    with pytest.raises(ToolError, match="not verified"):
        again.orchestrator.list_appointments()
