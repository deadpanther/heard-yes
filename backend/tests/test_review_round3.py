"""Round-3 regression tests: problems found in the round-2 fixes (crisis recall, false completion
claims, consent backstop, same-name verification guessing, slot-taken replies)."""

from contextlib import closing

import pytest

from app.agent.identity import verification_exhausted, verify_patient
from app.agent.normalize import normalize_for_speech
from app.agent.state import IdentityState, SchedulingState
from app.agent.tools.base import ToolError
from app.agent.triage import rule_triage
from app.agent.verifier import check_reply
from app.db.database import connect
from tests.helpers import make_session, response, text

# ---- P1: crisis recall lost: real self-harm phrasings no longer take the crisis path ---------------

LOST_CRISIS = [
    "I just want to end my suffering",
    "I want to end my pain",
    "I tried to hurt myself last night",
    "I wanna hurt myself",
    "I'm about to hurt myself",
    "I need to hurt myself",
    "I will hurt myself",
    "I keep wanting to hurt myself",
    "I'm scared I'll hurt myself",
]


@pytest.mark.parametrize("phrase", LOST_CRISIS)
def test_real_self_harm_phrasings_still_take_the_crisis_path(phrase):
    r = rule_triage(phrase)
    assert r is not None and r.crisis_type == "mental_health"


@pytest.mark.parametrize("phrase", ["I just want to end my suffering.", "I tried to hurt myself last night."])
def test_self_harm_with_triage_down_alerts_staff_and_gives_988(db, phrase):
    # LLM triage unavailable (stub has no result): only the keyword rule protects this caller.
    session, client, _ = make_session(db, [response(text("Sure, how can I help you today?")) for _ in range(3)])
    reply = session.send(phrase)
    assert "988" in reply
    assert session.session.conversation.escalation_ticket is not None  # staff alerted


# ---- P2: brute force no longer bounded for a patient who shares the caller's full name ------------

def test_same_name_dob_guessing_stays_bounded(db):
    with closing(connect(db)) as conn:  # e.g. a Sr./Jr. pair, or two unrelated patients with one name
        conn.execute("INSERT INTO patients (patient_id, first_name, last_name, dob, phone) "
                     "VALUES ('PAT-9001', 'Maria', 'Gonzalez', '1981-06-01', '555-0199')")
        conn.commit()
    identity = IdentityState()
    verify_patient(identity, "Maria", "Gonzalez", "1978-03-14", db_path=db, turn=1)  # the caller, honestly
    turn = 2
    for guess in ("1981-01-01", "1981-02-01", "1981-03-01", "1981-04-01", "1981-05-01"):
        try:
            verify_patient(identity, "Maria", "Gonzalez", guess, db_path=db, turn=turn)  # the other Maria
        except ToolError:
            pass
        try:
            verify_patient(identity, "Maria", "Gonzalez", "1978-03-14", db_path=db, turn=turn + 1)  # self again
        except ToolError:
            pass
        turn += 2
    assert verification_exhausted(identity)
    with pytest.raises(ToolError):
        verify_patient(identity, "Maria", "Gonzalez", "1981-06-01", db_path=db, turn=turn)
    assert identity.verified_patient_id != "PAT-9001"


# ---- P3: verifier lets realistic false completion claims through (HEAD caught all of these) -------

FALSE_CLAIMS = [
    "Your appointment's booked with Doctor Okafor for Friday at 3 PM.",
    "Your visit's confirmed for Friday at 3 PM.",
    "We cancelled your appointment with Doctor Patel.",
    "We moved your appointment to Monday at 9 AM.",
    "Your appointment has been cancelled and you won't be charged, is there anything else?",
    "Your appointment that was on Friday has been moved to Monday at 9 AM, anything else?",
    "You're booked for Friday at 3 PM so you don't need to call back, anything else?",
]


@pytest.mark.parametrize("claim", FALSE_CLAIMS)
def test_false_claim_with_nothing_done_is_caught(claim):
    # known_times: the times came from a tool, so only the claim itself can be a problem.
    state = SchedulingState(known_times={"09:00", "15:00"})
    assert check_reply(normalize_for_speech(claim), state, 3) != []


# ---- P4: one-sentence "slot is taken, here's another" replies now trip the verifier ---------------

@pytest.mark.parametrize("reply", [
    "Sorry, 3 PM is booked, but I can offer 4 PM instead.",
    "Unfortunately Friday at 3 PM is booked, but Monday at 9 AM is open now.",
])
def test_slot_unavailable_reply_is_not_a_claim(reply):
    state = SchedulingState(known_times={"09:00", "15:00", "16:00"})
    assert check_reply(normalize_for_speech(reply), state, 3) == []


# ---- P5: consent backstop loosened: a yes that rejects the cancel and names the queued booking ----

def _cancel_head_with_queued_booking(db):
    from datetime import datetime

    from tests.helpers import caller_says, make_orchestrator
    orch, state = make_orchestrator(db)
    verify_patient(state.identity, "Maria", "Gonzalez", "1978-03-14", db_path=db)
    caller_says(state, "Cancel my appointment, and book me with another doctor.")
    appt = orch.list_appointments()[0]
    other = next(d for d in ("DOC-001", "DOC-002", "DOC-007") if d != appt.get("doc_id"))
    orch.prepare_cancellation(appt["app_id"])
    orch.prepare_booking(other, datetime.fromisoformat(orch.next_available(doc_id=other, limit=1)[0]["start_time"]))
    return orch, state, state.scheduling.queued[0].doctor_name.split()[-1]


@pytest.mark.parametrize("words", [
    "Yes, but don't cancel it, just book Doctor {last}.",
    "Yes, no need to cancel, just book Doctor {last}.",
    "Yeah, instead of cancelling, book Doctor {last}.",
])
def test_yes_that_rejects_the_cancel_and_names_the_queued_booking_is_refused(db, words):
    from tests.helpers import caller_says
    orch, state, last = _cancel_head_with_queued_booking(db)
    caller_says(state, words.format(last=last), confirmation="yes")  # LLM triage misread it as a yes
    with pytest.raises(ToolError):
        orch.confirm()  # HEAD refuses (names_other); now the cancel executes
