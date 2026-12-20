"""Long-term patient memory: written only for verified patients, shown only after verification,
curated, per patient, and pruned after the retention period."""

from contextlib import closing
from datetime import time, timedelta

from app.agent.memory import load_memory, prune_expired
from app.agent.state import PatientMemory
from app.core.config import settings
from app.db.database import connect
from tests.helpers import Clock, make_store, response, text, tool_use, triaged, user_texts

VERIFY_MARIA = dict(first_name="Maria", last_name="Gonzalez", dob="1978-03-14")


def rows(db, sql, *args) -> list[tuple]:
    with closing(connect(db)) as conn:
        return [tuple(r) for r in conn.execute(sql, args)]


def prefs(db, patient_id) -> dict[str, str]:
    return dict(rows(db, "SELECT key, value FROM patient_preferences WHERE patient_id = ?", patient_id))


def messages(client) -> str:
    """Everything the agents were sent, minus the fixed system prompt and tool definitions."""
    return str([c["messages"] for c in client.calls])


def maria_books_westlake_morning(db, clock):
    """Call 1: Maria verifies and books a morning dermatology visit at Westlake."""
    store, client, _ = make_store(db, clock=clock)
    session = store.create()
    session.greet()
    slot = session.orchestrator.next_available(doc_id="DOC-005", earliest=time(9), latest=time(11, 45),
                                               limit=1)[0]["start_time"]
    client.script = [
        response(tool_use("v", "verify_patient", **VERIFY_MARIA), tool_use("p", "prepare_booking", doc_id="DOC-005",
                                                                           start_time=slot)),
        response(text("Shall I book it?")),
        response(tool_use("c", "confirm_pending_action")),
        response(text("Done.")), response(text("Done.")),
    ]
    session.triage_model.results = [
        triaged(first_name="Maria", last_name="Gonzalez", reason="skin check", specialty="Dermatology",
                location="westlake", time_of_day="morning", language="Klingon"),
        triaged(confirms_pending="yes"),
    ]
    session.send("A skin check, mornings at Westlake please. Maria Gonzalez, March 14 1978.")
    session.send("Yes")
    assert session.session.scheduling.ledger[-1].verified
    return session


def test_verified_call_writes_curated_preferences_and_outcome(db):
    session = maria_books_westlake_morning(db, Clock())
    assert prefs(db, "PAT-1001") == {  # canonical DB values; "Klingon" isn't a language any doctor speaks
        "preferred_location": "Westlake Health Pavilion", "preferred_time_of_day": "morning",
        "preferred_doctor": "DOC-005"}
    (outcome,), = rows(db, "SELECT outcome FROM patient_interactions WHERE patient_id = 'PAT-1001'")
    assert outcome.startswith("booked Doctor Emily Novak (DOC-005) for ") and outcome.endswith(
        "at Westlake Health Pavilion")
    assert "APT-" not in outcome  # IDs would trip the verifier when repeated in a later call
    assert rows(db, "SELECT session_id FROM patient_interactions") == [(session.session_id,)]


def test_name_match_alone_never_writes_or_reveals_memory(db):
    maria_books_westlake_morning(db, Clock())
    store, client, _ = make_store(db, [response(text("Hi Maria! What's your date of birth?"))],
                                  [triaged(first_name="Maria", last_name="Gonzalez", location="Northside",
                                           time_of_day="evening")])
    session = store.create()
    session.greet()
    session.send("Hi, it's Maria Gonzalez. An evening visit at Northside, please.")
    identity = session.session.identity
    assert identity.lookup.status == "matched" and identity.verified_patient_id is None
    seen = messages(client)
    assert "patient_memory" not in seen and "Westlake" not in seen and "DOC-005" not in seen
    assert prefs(db, "PAT-1001")["preferred_location"] == "Westlake Health Pavilion"  # unverified: not written
    assert rows(db, "SELECT * FROM patient_interactions WHERE session_id = ?", session.session_id) == []


