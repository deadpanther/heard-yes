"""Round-2 regressions in the runtime, identity gate and crisis rules: safety advice on every turn of
an emergency call, the verification handoff, per-person check limits, keyword "no" and crisis
keyword false positives."""

import json

import pytest

from app.agent.identity import identity_note, verification_exhausted, verify_patient
from app.agent.persistence import dump_state, load_state
from app.agent.state import IdentityState, SessionState
from app.agent.tools.base import ToolError
from app.agent.triage import rule_triage
from tests.helpers import first_free_slot, make_session, response, text, tool_use, triaged

OTHER = dict(intents=["other"], summary="Caller question.")
MARIA = dict(first_name="Maria", last_name="Gonzalez")


def system_note(call: dict) -> str:
    return json.dumps([m["content"] for m in call["messages"] if m["role"] == "system"][-1])


# ---- emergency follow-up turns keep the 911 / 988 advice ------------------------------------------

def test_turn_after_medical_emergency_still_says_911(db):
    session, client, stub = make_session(db)
    assert "911" in session.send("My dad has crushing chest pain right now")
    stub.results = [triaged(intents=["book_appointment"], summary="Wants a cardiology visit for dad.")]
    client.script = [response(text("Sure, which day works best for the cardiology visit?")) for _ in range(3)]
    reply = session.send("Okay. Can you also book him with a cardiologist next week?")
    assert reply.startswith("Sure, which day works best") and "911" in reply
    assert "safety comes first" in system_note(client.calls[-1]).lower()
    assert "Keep helping with anything else" not in system_note(client.calls[-1])
    assert session.session.conversation.transcript[-1].speaker == "system"  # TTS voices the line too


def test_turn_after_crisis_still_gives_988(db):
    session, client, stub = make_session(db)
    assert "988" in session.send("I want to end my life")
    stub.results = [triaged(**OTHER)]
    client.script = [response(text("I'm here with you. Our staff will call you shortly."))]
    reply = session.send("Okay. What time do you close today?")
    assert "988" in reply and "911" in reply


def test_routine_ticket_adds_no_safety_line(db):
    session, client, stub = make_session(db, [response(text("Sure, which day works?"))],
                                         [triaged(intents=["other"], needs_human=True, summary="Billing."),
                                          triaged(intents=["book_appointment"])])
    session.send("I have a question about a charge on my bill")
    assert session.send("Can I also book a checkup?") == "Sure, which day works?"


# ---- verification handoff: once, also with an earlier ticket; no asking again afterwards ----------

def test_after_handoff_the_agent_is_not_told_to_ask_for_the_dob_again(db):
    session, client, stub = make_session(db)
    laura = dict(**OTHER, first_name="Laura", last_name="Brian", dob="11/19/1998")
    stub.results = [triaged(**laura), triaged(**laura), triaged(**OTHER)]
    client.script = [response(text("Sorry, could you spell your last name?")) for _ in range(4)]
    session.send("I'm Laura Brian, born 11/19/1998.")
    assert "new to our clinic" in session.send("B R I A N, born 11/19/1998.")
    before = len(client.calls)
    reply = session.send("Hello? Are you still there?")
    assert len(client.calls) > before and "new to our clinic" not in reply  # answered, not handed off again
    for call in client.calls[before:]:
        assert "repeat the date of birth" not in system_note(call)
        assert "date of birth again" in system_note(call)


def test_exhaustion_is_handed_off_even_with_an_earlier_ticket(db):
    session, client, stub = make_session(db)
    laura = dict(intents=["book_appointment"], first_name="Laura", last_name="Brian", dob="11/19/1998")
    stub.results = [triaged(**laura), triaged(**laura)]
    client.script = [response(text("Sorry, could you spell your last name?")) for _ in range(3)]
    assert "ESC-0001" in session.send("Can I talk to someone about rescheduling?")
    session.send("I'm Laura Brian, born 11/19/1998. I'd like to book a checkup.")
    reply = session.send("B R I A N, born 11/19/1998.")
    assert "new to our clinic" in reply and "ESC-0001" in reply


def test_exhausted_note_comes_first():
    identity = IdentityState(failed_attempts=("laura|brian|1998-11-19|1", "laura|brian|1998-11-19|2"))
    note = identity_note(identity)
    assert verification_exhausted(identity) and "date of birth again" in note and "repeat" not in note


# ---- per-person check limits ------------------------------------------------------------------------

def test_one_slip_for_parent_and_one_for_child_does_not_exhaust(db):
    identity = IdentityState()
    with pytest.raises(ToolError):
        verify_patient(identity, **MARIA, dob="1978-03-04", db_path=db, turn=1)  # misheard
    verify_patient(identity, **MARIA, dob="1978-03-14", db_path=db, turn=2)
    with pytest.raises(ToolError, match="repeat their date of birth"):
        verify_patient(identity, "Ethan", "Brooks", "2016-05-07", db_path=db, turn=3)  # son's DOB misheard
    assert not verification_exhausted(identity)
    verify_patient(identity, "Ethan", "Brooks", "2016-05-17", db_path=db, turn=4)
    assert identity.verified_patient_id == "PAT-1006"


def test_two_slips_for_one_person_still_exhaust(db):
    identity = IdentityState()
    verify_patient(identity, **MARIA, dob="1978-03-14", db_path=db, turn=1)
    for turn, dob in ((2, "2016-05-01"), (3, "2016-05-02")):
        with pytest.raises(ToolError):
            verify_patient(identity, "ethan ", "BROOKS", dob, db_path=db, turn=turn)  # same person, any case
    assert verification_exhausted(identity)


