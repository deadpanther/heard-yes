"""Front-desk facts: the clinic-info tool and the patient's insurance on file."""

import json
from datetime import datetime, timedelta

import pytest

from app.agent.clinic import LOCATIONS, clinic_info
from app.agent.identity import verify_patient
from app.agent.normalize import normalize_for_speech
from app.agent.state import SchedulingState
from app.agent.tools.base import ToolError
from app.agent.tools.scheduling import SchedulingTools
from app.agent.verifier import check_reply, verify_ledger
from app.db.seed import DOCTORS
from tests.helpers import caller_says, first_free_slot, make_orchestrator, make_session, response, text, tool_use, triaged

MARIA = ("Maria", "Gonzalez", "1978-03-14")  # Aetna
CARLOS = ("Carlos", "Rivera", "1983-06-06")  # no insurance on file
DAYS = {"Monday to Friday": {"mon", "tue", "wed", "thu", "fri"}, "Saturday": {"sat"}}


# ---- clinic info --------------------------------------------------------------------

def test_clinic_info_filters_by_location_and_rejects_unknown():
    assert len(clinic_info()["locations"]) == len(LOCATIONS)
    (westlake,) = clinic_info("westlake")["locations"]
    assert westlake["name"] == "Westlake Health Pavilion" and "parking" in westlake
    assert "cancellation" in clinic_info("Westlake")["policies"]
    with pytest.raises(ToolError, match="No location matching 'Mars'"):
        clinic_info("Mars")


def test_opening_hours_cover_every_doctor_block():
    """Never tell a caller a clinic is closed while a doctor sees patients there."""
    for doctor in DOCTORS:
        for block in doctor["doctor_time"]:
            hours = LOCATIONS[block["location"]]["hours"]
            assert any(block["day"] in DAYS[h["days"]] and h["open"] <= block["start"] and block["end"] <= h["close"]
                       for h in hours), (doctor["doc_id"], block)


def test_hours_from_the_tool_pass_the_verifier_only_once_returned(db):
    reply = normalize_for_speech("Northside's doors open at 8 AM on weekdays.")
    assert check_reply(reply, SchedulingState(), turn=1)  # a time no tool returned is an unbacked offer
    session, _, _ = make_session(db)
    session.agents["supervisor"].toolsets[0].execute("get_clinic_info", {"location": "Northside"})
    assert check_reply(reply, session.session.scheduling, turn=1) == []


def test_listing_every_location_hours_is_not_too_many_offers(db):
    session, _, _ = make_session(db)
    session.agents["supervisor"].toolsets[0].execute("get_clinic_info", {})
    reply = normalize_for_speech(
        "Downtown is open Monday to Friday, 8 AM to 6 PM. Northside is open Monday to Friday, 8 AM to 7 PM. "
        "Westlake is open Monday to Friday, 8 AM to 5 PM, and Saturday, 9 AM to 1 PM.")
    assert check_reply(reply, session.session.scheduling, turn=1) == []


def test_both_agents_can_answer_clinic_questions(db):
    session, _, _ = make_session(db)
    for agent in session.agents.values():
        assert "get_clinic_info" in {t["name"] for t in agent.tools}


def test_supervisor_answers_from_clinic_info_without_escalating(db):
    answer = "Northside's doors open at 8 AM on weekdays, and parking out front is free."
    session, client, _ = make_session(
        db, [response(tool_use("t1", "get_clinic_info", location="Northside")), response(text(answer))],
        [triaged(intents=["other"], summary="Asks when Northside opens and about parking.")])
    reply = session.send("When does the Northside clinic open, and where do I park?")
    assert reply == normalize_for_speech(answer)
    assert session.session.conversation.escalation_ticket is None
    tool_result = client.calls[1]["messages"][-1]["content"][0]["content"]
    assert "455 Oak Ridge Road" in tool_result


# ---- insurance on file ------------------------------------------------------------------

def _verified(db, patient):
    orch, state = make_orchestrator(db)
    verify_patient(state.identity, *patient, db_path=db)
    return orch, state