def test_memory_is_offered_after_verification_in_a_new_session(db):
    maria_books_westlake_morning(db, Clock())
    store, client, _ = make_store(db, [
        response(text("Hi Maria, what's your date of birth?")),
        response(tool_use("v", "verify_patient", **VERIFY_MARIA)),
        response(text("Thanks, Maria. Would you like Westlake again, in the morning?")),
        response(text("Great, let me look.")),
    ], [triaged(first_name="Maria", last_name="Gonzalez"), triaged(), triaged()])
    session = store.create()
    session.greet()
    session.send("Hi, this is Maria Gonzalez, I need another appointment")
    assert "patient_memory" not in messages(client)

    session.send("March 14 1978")
    tool_result = client.calls[2]["messages"][-1]["content"][0]["content"]
    assert "Westlake Health Pavilion" in tool_result and "Doctor Emily Novak (DOC-005)" in tool_result

    session.send("Yes, same as last time")
    note, user = client.calls[3]["messages"][-1]["content"], user_texts(client.calls[3])[-1]
    assert "<patient_memory>" in user and "time of day morning" in user and "Previous calls:" in user
    assert "patient_memory" in note and "Westlake Health" not in note  # data stays out of the system note


def test_no_cross_patient_leakage(db):
    maria_books_westlake_morning(db, Clock())
    store, client, _ = make_store(db, [
        response(tool_use("v", "verify_patient", first_name="David", last_name="Thompson", dob="1965-11-02")),
        response(text("Thanks, David. How can I help?")), response(text("Sure.")),
    ], [triaged(first_name="David", last_name="Thompson"), triaged()])
    session = store.create()
    session.greet()
    session.send("David Thompson, born November 2nd 1965")
    session.send("What do you have for me?")
    assert session.session.memory == PatientMemory("PAT-1002")
    seen = messages(client)
    assert "Westlake" not in seen and "DOC-005" not in seen and "patient_memory" not in seen


def test_switching_patient_mid_call_does_not_carry_stated_preferences(db):
    store, _, _ = make_store(db, [
        response(tool_use("v", "verify_patient", **VERIFY_MARIA)), response(text("Thanks, Maria.")),
        response(tool_use("v2", "verify_patient", first_name="Ethan", last_name="Brooks", dob="2016-05-17")),
        response(text("Got it, I have Ethan's record.")),
    ], [triaged(first_name="Maria", last_name="Gonzalez", location="Westlake", preferred_days=["fri", "tue"],
                language="spanish"), triaged()])
    session = store.create()
    session.greet()
    session.send("Maria Gonzalez, 3/14/1978. I like the Westlake clinic, Tuesdays or Fridays, in Spanish.")
    session.send("Actually it's for my son, Ethan Brooks, born May 17 2016")
    state = session.session
    assert state.identity.verified_patient_id == "PAT-1006" and state.memory.patient_id == "PAT-1006"
    assert state.scheduling.request.location == "Westlake"  # short-term request is untouched
    assert prefs(db, "PAT-1001") == {"preferred_location": "Westlake Health Pavilion",
                                     "preferred_days": "tue, fri", "language": "Spanish"}  # canonical
    assert prefs(db, "PAT-1006") == {}
    assert sorted(rows(db, "SELECT patient_id FROM patient_interactions WHERE session_id = ?",
                       session.session_id)) == [("PAT-1001",), ("PAT-1006",)]


def test_retention_hides_then_prunes_old_memory(db):
    clock = Clock()
    maria_books_westlake_morning(db, clock)
    later = clock.now + timedelta(days=settings.memory_retention_days + 1)
    with closing(connect(db)) as conn:
        assert load_memory(conn, "PAT-1001", "another-session", clock.now).preferences
        assert load_memory(conn, "PAT-1001", "another-session", later) == PatientMemory("PAT-1001")
    with closing(connect(db)) as conn:  # a ticket from the same call holds caller details too
        conn.execute("INSERT INTO escalation_tickets (session_id, reason, urgency, callback_eta, caller, created_at) "
                     "VALUES ('s', 'billing', 'routine', 'soon', '{}', ?)", (clock.now.isoformat(timespec="seconds"),))
        conn.commit()
    prune_expired(db, later)
    for table in ("patient_preferences", "patient_interactions", "sessions", "session_turns", "escalation_tickets"):
        assert rows(db, f"SELECT COUNT(*) FROM {table}") == [(0,)]
