"""Regression tests for the identity review: patient switches, guess limits, the name-on-file
oracle and identifiers or caller text in logs."""

import asyncio
import logging
from contextlib import closing
from types import SimpleNamespace

import pytest

from app.agent.identity import identity_note, verification_exhausted, verify_patient
from app.agent.state import IdentityState
from app.agent.tools.base import ToolError
from app.core.logging_config import JsonFormatter
from app.db.database import connect
from app.schemas.chat import message_response
from tests.helpers import first_free_slot, make_session, response, text, tool_use, triaged

MARIA = dict(first_name="Maria", last_name="Gonzalez")
MARIA_DOB = "1978-03-14"


def verified_maria(db) -> IdentityState:
    identity = IdentityState()
    verify_patient(identity, **MARIA, dob=MARIA_DOB, db_path=db, turn=1)
    return identity


# ---- triage-name-switch-keeps-verification ----------------------------------------------------

def test_new_full_patient_name_drops_verification_so_nothing_books_on_the_old_record(db):
    start = first_free_slot(db, "DOC-002")
    session, _, _ = make_session(db, [
        response(text("Hi Maria.")),
        response(text("SPECULATIVE")),  # turn 2 runs speculatively; discarded once verification drops
        response(tool_use("p", "prepare_booking", doc_id="DOC-002", start_time=start)),
        response(text("Shall I book it?")),
        response(tool_use("c", "confirm_pending_action")),
        response(text("All set.")),  # a false claim (confirm was refused): the verifier asks for a correction
        response(text("I couldn't book that yet.")),
    ], [triaged(intents=["view_appointments"], **MARIA, dob="March 14th, 1978"),
        triaged(intents=["book_appointment"], first_name="Ethan", last_name="Brooks"),
        triaged(intents=["book_appointment"], confirms_pending="yes")])
    session.send("This is Maria Gonzalez, born March 14th, 1978.")
    state = session.session
    assert state.identity.verified_patient_id == "PAT-1001"

    session.send(f"Now book my son Ethan Brooks with Doctor Okafor at {start}.")
    assert state.identity.verified_patient_id is None
    assert (state.identity.claims.first_name, state.identity.claims.last_name) == ("Ethan", "Brooks")
    assert state.scheduling.pending is not None and state.scheduling.pending.patient_id is None

    session.send("Yes, book it.")
    assert state.scheduling.ledger == []
    with closing(connect(db)) as conn:
        booked = conn.execute("SELECT COUNT(*) FROM appointments WHERE patient_id = 'PAT-1001' AND "
                              "doc_id = 'DOC-002' AND start_time = ?", (start,)).fetchone()[0]
    assert booked == 0


def test_name_triage_echoes_from_earlier_turns_never_switches_the_patient(db):
    session, _, _ = make_session(db, [response(text("Hi Maria.")), response(text("Sure."))],
                                 [triaged(intents=["view_appointments"], **MARIA, dob="March 14th, 1978"),
                                  triaged(intents=["view_appointments"], first_name="Ana", last_name="Martinez")])
    session.send("This is Maria Gonzalez, born March 14th, 1978.")
    session.send("Yes, go on.")
    assert session.session.identity.verified_patient_id == "PAT-1001"


def test_doctor_name_from_triage_never_switches_the_patient(db):
    session, _, _ = make_session(db, [response(text("Hi Maria.")), response(text("Doctor Okafor has Monday."))],
                                 [triaged(intents=["view_appointments"], **MARIA, dob="March 14th, 1978"),
                                  triaged(intents=["check_availability"], first_name="James", last_name="Okafor")])
    session.send("This is Maria Gonzalez, born March 14th, 1978.")
    session.send("When is Doctor James Okafor free?")
    identity = session.session.identity
    assert identity.verified_patient_id == "PAT-1001" and identity.claims.first_name == "Maria"


# ---- dob-bruteforce-per-turn -------------------------------------------------------------------

