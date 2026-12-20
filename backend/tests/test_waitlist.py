"""The waitlist: joining is a read-back and a later yes with code-built details, and the sweep drafts
offers only for slots the patient can really book, one at a time, never sent without staff."""

from contextlib import closing
from datetime import datetime, timedelta

import pytest

from app.agent.identity import verify_patient
from app.agent.orchestrator import booking_problem
from app.agent.tools.workflows import NoInput, PrepareWorkflowInput
from app.core.config import settings
from app.db.database import connect
from app.ehr import ehr_from_settings
from app.workflows.automation import Automation
from app.workflows.models import Actor
from app.workflows.service import WorkflowService
from app.workflows.waitlist import WaitlistSweep
from tests.helpers import caller_says, make_session, response, text, tool_use, triaged

NOW = datetime.now().replace(second=0, microsecond=0)
STAFF = Actor(id="staff", role="operator")
MARIA = dict(first_name="Maria", last_name="Gonzalez", dob="1978-03-14")


@pytest.fixture(autouse=True)
def maria_has_no_appointments(db):
    """The seed books random visits; each test sets up the appointments it needs."""
    with closing(connect(db)) as conn:
        conn.execute("UPDATE appointments SET status='cancelled' WHERE patient_id='PAT-1001'")
        conn.commit()


def waitlist_tools(session):
    return next(t for t in session._agent("waitlist").toolsets if hasattr(t, "prepare_workflow_request"))


def textable(db, patient_id="PAT-1001", phone="(555) 010-0101"):
    with closing(connect(db)) as conn:
        conn.execute("UPDATE patients SET phone=? WHERE patient_id=?", (phone, patient_id))
        conn.commit()


def join(db, provider="DOC-002", days=14, patient=("Maria", "Gonzalez", "1978-03-14"), **extra):
    session, _, _ = make_session(db)
    verify_patient(session.session.identity, *patient, db_path=db)
    tools = waitlist_tools(session)
    tools.prepare_workflow_request(PrepareWorkflowInput(kind="waitlist", payload={
        "provider_id": provider, "earliest_date": NOW.date().isoformat(),
        "latest_date": (NOW.date() + timedelta(days=days)).isoformat(), **extra}))
    caller_says(session.session, "yes", confirmation="yes")
    return tools.confirm_workflow_request(NoInput())["task_id"]


def sweep(db):
    return WaitlistSweep(WorkflowService(db), ehr_from_settings(db_path=db), clock=lambda: NOW).sweep()


def offers(db):
    return [t for t in WorkflowService(db).list(STAFF, kind="communication") if t.title == "Waitlist opening offer"]


def entry(db, task_id):
    return WorkflowService(db).get(STAFF, task_id)


def test_scheduling_hands_over_and_the_read_back_reuses_what_the_caller_said(db):
    friday = NOW.date() + timedelta(days=(4 - NOW.weekday()) % 7 or 7)
    session, _, _ = make_session(db, [
        response(tool_use("u", "update_caller_details", doc_id="DOC-002")),
        response(tool_use("t", "transfer_to_agent", target="waitlist", reason="Nothing fits.",
                          summary="Wants an earlier Friday morning with Okafor.")),
        response(tool_use("p", "prepare_workflow_request", kind="waitlist", payload={})),
        response(text("I can add you to the waitlist.")),
        response(tool_use("c", "confirm_workflow_request")),
        response(text("Anything else?")),
    ], [triaged(intents=["check_availability"], **MARIA, preferred_days=["fri"], time_of_day="morning",
                earliest_date=friday.isoformat(), latest_date=(friday + timedelta(days=21)).isoformat()),
        triaged(intents=["waitlist_request"], confirms_pending="yes")])
    first = session.send("I'm Maria Gonzalez, born March 14, 1978. Anything with Doctor Okafor on a Friday morning soon?")
    assert session.session.conversation.active_agent == "waitlist"
    assert "waitlist for Doctor James Okafor between" in first and "on Fridays, mornings" in first
    assert "our staff may call you" in first  # 555-0101 can't take a text
    second = session.send("Yes, please.")
    assert "You're on the waitlist, reference TSK-" in second
    (task,) = WorkflowService(db).list(STAFF, kind="waitlist")
    p = task.payload
    assert (p["provider_id"], p["provider_name"], p["preferred_days"], p["time_of_day"]) == (
        "DOC-002", "James Okafor", ["fri"], "morning")
    assert p["earliest_date"] == friday.isoformat() and p["consent"] is False


