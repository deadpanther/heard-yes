"""Round-2 verifier regressions: apologetic false booking claims must still be caught, and ordinary
replies (hedged question openers, "what's booked", "we moved") must not be read as claims."""

import json

import pytest

from app.agent.identity import verify_patient
from app.agent.normalize import normalize_for_speech
from app.agent.verifier import check_reply, spoken_when
from tests.helpers import caller_says, first_free_slot, make_orchestrator, make_session, response, text, tool_use, triaged

MARIA = ("Maria", "Gonzalez", "1978-03-14")

CLAIMS = [
    # Apologetic, but still says the caller got the slot.
    "Sorry for the wait, Friday at 3 PM is booked for you.",
    "Unfortunately 2 PM was taken, so 3 PM is booked for you instead.",
    "Sorry about that, the 3 PM slot is booked with Doctor Okafor.",
    "Sorry for the wait, Friday at 3 PM is booked.",
    "Sorry, 3 PM is now booked.",
    # A claim before a question's last clause, next to a hedge in another clause.
    "Great, that's booked for Friday at 3 PM, anything else?",
    "Okay that's booked for Friday at 3 PM, anything else?",
    "I've booked you for 3 PM, not 4 PM, is that right?",
    "You're booked for Friday at 3 PM, don't forget your insurance card, anything else?",
    "We've booked you in, anything else?",
    "Great, your slot is booked so that's sorted, anything else?",
]

NOT_CLAIMS = [
    "Nothing is booked yet, shall I go ahead?",
    "Nothing has been booked yet, would you like me to go ahead?",
    "Do you want to keep the visit that's scheduled with Doctor Chen, or move it?",
    "Sure, do you want to keep the visit that was booked with Doctor Chen, or move it?",
    "Your visit that's scheduled with Doctor Chen, do you want to keep it?",
    "The appointment that was booked with Doctor Chen, do you want to keep it?",
    "Your 3 PM appointment that's booked with Doctor Okafor, would you like to keep it?",
    "Once that's confirmed, would you like a reminder text?",
    "Here's what's scheduled for you.",
    "Let me check what's booked for you.",
    "We moved to a new building last year.",
]


@pytest.mark.parametrize("reply,is_claim", [*((r, True) for r in CLAIMS), *((r, False) for r in NOT_CLAIMS)])
def test_completion_claims_table_round2(db, reply, is_claim):
    _, state = make_orchestrator(db)
    state.scheduling.known_times = {"09:00", "14:00", "15:00", "16:00"}  # as if a tool had offered them
    caller_says(state, "Yes, book it.", confirmation="yes")  # nothing was confirmed this turn
    problems = check_reply(normalize_for_speech(reply), state.scheduling, state.conversation.caller_turn)
    if is_claim:
        assert any(p.startswith("Says a booking") for p in problems)
    else:
        assert problems == []


def test_listing_turn_question_needs_no_correction_round(db):
    session, client, stub = make_session(db)
    verify_patient(session.session.identity, *MARIA, db_path=db)
    stub.results = [triaged(intents=["view_appointments"])]
    client.script = [response(tool_use("l", "list_appointments")),
                     response(text("Do you want to keep the visit that's scheduled with Doctor Okafor, or move it?")),
                     response(text("Would you like to keep it or move it?"))]  # only used by a correction round
    session.send("What appointments do I have?")
    assert not any("[Verifier]" in json.dumps(c, default=str) for c in client.calls)


def test_false_claim_after_yes_never_reaches_the_caller(db):
    session, client, stub = make_session(db)
    verify_patient(session.session.identity, *MARIA, db_path=db)
    start = first_free_slot(db)
    lie = f"Sorry for the wait, {spoken_when(start)} is booked for you."
    client.script = [response(tool_use("p", "prepare_booking", doc_id="DOC-002", start_time=start)),
                     response(text("Shall I book it?")),
                     response(text(lie)),  # no confirm call: nothing is booked
                     *[response(text("Shall I book it?")) for _ in range(2)]]  # the correction round
    stub.results = [triaged(intents=["book_appointment"]), triaged(confirms_pending="yes")]
    session.send("Book Doctor Okafor's first opening.")
    reply = session.send("Yes please.")
    assert session.session.scheduling.ledger == [] and "is booked for you" not in reply