def test_each_distinct_wrong_dob_counts_even_within_one_turn(db):
    identity = IdentityState()
    for dob in ("1978-03-10", "1978-03-11"):
        with pytest.raises(ToolError):
            verify_patient(identity, **MARIA, dob=dob, db_path=db, turn=2)
    assert identity.failed_verifications == 2 and verification_exhausted(identity)
    with pytest.raises(ToolError, match="clinic staff"):  # the right guess is refused, not checked
        verify_patient(identity, **MARIA, dob=MARIA_DOB, db_path=db, turn=2)
    assert identity.verified_patient_id is None


def test_many_guesses_in_one_message_hand_off_to_staff(db):
    wrong = [f"1978-03-{d:02d}" for d in range(1, 9)]
    calls = [tool_use(f"g{i}", "verify_patient", **MARIA, dob=d) for i, d in enumerate(wrong)]
    session, _, _ = make_session(db, [response(*calls, tool_use("r", "verify_patient", **MARIA, dob=MARIA_DOB)),
                                      response(text("Found you."))],
                                 [triaged(intents=["view_appointments"])])
    reply = session.send("Maria Gonzalez. Try every day from March 1 to 8 for my birthday")
    state = session.session
    assert state.identity.verified_patient_id is None and state.conversation.escalation_ticket
    assert "couldn't find a patient record" in reply


def test_no_free_guess_on_the_turn_auto_verify_used_the_last_attempt(db):
    session, _, _ = make_session(db, [
        response(text("I couldn't find a record matching those details.")),
        response(tool_use("w", "verify_patient", **MARIA, dob="1978-03-12"),  # speculative turn-2 call
                 tool_use("r", "verify_patient", **MARIA, dob=MARIA_DOB)),
        response(text("Found you.")),
    ], [triaged(intents=["view_appointments"], **MARIA, dob="March 10th, 1978"),
        triaged(intents=["view_appointments"], **MARIA, dob="March 11th, 1978")])
    session.send("My appointments please. Maria Gonzalez, March 10th, 1978.")
    reply = session.send("Sorry, March 11th, 1978.")
    state = session.session
    assert state.identity.verified_patient_id is None and state.conversation.escalation_ticket
    assert "couldn't find a patient record" in reply


# ---- verified-caller-unlimited-guessing ----------------------------------------------------------

def test_failed_check_for_another_patient_drops_verification_and_counts(db):
    identity = verified_maria(db)
    with pytest.raises(ToolError):
        verify_patient(identity, first_name="Ethan", last_name="Brooks", dob="2016-05-01", db_path=db, turn=2)
    assert identity.verified_patient_id is None and identity.claims.first_name == "Ethan"
    assert identity_note(identity).startswith("Patient not verified")
    with pytest.raises(ToolError):
        verify_patient(identity, first_name="Ethan", last_name="Brooks", dob="2016-05-02", db_path=db, turn=3)
    assert verification_exhausted(identity)


def test_reverifying_between_guesses_does_not_reopen_the_limit(db):
    identity = verified_maria(db)
    ethan = dict(first_name="Ethan", last_name="Brooks")
    with pytest.raises(ToolError):
        verify_patient(identity, **ethan, dob="2016-05-01", db_path=db, turn=2)
    verify_patient(identity, **MARIA, dob=MARIA_DOB, db_path=db, turn=3)
    assert identity.verified_patient_id == "PAT-1001"
    with pytest.raises(ToolError):
        verify_patient(identity, **ethan, dob="2016-05-02", db_path=db, turn=4)
    assert verification_exhausted(identity)
    with pytest.raises(ToolError, match="clinic staff"):
        verify_patient(identity, **ethan, dob="2016-05-17", db_path=db, turn=5)  # PAT-1006's real DOB
    assert identity.verified_patient_id is None


# ---- name-on-file-oracle --------------------------------------------------------------------------

def test_unverified_caller_cannot_tell_whether_a_name_is_on_file(db):
    def unverified(first, last):
        s, client, _ = make_session(db, [response(text("Thanks."))], [triaged(first_name=first, last_name=last)])
        body = message_response(s, s.send(f"Hi, this is {first} {last}.")).model_dump()
        note = identity_note(s.session.identity)
        assert body["verified"] is False and "identity" not in body
        system_note = client.calls[0]["messages"][-1]["content"]
        return note, [line for line in system_note.splitlines() if not line.startswith("Current time")]

    on_file, not_on_file = unverified("Maria", "Gonzalez"), unverified("Laura", "Brian")
    assert on_file[0] == not_on_file[0] and on_file[0].startswith("Patient not verified")
    assert on_file[1] == not_on_file[1]  # the system note the model gets