def test_consent_and_the_provider_name_come_from_code(db):
    textable(db)
    task_id = join(db, provider_name="Doctor Somebody Else", consent=True, provider_id="DOC-002")
    p = entry(db, task_id).payload
    assert p["provider_name"] == "James Okafor" and p["consent"] is True  # the number on file can take texts
    task_id = join(db, patient=("David", "Thompson", "1965-11-02"), consent=True)  # 555-0102: not textable
    assert entry(db, task_id).payload["consent"] is False


def test_bad_providers_and_windows_are_refused(db):
    session, _, _ = make_session(db)
    verify_patient(session.session.identity, "Maria", "Gonzalez", "1978-03-14", db_path=db)
    tools = waitlist_tools(session)
    for payload, error in (({"provider_id": "Doctor Okafor please"}, "provider ID"),
                           ({"provider_id": "DOC-002", "earliest_date": "2020-01-01"}, "today or later"),
                           ({"provider_id": "DOC-002", "earliest_date": NOW.date().isoformat(),
                             "latest_date": (NOW.date() + timedelta(days=90)).isoformat()}, "60 days")):
        content, is_error = tools.execute("prepare_workflow_request", {"kind": "waitlist", "payload": payload})
        assert is_error and error in content, content


def test_the_sweep_drafts_one_bookable_offer_for_staff_and_never_sends(db):
    textable(db)
    task_id = join(db)
    assert sweep(db) == 1
    (offer,) = offers(db)
    assert offer.status == "submitted" and offer.approval is None and offer.receipt is None
    p = offer.payload
    assert p["recipient"] == "+15550100101" and p["consent"] is True and offer.patient_id == "PAT-1001"
    assert "Okafor" not in p["body"] and "isn't held" in p["body"] and "STOP" in p["body"]  # lock screens
    event = next(e for e in entry(db, task_id).events if e.action == "waitlist_opening")
    start = datetime.fromisoformat(event.note.split()[1])
    ehr = ehr_from_settings(db_path=db)
    patient, doctor = ehr.patient("PAT-1001"), ehr.practitioner("DOC-002")
    assert not booking_problem(ehr, patient, doctor, start, start + timedelta(minutes=20), ehr.appointments("PAT-1001", NOW))
    assert sweep(db) == 0 and len(offers(db)) == 1  # one open offer per entry


def test_an_offer_whose_slot_is_gone_is_withdrawn_and_the_next_one_offered(db):
    textable(db)
    task_id = join(db)
    sweep(db)
    first = next(e for e in entry(db, task_id).events if e.action == "waitlist_opening").note.split()[1]
    with closing(connect(db)) as conn:  # another caller holds the offered slot
        conn.execute("INSERT INTO slot_holds VALUES (?,?,?,?,?,?,?)",
                     ("hold-1", "other", "DOC-002", first,
                      (datetime.fromisoformat(first) + timedelta(minutes=20)).isoformat(timespec="minutes"),
                      "Northside Clinic", (NOW + timedelta(hours=1)).isoformat(timespec="seconds")))
        conn.commit()
    assert sweep(db) == 1
    statuses = sorted(o.status for o in offers(db))
    assert statuses == ["cancelled", "submitted"]
    notes = [e.note for e in entry(db, task_id).events if e.action == "waitlist_opening"]
    assert len(notes) == 2 and first not in notes[1]


def test_no_offer_for_a_provider_who_takes_no_new_patients(db):
    ehr = ehr_from_settings(db_path=db)
    with closing(connect(db)) as conn:  # an adult Doctor Torres has never seen
        rows = conn.execute("SELECT patient_id, first_name, last_name, dob FROM patients WHERE dob < '2000-01-01'").fetchall()
    new = next(r for r in rows if not ehr.has_fulfilled_visit(r["patient_id"], "DOC-004"))
    textable(db, new["patient_id"], "(555) 010-0199")
    join(db, provider="DOC-004", patient=(new["first_name"], new["last_name"], new["dob"]))
    assert sweep(db) == 0 and offers(db) == []


def test_without_a_textable_number_staff_are_told_to_phone(db):
    task_id = join(db)  # Maria's mock number has 7 digits
    assert sweep(db) == 1 and offers(db) == []
    event = next(e for e in entry(db, task_id).events if e.action == "waitlist_opening")
    assert "phone the patient (no consent to text)" in event.note


def test_an_opening_noted_for_a_call_is_not_noted_again_each_sweep(db):
    task_id = join(db)
    assert sweep(db) == 1 and sweep(db) == 0
    assert [e.action for e in entry(db, task_id).events].count("waitlist_opening") == 1


