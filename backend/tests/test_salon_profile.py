"""The salon profile: same consent, verification and claim checks as the clinic, in a salon's words,
with phone-number verification, no insurance and no clinical roles."""

import json
import re

import pytest

from app.agent.identity import verify_patient
from app.agent.normalize import normalize_for_speech
from app.agent.registry import AGENTS, role_prompt, transfer_targets
from app.agent.tools.base import ToolError
from app.agent.triage import triage_prompt
from app.agent.verifier import check_reply
from app.core.checks import ehr_errors
from app.core.config import Settings, settings
from app.db.database import bind_ehr_source, init_db
from app.profiles import active
from tests.helpers import make_orchestrator, make_session, response, text, tool_use, triaged

# Clinic vocabulary that must never reach a salon caller or the salon's models. Identifiers such as
# search_doctors or verify_patient stay (no word boundary inside them), as do 911/988 safety lines.
CLINIC_WORDS = re.compile(r"\b(doctors?|patients?|clinics?|clinical|clinicians?|insurance|prescri\w*|medications?|telehealth|"
                          r"dates? of birth|birth date|specialt(?:y|ies)|EHR|Meridian|refills?|Aetna)\b", re.I)
EMMA = dict(first_name="Emma", last_name="Wilson", phone="(415) 555-0142")


@pytest.fixture
def salon(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "business_profile", "salon")
    path = tmp_path / "salon.db"
    init_db(path)
    return path


def first_slot(db, doc_id="STY-001") -> str:
    orch, state = make_orchestrator(db, session_id="probe")
    verify_patient(state.identity, "Emma", "Wilson", None, db_path=db, phone=EMMA["phone"])
    return orch.next_available(doc_id=doc_id, limit=1)[0]["start_time"]


def leaks(*texts) -> list[str]:
    """Clinic words in text a caller or model reads. JSON keys are field names (identifiers, like tool
    names), so they are left out."""
    texts = [re.sub(r'\\?"[a-z_]+\\?":', "", t) for t in texts]
    return sorted({m.group(0) for t in texts for m in CLINIC_WORDS.finditer(t)})


def book(db):
    slot = first_slot(db)
    session, client, stub = make_session(db, [
        response(tool_use("v", "verify_patient", **EMMA),
                 tool_use("p", "prepare_booking", doc_id="STY-001", start_time=slot, reason="balayage")),
        response(text("Shall I book it?")),
        response(tool_use("c", "confirm_pending_action")),
        response(text("Done.")), response(text("Great.")),
    ], [triaged(first_name="Emma", last_name="Wilson", summary="Book Ana."), triaged(confirms_pending="yes"),
        triaged(intents=["cancel_appointment"], summary="Cancel it."),
        triaged(intents=["cancel_appointment"], confirms_pending="yes")])
    replies = [session.greet(), session.send("Book Ana's first opening for Emma Wilson, 415 555 0142."),
               session.send("Yes.")]
    return session, client, replies


def book_and_cancel(db):
    session, client, replies = book(db)
    app_id = session.session.scheduling.ledger[-1].app_id
    client.script += [response(tool_use("x", "prepare_cancellation", app_id=app_id)), response(text("Cancel it?")),
                      response(tool_use("y", "confirm_pending_action")), response(text("Done.")), response(text("Great."))]
    replies += [session.send("Actually, please cancel that appointment."), session.send("Yes, cancel it.")]
    return session, client, replies


def test_a_salon_client_books_and_cancels_by_name_and_phone(salon):
    session, _, replies = book_and_cancel(salon)
    assert replies[0].startswith("Thank you for calling Lumen Salon.")
    assert "that's Ana Ruiz on" in replies[1] and "for Emma Wilson. Shall I book it?" in replies[1]
    assert replies[2].startswith("You're booked with Ana Ruiz on") and "Mission Street Studio" in replies[2]
    assert "cancel your appointment with Ana Ruiz" in replies[3] and replies[4].endswith("is cancelled.")
    assert [t.verified for t in session.session.scheduling.ledger] == [True, True]


def test_no_clinic_vocabulary_reaches_salon_callers_or_models(salon):
    session, client, replies = book_and_cancel(salon)
    _, message_client, message_replies = message_request(salon)
    staff, staff_client, _ = make_session(salon, [response(text("Let me get someone."))])
    replies += message_replies + [staff.send("I want to talk to a real person.")]
    sent = [json.dumps({"system": c["system"], "tools": c["tools"], "messages": c["messages"]}, indent=None,
                       default=lambda o: vars(o) if hasattr(o, "__dict__") else str(o))
            for c in client.calls + message_client.calls + staff_client.calls]
    roles = [r for r in active().roles]
    role_text = [role_prompt(a) for a in AGENTS if a.id in roles]
    role_tools = [json.dumps(session._agent(r).tools) for r in roles]
    assert leaks(*replies, *sent, triage_prompt(active()), *role_text, *role_tools) == []