def test_used_up_checks_survive_a_restart(db):
    state = SessionState.new("s1")
    for turn, dob in ((1, "2016-05-01"), (2, "2016-05-02")):
        with pytest.raises(ToolError):
            verify_patient(state.identity, "Ethan", "Brooks", dob, db_path=db, turn=turn)
    assert verification_exhausted(load_state(dump_state(state), []).identity)


def test_guesses_spread_over_many_names_are_still_capped(db):
    identity = IdentityState()
    for turn, first in enumerate(("Ann", "Bob", "Cy", "Di"), start=1):
        assert not verification_exhausted(identity)
        with pytest.raises(ToolError):
            verify_patient(identity, first, "Brooks", "2016-05-17", db_path=db, turn=turn)
    assert verification_exhausted(identity)
    with pytest.raises(ToolError, match="clinic staff"):
        verify_patient(identity, "Ethan", "Brooks", "2016-05-17", db_path=db, turn=5)


def test_verified_parent_is_not_told_they_may_be_new_after_childs_first_slip(db):
    session, client, stub = make_session(db)
    stub.results = [triaged(**OTHER, **MARIA, dob="March 4th, 1978"),
                    triaged(**OTHER, **MARIA, dob="March 14th, 1978"),
                    triaged(**OTHER, first_name="Ethan", last_name="Brooks", dob="May 7th, 2016")]
    client.script = [response(text("Sorry, could you repeat your date of birth?")) for _ in range(4)]
    session.send("Hi, I'm Maria Gonzalez, born March 4th 1978.")
    session.send("Sorry, March 14th 1978.")
    assert session.session.identity.verified_patient_id == "PAT-1001"
    reply = session.send("My son Ethan Brooks, born May 7th 2016, needs a checkup too.")
    assert "new to our clinic" not in reply and session.session.conversation.escalation_ticket is None


def test_verified_parent_is_handed_off_without_new_patient_wording_after_two_child_slips(db):
    session, client, stub = make_session(db)
    stub.results = [triaged(**OTHER, **MARIA, dob="March 14th, 1978"),
                    triaged(**OTHER, first_name="Ethan", last_name="Brooks", dob="May 7th, 2016"),
                    triaged(**OTHER, first_name="Ethan", last_name="Brooks", dob="May 8th, 2016")]
    client.script = [response(text("Sorry, could you repeat that?")) for _ in range(4)]
    session.send("Hi, I'm Maria Gonzalez, born March 14th 1978.")
    session.send("My son Ethan Brooks, born May 7th 2016, needs a checkup.")
    reply = session.send("Sorry, May 8th 2016.")
    assert "couldn't find a patient record" in reply and "ESC-0001" in reply
    assert "new to our clinic" not in reply and "Ethan" not in reply  # never says whether the name is on file


# ---- a keyword "no" lasts one turn; only the LLM's "no" is remembered -------------------------------

def test_clear_yes_after_a_keyword_no_still_books(db):
    session, client, stub = make_session(db)
    verify_patient(session.session.identity, **MARIA, dob="1978-03-14", db_path=db)
    start = first_free_slot(db)
    client.script = [response(tool_use("p", "prepare_booking", doc_id="DOC-002", start_time=start)),
                     response(text("Shall I book it?")),
                     response(tool_use("c1", "confirm_pending_action")), response(text("Shall I book it, then?")),
                     response(tool_use("c2", "confirm_pending_action")),
                     *[response(text("One moment.")) for _ in range(3)]]
    stub.results = [triaged(intents=["book_appointment"])]  # then triage is down: keyword fallback
    session.send("Book Doctor Okafor's first opening.")
    # The blocked turn's reply restates the read-back, so the next yes answers exactly that.
    client.script[1] = response(text(session.session.scheduling.pending.read_back))
    session.send("No problem, go ahead.")  # keyword fallback reads "no": blocks this turn only
    assert session.session.scheduling.ledger == [] and not session.session.scheduling.pending.declined
    session.send("Yes.")
    assert [t.kind for t in session.session.scheduling.ledger] == ["book"]


# ---- crisis keywords: unambiguous phrases escalate, ambiguous ones add the 988 line ----------------

@pytest.mark.parametrize("phrase", [
    "I want to hurt myself on purpose", "I'm going to hurt myself", "I might hurt myself tonight",
    "I keep harming myself", "I'm thinking about ending my life", "I've been feeling suicidal",
    "I don't want to be alive", "I want to kill myself", "Please just kill me",
])
def test_unambiguous_crisis_phrases_take_the_crisis_path(phrase):
    r = rule_triage(phrase)
    assert r is not None and (r.urgency, r.crisis_type) == ("emergency", "mental_health")


@pytest.mark.parametrize("phrase", ["I hurt myself skiing, can I book an orthopedist?",
                                    "Can we end my appointment a bit early?"])
def test_ambiguous_or_unrelated_phrases_skip_the_crisis_path(phrase):
    assert rule_triage(phrase) is None


def test_hurt_myself_skiing_books_and_adds_the_988_line(db):
    session, client, stub = make_session(db, [response(text("Sure, which day works for you?"))],
                                         [triaged(intents=["book_appointment"], specialty="Orthopedics")])
    reply = session.send("I hurt myself skiing, can I book an orthopedist?")
    assert reply.startswith("Sure, which day works for you?") and "988" in reply
    assert session.session.conversation.escalation_ticket is None and stub.calls == 1


def test_end_my_appointment_gets_no_crisis_line(db):
    session, _, _ = make_session(db, [response(text("Sure, let me look at your appointment."))],
                                 [triaged(intents=["modify_appointment"])])
    assert session.send("Can we end my appointment a bit early?") == "Sure, let me look at your appointment."