def test_booking_with_a_doctor_who_does_not_take_the_plan_notes_it_without_blocking(db):
    orch, _ = _verified(db, MARIA)
    start = datetime.fromisoformat(first_free_slot(db, "DOC-005"))  # Dr Novak: no Aetna
    prepared = orch.prepare_booking("DOC-005", start)
    assert "Aetna" in prepared["insurance_note"] and prepared["prepared"] == "book"
    assert "Aetna" not in prepared["read_back"]  # the code-written read-back is unchanged


def test_no_insurance_note_when_plan_accepted_unknown_or_unverified(db):
    orch, _ = _verified(db, MARIA)
    assert "insurance_note" not in orch.prepare_booking("DOC-002", datetime.fromisoformat(first_free_slot(db)))
    orch, _ = _verified(db, CARLOS)
    assert orch.patient_plan() is None
    slot = first_free_slot(db, "DOC-005", patient=CARLOS)
    assert "insurance_note" not in orch.prepare_booking("DOC-005", datetime.fromisoformat(slot))
    orch, _ = make_orchestrator(db, session_id="anon")
    assert orch.patient_plan() is None


def test_search_flags_doctors_taking_the_verified_patients_plan(db):
    orch, _ = make_orchestrator(db, session_id="anon")
    assert all("takes_patient_insurance" not in d for d in orch.search_doctors())
    orch, _ = _verified(db, MARIA)
    takes = {d["doc_id"]: d["takes_patient_insurance"] for d in orch.search_doctors()}
    assert takes["DOC-002"] is True and takes["DOC-005"] is False


def test_verify_tool_returns_the_plan_on_file(db):
    orch, state = make_orchestrator(db)
    tools = SchedulingTools(orch, state.identity, db)
    content, is_error = tools.execute("verify_patient", {"first_name": "Maria", "last_name": "Gonzalez",
                                                         "dob": "1978-03-14"})
    assert not is_error and json.loads(content)["insurance_on_file"] == "Aetna"


# ---- visit prep after booking ---------------------------------------------------------------

def _book(db, doc_id):
    orch, state = _verified(db, MARIA)
    orch.prepare_booking(doc_id, datetime.fromisoformat(first_free_slot(db, doc_id)))
    caller_says(state, "yes", confirmation="yes")
    return orch, state, orch.confirm()


def test_in_person_booking_says_where_to_go_and_passes_the_verifier(db):
    _, state, done = _book(db, "DOC-002")  # Northside
    assert done["confirmation"].startswith("You're booked with Doctor James Okafor")  # sentence unchanged
    assert "455 Oak Ridge Road" in done["visit_prep"] and "insurance card" in done["visit_prep"]
    verify_ledger(state.scheduling, db)
    arrive = datetime.fromisoformat(state.scheduling.ledger[-1].start_time) - timedelta(minutes=15)
    reply = normalize_for_speech(f"{done['confirmation']} Northside is at 455 Oak Ridge Road; please arrive at "
                                 f"{arrive:%H:%M} with your photo ID and insurance card.")
    assert check_reply(reply, state.scheduling, state.conversation.caller_turn) == []


def test_telehealth_booking_explains_the_video_link(db):
    _, _, done = _book(db, "DOC-008")  # Dr Kim: telehealth only
    assert "video link" in done["visit_prep"]


def test_no_visit_prep_for_cancellation_or_when_another_read_back_follows(db):
    orch, state, done = _book(db, "DOC-002")
    orch.prepare_cancellation(done["app_id"])
    caller_says(state, "yes", confirmation="yes")
    assert "visit_prep" not in orch.confirm()

    orch, state = _verified(db, MARIA)
    for doc_id in ("DOC-002", "DOC-005"):
        slot = orch.next_available(doc_id=doc_id, limit=1)[0]["start_time"]
        orch.prepare_booking(doc_id, datetime.fromisoformat(slot))
    caller_says(state, "yes", confirmation="yes")
    first = orch.confirm()
    assert "next_read_back" in first and "visit_prep" not in first
