"""A yes counts only on the turn right after the caller heard the exact read-back. After an
intervening exchange it may answer the agent's latest question instead ("Would you like a
Spanish-speaking doctor instead?" -> "Yes"), so nothing is booked or recorded."""

from app.workflows.models import Actor
from app.workflows.service import WorkflowService
from tests.helpers import first_free_slot, make_session, response, text, tool_use, triaged

MARIA = dict(first_name="Maria", last_name="Gonzalez", dob="1978-03-14")


def _tool_error(session, agent: str) -> str:
    results = [m for m in session.agents[agent].history if hasattr(m, "results")]
    return results[-1].results[0].content


def test_booking_yes_after_an_intervening_question_books_nothing(db):
    slot = first_free_slot(db)
    session, _, _ = make_session(db, [
        response(tool_use("v", "verify_patient", first_name="Maria", last_name="Gonzalez", dob="1978-03-14"),
                 tool_use("p", "prepare_booking", doc_id="DOC-002", start_time=slot, reason="checkup")),
        response(text("Shall I book it?")),  # code appends the exact read-back: heard on turn 1
        response(text("Doctor Okafor speaks English and Yoruba. Would you like a Spanish-speaking doctor instead?")),
        response(tool_use("c", "confirm_pending_action")),
        response(text("Before I book anything, let me read it back again.")),
    ], [triaged(**{k: v for k, v in MARIA.items() if k != "dob"}, summary="Book Okafor."),
        triaged(intents=["doctor_info"], confirms_pending="unclear"),
        triaged(intents=["book_appointment"], confirms_pending="yes")])
    session.send("Book Doctor Okafor's first opening for Maria Gonzalez.")
    session.send("Does he speak Spanish?")
    session.send("Yes.")
    assert session.session.scheduling.ledger == []
    assert "moved on" in _tool_error(session, "scheduling")


def test_refill_yes_after_an_intervening_question_records_nothing(db):
    session, _, _ = make_session(db, agent_script=[
        response(tool_use("p", "prepare_workflow_request", kind="refill",
                          payload={"medication": "my existing medicine", "pharmacy": "my pharmacy"})),
        response(text("Please confirm your request.")),  # code appends the read-back: heard on turn 1
        response(text("Most pharmacies are open until 9 PM. Would you like me to also send a reminder?")),
        response(tool_use("c", "confirm_workflow_request")),
        response(text("Let me read your request back first.")),
    ], triage_results=[triaged(intents=["refill_request"], **MARIA),
                       triaged(intents=["refill_request"], confirms_pending="unclear"),
                       triaged(intents=["refill_request"], confirms_pending="yes")])
    session.send("I'm Maria Gonzalez, born March 14, 1978. Please request my existing refill.")
    session.send("How late is the pharmacy open?")
    session.send("Yes.")
    assert WorkflowService(db).list(Actor(id="staff", role="operator")) == []
    assert "moved on" in _tool_error(session, "refills")