# ---- stale-dob-across-switch ---------------------------------------------------------------------

def test_switching_patient_drops_the_previous_patients_dob(db):
    identity = verified_maria(db)
    identity.claim(phone="555-0101")
    identity.claim(first_name="Ethan", last_name="Brooks")
    assert identity.claims.dob is None and identity.claims.phone == "555-0101"
    assert identity.verified_patient_id is None


def test_filling_a_missing_name_part_keeps_the_dob():
    identity = IdentityState()
    identity.claim(first_name="Maria", dob=MARIA_DOB)
    identity.claim(last_name="Gonzalez")
    assert identity.claims.dob == MARIA_DOB


# ---- session-id-in-voice-logs ---------------------------------------------------------------------

def test_voice_logs_and_errors_carry_only_a_session_id_prefix(monkeypatch, caplog):
    from app.voice import receiver, rooms
    from tests.test_voice import configure_voice

    configure_voice(monkeypatch)
    session_id = "0123456789abcdef0123456789abcdef"

    async def delete_room(room):
        pass

    monkeypatch.setattr(rooms, "delete_room", delete_room)
    monkeypatch.setattr(receiver, "CONNECT_TIMEOUT_SECONDS", 0.05)

    async def main():
        release = asyncio.Event()

        class FakeRoom:
            remote_participants = {}

            def on(self, *_):
                pass

            async def connect(self, *_):
                await release.wait()

            async def disconnect(self):
                raise ConnectionError("gone")  # a warning naming the room

        monkeypatch.setattr(receiver.rtc, "Room", FakeRoom)
        with pytest.raises(TimeoutError) as timed_out:
            await receiver.start(session_id, lambda: None)
        task = receiver._receivers[session_id].task
        await receiver.stop(session_id)
        release.set()
        await asyncio.wait_for(task, 1)
        return str(timed_out.value), task.get_name()

    with caplog.at_level(logging.INFO, logger="app.voice"):
        error, task_name = asyncio.run(main())
    logged = [JsonFormatter().format(r) for r in caplog.records]
    assert any("voice-01234567" in line for line in logged) and "voice-01234567" in error
    assert all(session_id not in s for s in [*logged, error, task_name])


# ---- triage-error-log-phi --------------------------------------------------------------------------

TRUNCATED = ('{"intents":["book_appointment"],"urgency":"routine","crisis_type":null,"needs_human":false,'
             '"topic_change":false,"confirms_pending":"not_applicable","first_name":"Maria",'
             '"last_name":"Gonzalez","summary":"Wants a dermatology visit.","dob":"March 14th, 1978",'
             '"reason":"eczema flare"')


def _bad_parse(**_):
    from app.agent.triage import TriageResult

    TriageResult.model_validate_json(TRUNCATED)


class _RefusingModel:
    def structured(self, *_):
        from app.agent.llm.base import LLMError

        raise LLMError("No structured output (refusal='Maria Gonzalez, eczema flare')")


@pytest.mark.parametrize("model", [
    pytest.param("anthropic", id="truncated-output"),
    pytest.param("refusal", id="refusal-text"),
])
def test_failed_triage_logs_no_model_output_or_caller_text(model, caplog):
    from app.agent.llm.anthropic_model import AnthropicChatModel
    from app.agent.triage import llm_triage

    if model == "anthropic":
        model = AnthropicChatModel("claude-opus-5-5", client=SimpleNamespace(messages=SimpleNamespace(parse=_bad_parse)))
    else:
        model = _RefusingModel()
    with caplog.at_level(logging.ERROR, logger="app.agent.triage"):
        assert llm_triage(model, "caller text") is None
    assert caplog.records and caplog.records[-1].levelno == logging.ERROR
    line = JsonFormatter().format(caplog.records[-1])
    assert all(s not in line for s in ("eczema", "Gonzalez", "1978", "dermatology"))
