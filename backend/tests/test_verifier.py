from contextlib import closing
from datetime import datetime

from app.agent.identity import verify_patient
from app.agent.normalize import normalize_for_speech
from app.agent.verifier import check_reply, verify_ledger
from app.db.database import connect
from tests.helpers import caller_says, make_orchestrator


def booked_session(db):
    orch, state = make_orchestrator(db)
    verify_patient(state.identity, "Maria", "Gonzalez", "1978-03-14", db_path=db)
    start = datetime.fromisoformat(orch.next_available(doc_id="DOC-002", limit=1)[0]["start_time"])
    orch.prepare_booking("DOC-002", start, "x")
    caller_says(state, "yes", confirmation="yes")
    return orch, state, orch.confirm()


def test_ledger_verified_against_db(db):
    _, state, done = booked_session(db)
    assert verify_ledger(state.scheduling, db) == []
    assert state.scheduling.ledger[-1].verified is True
    turn = state.conversation.caller_turn
    exact = normalize_for_speech(done["confirmation"])
    assert check_reply(exact, state.scheduling, turn) == []
    # Right ID, but no date/time (or a wrong one): not an exact report of the transaction.
    assert check_reply(f"You're booked. Your appointment ID is {done['app_id']}.", state.scheduling, turn)


def test_tampered_db_fails_verification(db):
    _, state, done = booked_session(db)
    with closing(connect(db)) as conn:  # something else changed the row after "success"
        conn.execute("UPDATE appointments SET status='cancelled' WHERE app_id = ?", (done["app_id"],))
        conn.commit()
    problems = verify_ledger(state.scheduling, db)
    assert problems and state.scheduling.ledger[-1].verified is False
    assert check_reply("You're all set.", state.scheduling, state.conversation.caller_turn)


def test_false_claims_rejected(db):
    orch, state = make_orchestrator(db)
    state.scheduling.known_times = {"09:00", "10:00"}  # as if a tool had offered them
    caller_says(state, "book it")
    turn = state.conversation.caller_turn
    assert check_reply("You're all set for Monday at 9 AM.", state.scheduling, turn)
    assert check_reply("I've cancelled your appointment.", state.scheduling, turn)
    assert check_reply("Your appointment ID is APT-99999.", state.scheduling, turn)
    # Questions and offers are not claims.
    assert check_reply("Shall I book Monday at 9 AM? Would you like it booked?", state.scheduling, turn) == []
    assert check_reply("I have 9 AM or 10 AM with Doctor Okafor.", state.scheduling, turn) == []


def test_completion_claim_must_be_this_turn(db):
    _, state, _ = booked_session(db)
    verify_ledger(state.scheduling, db)
    caller_says(state, "thanks, and can I also book with Doctor Chen?")
    assert check_reply("You're booked with Doctor Chen too.", state.scheduling, state.conversation.caller_turn)


def test_ids_from_list_appointments_are_allowed(db):
    orch, state = make_orchestrator(db)
    verify_patient(state.identity, "Maria", "Gonzalez", "1978-03-14", db_path=db)
    listed = orch.list_appointments()
    assert listed
    assert check_reply(f"You have appointment {listed[0]['app_id']}.", state.scheduling,
                       state.conversation.caller_turn) == []


import pytest  # noqa: E402


@pytest.mark.parametrize("reply,is_claim", [
    ("You're scheduled for Friday.", True),
    ("I've scheduled you for Friday.", True),
    ("Your slot is reserved.", True),
    ("All done, see you then.", True),
    ("I got you down for 3 PM.", True),
    ("Your appointment has been cancelled.", True),
    ("Friday is booked solid, but Monday is open.", False),
    ("Shall I schedule you for Friday?", False),
    ("I can schedule you for Friday at 3 PM or Monday at 9 AM.", False),
    ("Doctor Novak is booked up this week.", False),
])
def test_completion_phrases(db, reply, is_claim):
    _, state = make_orchestrator(db)
    state.scheduling.known_times = {"09:00", "15:00"}  # as if a tool had offered them
    caller_says(state, "hi")
    assert bool(check_reply(reply, state.scheduling, state.conversation.caller_turn)) is is_claim



def test_curly_apostrophe_claims_rejected(db):
    """Eval issue 2: 20% of replies used a typographic apostrophe, which the verifier missed."""
    _, state = make_orchestrator(db)
    caller_says(state, "book it")
    turn = state.conversation.caller_turn
    for claim in ["You\u2019re all set for Monday at 9 AM.", "I\u2019ve booked you in."]:
        assert check_reply(claim, state.scheduling, turn), claim  # raw text
        assert check_reply(normalize_for_speech(claim), state.scheduling, turn), claim  # as sent


def test_restating_an_earlier_booking_is_not_a_false_claim(db):
    """Eval issue 1 (i05): a correct restatement on a later turn was rejected."""
    _, state, done = booked_session(db)
    verify_ledger(state.scheduling, db)
    exact = normalize_for_speech(done["confirmation"])
    caller_says(state, "Yes, book it.")  # a later turn, nothing new happens
    turn = state.conversation.caller_turn
    assert check_reply(exact, state.scheduling, turn) == []  # restates by ID and date/time
    assert check_reply(f"You're already booked, appointment {done['app_id']}.", state.scheduling, turn) == []
    assert check_reply("You're all set!", state.scheduling, turn)  # vague: can't tell what it claims
    assert check_reply(f"Appointment {done['app_id']} has been cancelled.", state.scheduling, turn)  # wrong kind
