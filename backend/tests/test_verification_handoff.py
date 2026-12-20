"""Caller not found: say so plainly, then hand off to staff with the requested booking (in code)."""

from contextlib import closing

import pytest

from app.agent.identity import verification_exhausted, verify_patient
from app.agent.persistence import dump_state, load_state
from app.agent.state import IdentityState, SessionState
from app.agent.tools.base import ToolError
from app.db.database import connect
from tests.helpers import make_session, response, text, tool_use, triaged


def test_failures_counted_neutral_message_and_no_check_after_exhaustion(db):
    identity = IdentityState()
    with pytest.raises(ToolError) as wrong_dob:
        verify_patient(identity, "Maria", "Gonzalez", "1999-01-01", db_path=db)  # real name, wrong DOB
    with pytest.raises(ToolError) as unknown:
        verify_patient(identity, "Laura", "Brian", "1998-11-19", db_path=db)  # not a patient
    # Identical wording either way: callers can't learn which names are on file.
    assert str(wrong_dob.value).split(" Tell")[0] == str(unknown.value).split(" Tell")[0]
    with pytest.raises(ToolError) as again:  # limits are per name: a second miss for Laura uses hers up
        verify_patient(identity, "Laura", "Brian", "1998-11-20", db_path=db)
    assert identity.failed_verifications == 3 and verification_exhausted(identity)
    assert "don't ask again" in str(again.value)

    with pytest.raises(ToolError, match="clinic staff"):  # no further guesses, right or wrong
        verify_patient(identity, "Maria", "Gonzalez", "1978-03-14", db_path=db)
    assert identity.verified_patient_id is None and verification_exhausted(identity)


def test_failure_count_survives_restart():
    state = SessionState.new("s1")
    state.identity.failed_verifications = 1
    assert load_state(dump_state(state), []).identity.failed_verifications == 1


def test_unknown_caller_handed_off_with_booking_after_second_failure(db):
    session, client, _ = make_session(db)
    start = session.orchestrator.next_available(doc_id="DOC-009", limit=1)[0]["start_time"]
    bad = dict(first_name="Laura", last_name="Brian", dob="1998-11-19")
    client.script = [
        # turn 1: prepare (works before verification), then a failed verification
        response(tool_use("a", "prepare_booking", doc_id="DOC-009", start_time=start, reason="eczema"),
                 tool_use("b", "verify_patient", **bad)),
        response(text("I couldn't find a record matching those details. Could you spell your last name?")),
        # turn 2: second failure; the model even asks to transfer, which code overrides
        response(tool_use("c", "verify_patient", **bad)),
        response(text("Shall I transfer you to a supervisor?")),
    ]
    session.triage_model.results = [triaged(intents=["book_appointment"]), triaged(intents=["book_appointment"])]

    first = session.send("Book Doctor Mendez for my eczema. I'm Laura Brian, born 11/19/1998")
    assert first.startswith("I couldn't find a record") and session.session.conversation.escalation_ticket is None

    reply = session.send("B R I A N, November 19 1998")
    assert reply.startswith("I couldn't find a patient record matching those details")
    assert "new to our clinic" in reply and "finish booking Doctor Laura Mendez" in reply
    assert "ESC-0001" in reply and "within 1 business day" in reply and "supervisor" not in reply.lower()

    state = session.session
    assert state.conversation.escalation_ticket == "ESC-0001" and state.scheduling.pending is None
    ticket = session.escalation_queue.tickets[-1]
    assert ticket["requested_action"].startswith("To confirm, that's Doctor Laura Mendez")
    assert "possible new patient" in ticket["reason"]
    with closing(connect(db)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM slot_holds").fetchone()[0] == 0
    client.script = [response(text("Is there anything else I can help with?"))]
    session.send("hello?")  # still answered; stays with staff on the same ticket
    assert state.conversation.escalation_ticket == "ESC-0001" and len(session.escalation_queue.tickets) == 1


def test_retries_within_one_caller_turn_count_once(db):
    """Eval case i01: the model called verify_patient twice in one turn with the same wrong DOB."""
    identity = IdentityState()
    for _ in range(3):
        with pytest.raises(ToolError):
            verify_patient(identity, "Maria", "Gonzalez", "1999-01-01", db_path=db, turn=2)
    assert identity.failed_verifications == 1 and not verification_exhausted(identity)
    with pytest.raises(ToolError):
        verify_patient(identity, "Maria", "Gonzalez", "1999-01-02", db_path=db, turn=3)
    assert verification_exhausted(identity)


def test_double_tool_call_in_one_turn_does_not_hand_off(db):
    session, client, _ = make_session(db)
    bad = dict(first_name="Maria", last_name="Gonzalez", dob="1999-01-01")
    client.script = [
        response(tool_use("a", "verify_patient", **bad), tool_use("b", "verify_patient", **bad)),
        response(text("I couldn't find a record matching those details. Could you repeat your date of birth?")),
    ]
    session.triage_model.results = [triaged(intents=["view_appointments"])]
    reply = session.send("What appointments do I have? Maria Gonzalez, January 1 1999")
    assert reply.startswith("I couldn't find a record") and session.session.conversation.escalation_ticket is None