def test_booking_with_the_provider_in_the_window_closes_the_entry(db):
    textable(db)
    task_id = join(db)
    sweep(db)
    (offer,) = offers(db)
    ehr = ehr_from_settings(db_path=db)
    slot = next(s for s in ehr.free_slots("DOC-002", NOW + timedelta(days=1), NOW + timedelta(days=10))
                if not booking_problem(ehr, ehr.patient("PAT-1001"), ehr.practitioner("DOC-002"), s.start, s.end,
                                       ehr.appointments("PAT-1001", NOW)))
    ehr.book("PAT-1001", slot, "checkup")
    assert sweep(db) == 0
    assert entry(db, task_id).status == "cancelled" and entry(db, offer.id).status == "cancelled"


def test_a_closed_entry_leaves_no_approvable_offer(db):
    textable(db)
    task_id = join(db, days=7)
    sweep(db)
    (offer,) = offers(db)
    WaitlistSweep(WorkflowService(db), ehr_from_settings(db_path=db), clock=lambda: NOW + timedelta(days=9)).sweep()
    assert entry(db, task_id).status == "cancelled" and entry(db, offer.id).status == "cancelled"


def test_with_an_appointment_already_held_only_earlier_openings_are_offered(db):
    textable(db)
    ehr = ehr_from_settings(db_path=db)
    patient, doctor = ehr.patient("PAT-1001"), ehr.practitioner("DOC-002")
    held = [s for s in ehr.free_slots("DOC-002", NOW + timedelta(days=5), NOW + timedelta(days=12))
            if not booking_problem(ehr, patient, doctor, s.start, s.end, [])][0]
    ehr.book("PAT-1001", held, "checkup")
    task_id = join(db)
    assert entry(db, task_id).payload["current_start"].startswith(held.start.isoformat(timespec="minutes"))
    assert sweep(db) == 1
    offered = next(e for e in entry(db, task_id).events if e.action == "waitlist_opening").note.split()[1]
    assert datetime.fromisoformat(offered) < held.start


def test_opted_out_patients_get_a_call_not_a_text(db):
    textable(db)
    task_id = join(db)
    Automation(WorkflowService(db), ehr_from_settings(db_path=db))  # its tables
    with closing(connect(db)) as conn:
        conn.execute("INSERT INTO communication_preferences VALUES (?,?,?,?,?,?,?)",
                     ("default", "PAT-1001", "sandbox.message", 1, "staff", "asked by phone", NOW.isoformat()))
        conn.commit()
    assert sweep(db) == 1 and offers(db) == []
    assert any("opted out of texts" in e.note for e in entry(db, task_id).events)


def test_an_entry_whose_window_passed_is_closed(db):
    task_id = join(db, days=1)
    later = NOW + timedelta(days=3)
    WaitlistSweep(WorkflowService(db), ehr_from_settings(db_path=db), clock=lambda: later).sweep()
    assert entry(db, task_id).status == "cancelled"


def test_a_salon_offer_names_the_stylist(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "business_profile", "salon")
    from app.db.database import init_db
    db = tmp_path / "salon.db"
    init_db(db)
    session, _, _ = make_session(db)
    verify_patient(session.session.identity, "Emma", "Wilson", None, db_path=db, phone="(415) 555-0142")
    # This test checks offer wording, not random seed conflicts with Emma's existing visits.
    assert session.session.identity.verified_patient_id
    with closing(connect(db)) as conn, conn:
        conn.execute("UPDATE appointments SET status='cancelled' WHERE patient_id=?",
                     (session.session.identity.verified_patient_id,))
    tools = waitlist_tools(session)
    tools.prepare_workflow_request(PrepareWorkflowInput(kind="waitlist", payload={
        "provider_id": "STY-001", "earliest_date": NOW.date().isoformat(),
        "latest_date": (NOW.date() + timedelta(days=14)).isoformat()}))
    caller_says(session.session, "yes", confirmation="yes")
    tools.confirm_workflow_request(NoInput())
    assert sweep(db) == 1
    (offer,) = offers(db)
    assert offer.payload["body"].startswith("Lumen Salon: Ana Ruiz has an opening on ")


def test_automation_sweeps_on_its_own_interval(db, monkeypatch):
    textable(db)
    join(db)
    monkeypatch.setattr(settings, "automation_enabled", True)
    automation = Automation(WorkflowService(db), ehr_from_settings(db_path=db))
    assert automation.sweep_waitlist() == 1 and automation.sweep_waitlist() == 0  # not due again yet
