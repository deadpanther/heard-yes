"""Demo mode (AGENT_MODEL=demo): a newcomer can try booking, cancelling, lookups and escalation with
no provider key. The rule-based model drives the real tools, so the read-back, the later yes, identity
checks and the reply verifier still decide what happens; it is labelled and refused in production."""

import re
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from app.agent.agents import ERROR_REPLY
from app.agent.escalation import HumanEscalationQueue
from app.agent.llm.demo_model import NOTICE, DemoChatModel, identity_in
from app.agent.llm.factory import create_chat_model, parse_spec
from app.agent.runtime import ChatSession
from app.core.checks import config_errors, demo_mode, missing_llm_keys
from app.core.config import Settings, settings
from app.db.database import connect, init_db
from app.main import app


def demo_session(db):
    return ChatSession(lambda role: DemoChatModel("demo"), db_path=db, escalation_queue=HumanEscalationQueue())


def free_patient(db, patient_id="PAT-1001"):
    """The seed books random visits; a clash with one would refuse the slot the test picks."""
    with closing(connect(db)) as conn:
        conn.execute("UPDATE appointments SET status='cancelled' WHERE patient_id=?", (patient_id,))
        conn.commit()


def test_a_newcomer_books_and_cancels_with_no_provider_key(db):
    free_patient(db)
    chat = demo_session(db)
    assert chat.greet().endswith(NOTICE)
    offer = chat.send("Do you have anything with Doctor Okafor?")
    assert "Doctor James Okafor on" in offer and "Which would you like?" in offer
    read_back = chat.send("The first one please.")
    assert read_back.startswith("To confirm, that's Doctor James Okafor on") and chat.session.scheduling.ledger == []
    assert "full name and date of birth" in chat.send("Yes.")  # a yes alone never books for an unknown caller
    assert chat.session.scheduling.ledger == []
    named = chat.send("I'm Maria Gonzalez, born March 14, 1978.")
    assert "for Maria Gonzalez. Shall I book it?" in named  # re-read by code, now naming the patient
    booked = chat.send("Yes.")
    (booking,) = chat.session.scheduling.ledger
    assert booking.verified and booking.app_id in booked and booked.startswith("You're booked with Doctor James Okafor")
    assert booking.app_id in chat.send("What appointments do I have?")
    assert "cancel your appointment with Doctor James Okafor" in chat.send(f"Please cancel {booking.app_id}.")
    assert chat.send("Yes, cancel it.").endswith("is cancelled.")
    assert [(t.kind, t.verified) for t in chat.session.scheduling.ledger] == [("book", True), ("cancel", True)]


def test_a_no_drops_the_prepared_booking(db):
    chat = demo_session(db)
    chat.greet()
    chat.send("Is there a dermatologist?")
    chat.send("The earliest one.")
    assert chat.session.scheduling.pending is not None
    assert "won't go ahead" in chat.send("No, never mind.")
    assert chat.session.scheduling.pending is None and chat.session.scheduling.ledger == []


def test_specialties_locations_and_staff_requests(db):
    chat = demo_session(db)
    chat.greet()
    assert NOTICE in chat.send("Hello, what can you do?")
    assert "For Dermatology we have Doctor Emily Novak and Doctor Laura Mendez." in chat.send("Which dermatologists do you have?")
    where = chat.send("Where are you located, and is there parking?")
    assert "1200 Market Street" in where and "8 AM to 6 PM" in where and "Garage on 12th Street" in where
    ticket = chat.send("I have a question about my bill.")
    assert re.search(r"ESC-\d+", ticket) and len(chat.escalation_queue.tickets) == 1


def test_a_wrong_date_of_birth_is_not_verified(db):
    chat = demo_session(db)
    chat.greet()
    chat.send("What appointments do I have?")
    reply = chat.send("I'm Maria Gonzalez, born March 14, 1980.")
    assert "couldn't find a record" in reply and chat.session.identity.verified_patient_id is None


def test_the_salon_demo_uses_its_own_words_and_phone_check(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "business_profile", "salon")
    db = tmp_path / "salon.db"
    init_db(db)
    free_patient(db, "CUS-1001")
    chat = demo_session(db)
    said = [chat.greet(), chat.send("Does Ana have any openings?"), chat.send("The first one."),
            chat.send("I'm Emma Wilson, 415 555 0142."), chat.send("Yes.")]
    (booking,) = chat.session.scheduling.ledger
    assert booking.verified and said[-1].startswith("You're booked with Ana Ruiz")
    assert not re.search(r"\b(doctor|patient|clinic|date of birth)\b", " ".join(said), re.I)


@pytest.mark.parametrize("profile", ["restaurant", "bar", "school", "university"])
def test_every_starter_profile_answers_in_demo_mode(tmp_path, monkeypatch, profile):
    monkeypatch.setattr(settings, "business_profile", profile)
    db = tmp_path / f"{profile}.db"
    init_db(db)
    chat = demo_session(db)
    replies = [chat.greet(), chat.send("Hello, what can you do?"), chat.send("I'd like to book something."),
               chat.send("Where are you located?")]
    assert all(reply and reply != ERROR_REPLY for reply in replies)