def test_tool_results_and_hints_carry_no_clinic_vocabulary(salon):
    """Search, availability, facts, a prepare before verification, a wrong phone and a list: every
    model call's tool results and code hints are in the salon's words."""
    slot = first_slot(salon)
    session, client, _ = make_session(salon, [
        response(tool_use("s", "search_doctors"), tool_use("i", "get_clinic_info"),
                 tool_use("n", "find_next_available", doc_id="STY-001"),
                 tool_use("a", "get_availability", doc_id="STY-001", date=slot[:10])),
        response(text("Ana has openings this week.")),
        response(tool_use("p", "prepare_booking", doc_id="STY-001", start_time=slot)),
        response(text("Shall I book it?")),
        response(tool_use("v", "verify_patient", first_name="Emma", last_name="Wilson", phone="415 555 0199")),
        response(text("I couldn't find a record matching those details.")),
        response(tool_use("w", "verify_patient", **EMMA), tool_use("l", "list_appointments")),
        response(text("Thanks, you're verified.")),
    ], [triaged(intents=["check_availability"]), triaged(), triaged(first_name="Emma", last_name="Wilson"),
        triaged(confirms_pending="unclear")])
    replies = [session.send("Is Ana free soon, and where are you?"), session.send("Book the first one."),
               session.send("I'm Emma Wilson, 415 555 0199."), session.send("Sorry, it's 415 555 0142.")]
    sent = [json.dumps(c["messages"], default=lambda o: vars(o) if hasattr(o, "__dict__") else str(o))
            for c in client.calls]
    assert any("Marco Bianchi" in m and "820 Mission Street" in m for m in sent)  # search and facts results
    assert any("No record matches that name and phone number" in m for m in sent)
    assert any("verify the client (name and phone number)" in m for m in sent)
    assert leaks(*replies, *sent) == []


def test_the_verifier_catches_a_wrong_stylist_without_a_title(salon):
    session, _, _ = book(salon)
    scheduling = session.session.scheduling
    booking = scheduling.ledger[0]
    names = tuple(p.name for p in session.ehr.practitioners())
    said = normalize_for_speech(booking.confirmation)  # as the caller hears it
    assert check_reply(f"{said} You're all set with Ana!", scheduling, booking.turn, names) == []
    assert check_reply(f"{said} You're all set with Marco!", scheduling, booking.turn, names)
    # Without the directory names a title-less claim about the wrong stylist would pass unnoticed.
    assert check_reply(f"{said} You're all set with Marco!", scheduling, booking.turn) == []


def test_phone_verification(salon):
    orch, state = make_orchestrator(salon, session_id="v")
    with pytest.raises(ToolError, match="phone number"):
        verify_patient(state.identity, "Emma", "Wilson", None, db_path=salon, phone="(415) 555-0199", turn=1)
    with pytest.raises(ToolError, match="Bad phone number"):
        verify_patient(state.identity, "Emma", "Wilson", None, db_path=salon, phone="555-0142", turn=2)
    assert verify_patient(state.identity, "emma", "wilson", None, db_path=salon, phone="+1 415 555 0142", turn=3)["verified"]
    session, _, _ = make_session(salon)
    schema = next(t for t in session.agents["scheduling"].tools if t["name"] == "verify_patient")["input_schema"]
    assert set(schema["properties"]) == {"first_name", "last_name", "phone"}


def test_no_insurance_in_salon_tools_or_results(salon):
    session, _, _ = make_session(salon)
    search = next(t for t in session.agents["scheduling"].tools if t["name"] == "search_doctors")
    assert "insurance" not in search["input_schema"]["properties"]
    content, error = session.agents["scheduling"].toolsets[0].execute("search_doctors", {})
    assert not error and "Ana Ruiz" in content and "insurance" not in content


def test_clinical_requests_never_reach_a_salon_role(salon):
    session, _, _ = make_session(salon, [response(text("I can connect you with our staff for that."))],
                                 [triaged(intents=["refill_request"], summary="Wants a refill.")])
    session.send("Can you refill my prescription?")
    assert session.session.conversation.active_agent == "supervisor"
    assert set(transfer_targets("supervisor")) == {"scheduling", "intake", "communications", "billing", "knowledge", "waitlist"}
    assert session._agent("refills").name == "supervisor"


def message_request(db):
    session, client, _ = make_session(db, agent_script=[
        response(tool_use("v", "verify_patient", **EMMA),
                 tool_use("p", "prepare_workflow_request", kind="communication",
                          payload={"connector_id": "twilio.sms", "recipient": "+14155550142",
                                   "body": "Running ten minutes late"})),
        response(text("Shall I record it?")),
        response(tool_use("c", "confirm_workflow_request")),
        response(text("Anything else?")),
    ], triage_results=[triaged(intents=["communication_request"], first_name="Emma", last_name="Wilson"),
                       triaged(intents=["communication_request"], confirms_pending="yes")])
    replies = [session.send("This is Emma Wilson, 415 555 0142. Please text the salon that I'm running late."),
               session.send("Yes, record it.")]
    return session, client, replies


def test_a_salon_message_request_never_mentions_medicine(salon):
    _, _, (first, reply) = message_request(salon)
    assert "text message" in first and "salon" in first.lower()
    assert "No external message has been sent." in reply and "medicine" not in reply.lower()


def test_a_database_belongs_to_one_business(tmp_path, monkeypatch):
    clinic = tmp_path / "clinic.db"
    init_db(clinic)
    bind_ehr_source("sqlite", clinic)
    with pytest.raises(RuntimeError, match="another EHR source"):
        bind_ehr_source("sqlite|salon", clinic)
    unbound = tmp_path / "unbound.db"
    init_db(unbound)  # the clinic's mock directory, never bound
    with pytest.raises(RuntimeError, match="another business"):
        bind_ehr_source("sqlite|salon", unbound)


def test_profile_settings_are_validated():
    assert any("BUSINESS_PROFILE" in e for e in ehr_errors(Settings(business_profile="bakery")))
    assert any("SQLite" in e for e in ehr_errors(Settings(business_profile="salon", ehr_backend="fhir",
                                                          fhir_base_url="https://ehr.example/fhir")))
    assert ehr_errors(Settings(business_profile="salon")) == []