def test_identity_parsing():
    assert identity_in("I'm Maria Gonzalez, born March 14, 1978") == {
        "first_name": "Maria", "last_name": "Gonzalez", "dob": "1978-03-14", "phone": None}
    assert identity_in("Emma Wilson, (415) 555-0142")["phone"] == "(415) 555-0142"
    assert identity_in("Book me with Doctor Okafor for Friday")["first_name"] is None


def test_demo_is_explicit_keyless_and_refused_in_production(db, monkeypatch):
    assert parse_spec("demo") == ("demo", "demo") and isinstance(create_chat_model("demo"), DemoChatModel)
    demo = Settings(agent_model="demo", anthropic_api_key=None, openai_api_key=None, triage_model=None,
                    supervisor_model=None, scheduling_model=None)
    assert demo_mode(demo) and missing_llm_keys(demo) == []
    assert not demo_mode(Settings(agent_model="anthropic:claude-opus-5-5"))
    production = demo.model_copy(update={"deployment_mode": "production"})
    assert any("AGENT_MODEL=demo" in error for error in config_errors(production))
    monkeypatch.setattr(settings, "agent_model", "demo")
    monkeypatch.setattr(settings, "database_path", str(db))
    for name in ("triage_model", "supervisor_model", "scheduling_model"):
        monkeypatch.setattr(settings, name, None)
    assert TestClient(app).get("/ready").json()["demo_mode"] is True


def test_lost_booking_reply_is_recovered_after_session_restore(db, monkeypatch):
    from app.agent.persistence import load_session
    from app.api.routes import chat as chat_routes

    free_patient(db)
    model = lambda role: DemoChatModel("demo")
    chat = ChatSession(model, db_path=db, persist=True, escalation_queue=HumanEscalationQueue())
    chat.greet()
    chat.send("Do you have anything with Doctor Okafor?")
    chat.send("The first one please.")
    chat.send("I'm Maria Gonzalez, born March 14, 1978.")

    client = TestClient(app)
    path = f"/chat/sessions/{chat.session_id}/messages"
    body = {"message": "Yes.", "turn_id": "12345678123456781234567812345678"}
    monkeypatch.setitem(chat_routes._sessions, chat.session_id, chat)
    first_response = client.post(path, json=body)
    assert first_response.status_code == 200
    (booking,) = chat.session.scheduling.ledger
    assert booking.verified and booking.app_id in first_response.json()["reply"]
    restored = ChatSession(model, db_path=db, persist=True, state=load_session(db, chat.session_id),
                           escalation_queue=HumanEscalationQueue())
    caller_turn = restored.session.conversation.caller_turn
    monkeypatch.setitem(chat_routes._sessions, chat.session_id, restored)
    recovered = client.post(path, json=body)
    assert recovered.status_code == 200
    assert recovered.json()["reply"] == first_response.json()["reply"]
    assert restored.session.conversation.caller_turn == caller_turn
    assert client.post(path, json={**body, "message": "No."}).status_code == 409
    assert [entry.app_id for entry in restored.session.scheduling.ledger] == [booking.app_id]

    from datetime import timedelta
    expired = load_session(db, chat.session_id, verified_for=timedelta(0),
                           now=chat.clock() + timedelta(minutes=1))
    assert expired.identity.verified_patient_id is None
    unverified = ChatSession(model, db_path=db, persist=True, state=expired)
    monkeypatch.setitem(chat_routes._sessions, chat.session_id, unverified)
    denied = client.post(path, json=body)
    assert denied.status_code == 409
    assert booking.app_id not in denied.text
    assert unverified.session.conversation.caller_turn == caller_turn


def test_interrupted_turn_reservation_survives_restart(db, monkeypatch):
    from app.agent.persistence import load_session
    from app.agent.runtime import TurnOutcomeUnknown

    chat = ChatSession(lambda role: DemoChatModel("demo"), db_path=db, persist=True)

    def interrupted(*args, **kwargs):
        raise RuntimeError("simulated interruption")

    monkeypatch.setattr(chat, "send", interrupted)
    with pytest.raises(RuntimeError, match="simulated interruption"):
        chat.send_once("Yes.", "interrupted-confirmation")
    restored = ChatSession(lambda role: DemoChatModel("demo"), db_path=db, persist=True,
                           state=load_session(db, chat.session_id))
    with pytest.raises(TurnOutcomeUnknown):
        restored.send_once("Yes.", "interrupted-confirmation")
    assert restored.session.conversation.caller_turn == 0


def test_failed_reservation_can_retry_before_tools_run(db, monkeypatch):
    from sqlite3 import OperationalError

    chat = ChatSession(lambda role: DemoChatModel("demo"), db_path=db, persist=True)
    save = chat._save

    def unavailable(*args, **kwargs):
        raise OperationalError("temporary write failure")

    with monkeypatch.context() as unavailable_store:
        unavailable_store.setattr(chat, "_save", unavailable)
        with pytest.raises(OperationalError):
            chat.send_once("Hello.", "retry-after-write-failure")
    assert chat.session.conversation.caller_turn == 0
    assert chat._save == save
    reply = chat.send_once("Hello.", "retry-after-write-failure")
    assert chat.send_once("Hello.", "retry-after-write-failure") == reply
    assert chat.session.conversation.caller_turn == 1
