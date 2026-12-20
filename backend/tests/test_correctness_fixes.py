"""Golden-eval regressions (2026-11-05 run): caller preferences as search defaults, one-at-a-time
pending actions with per-action consent, spoken date-of-birth capture and auto-verification,
booking for someone else, escalation false positives, offered-times checks."""

from contextlib import closing
from datetime import date, datetime, time, timedelta

import pytest

from app.agent.identity import parse_dob, verify_patient
from app.agent.normalize import normalize_for_speech
from app.agent.orchestrator import consent_covers
from app.agent.tools.base import ToolError
from app.agent.triage import rule_triage
from app.agent.verifier import check_reply, offered_times
from app.db.database import connect
from tests.helpers import caller_says, make_orchestrator, make_session, response, text, tool_use, triaged

MARIA = ("Maria", "Gonzalez", "1978-03-14")


def verified(db):
    orch, state = make_orchestrator(db)
    verify_patient(state.identity, *MARIA, db_path=db)
    caller_says(state, "hi")
    return orch, state


def start(slot: dict) -> datetime:
    return datetime.fromisoformat(slot["start_time"])


def holds(db) -> int:
    with closing(connect(db)) as conn:
        return conn.execute("SELECT COUNT(*) FROM slot_holds").fetchone()[0]


# ---- caller preferences are search defaults (a04, a05, t06) ------------------------------

def test_stated_days_and_times_apply_and_carry_to_another_doctor(db):
    orch, state = verified(db)
    orch.merge_request(preferred_days="fri", earliest_time="15:00")
    for doc in ("DOC-009", "DOC-005"):  # switching doctors keeps the constraint
        result = orch.find_slots(doc_id=doc)
        assert result["caller_preferences_applied"] == "only fri; starting at or after 15:00"
        assert all(start(s).weekday() == 4 and start(s).time() >= time(15) for s in result["slots"])
    assert not orch.find_slots(doc_id="DOC-005")["slots"]  # Novak's Friday ends at 3 PM
    result = orch.find_slots(doc_id="DOC-005")
    assert result["no_slot_fits_caller_preferences"] and result["nearest_other_times"]
    explicit = orch.find_slots(doc_id="DOC-009", weekdays=["tue"], earliest=time(9), latest=time(11))
    assert all(start(s).weekday() == 1 for s in explicit["slots"])  # the model's explicit filters win


def test_next_week_window_bounds_a_search_started_today(db):
    orch, state = verified(db)
    today = date.today()
    monday = today + timedelta(days=7 - today.weekday())
    orch.merge_request(earliest_date=monday.isoformat(), latest_date=(monday + timedelta(days=6)).isoformat(),
                       time_of_day="afternoon")
    slots = orch.find_slots(specialty="Dermatology", from_date=today)["slots"]
    assert slots and all(monday <= start(s).date() <= monday + timedelta(days=6) for s in slots)
    assert all(start(s).time() >= time(12) for s in slots)
    novak = orch.search_doctors(name="Novak", include_next_available=True)[0]
    assert monday <= start(novak["next_available"]).date() and "from" in novak["caller_preferences_applied"]


def test_exact_time_is_a_pick_not_a_filter_and_preferences_reset_after_booking(db):
    orch, state = verified(db)
    orch.merge_request(earliest_time="10:00", latest_time="10:00", time_of_day="morning", reason="checkup")
    assert orch.caller_window() == {"earliest": time(0), "latest": time(11, 59)}
    day = date.today() + timedelta(days=(1 - date.today().weekday()) % 7 or 7)  # a Tuesday
    avail = orch.availability("DOC-002", day)
    assert avail["bookable_slots"] and all(s["start_time"][11:16] <= "11:59" for s in avail["bookable_slots"])
    orch.prepare_booking("DOC-002", start(avail["bookable_slots"][0]))
    caller_says(state, "yes", confirmation="yes")
    orch.confirm()
    assert orch.caller_window() == {} and state.scheduling.request.reason is None


# ---- several pending actions: one read-back, one yes, one action (m05, m07) ------------------

def test_second_booking_waits_and_each_needs_its_own_yes(db):
    orch, state = verified(db)
    novak = orch.next_available(doc_id="DOC-005", limit=1)[0]
    first = orch.prepare_booking("DOC-005", start(novak), "skin check")
    assert first["next_step"].startswith("Say the read_back")
    patel = orch.next_available(doc_id="DOC-007", limit=1)[0]
    second = orch.prepare_booking("DOC-007", start(patel), "checkup")
    assert second["next_step"].startswith("Queued") and holds(db) == 2
    assert state.scheduling.pending.doc_id == "DOC-005" and [q.doc_id for q in state.scheduling.queued] == ["DOC-007"]

    caller_says(state, "Yes, the soonest one for each is fine.", confirmation="yes")
    done = orch.confirm()
    assert done["done"] == "book" and "Patel" in done["next_read_back"] and len(state.scheduling.ledger) == 1
    assert state.scheduling.pending.doc_id == "DOC-007" and holds(db) == 1  # only Novak's hold released
    with pytest.raises(ToolError, match="hasn't heard the read-back"):
        orch.confirm()  # the same yes never covers the next action

    caller_says(state, "Yes, go ahead.", confirmation="yes")
    orch.confirm()
    assert [t.doc_id for t in state.scheduling.ledger] == ["DOC-005", "DOC-007"] and holds(db) == 0


def test_yes_naming_another_action_does_not_execute_the_pending_one(db):
    orch, state = verified(db)
    app_id = orch.list_appointments()[0]["app_id"]
    orch.prepare_cancellation(app_id)
    caller_says(state, "Yes, book that neurology appointment.", confirmation="yes")
    with pytest.raises(ToolError, match="named a different change"):
        orch.confirm()
    assert state.scheduling.ledger == [] and state.scheduling.pending.kind == "cancel"
    assert consent_covers("Yes, cancel the dermatology one. And for neurology, next week is fine.", "cancel")
    assert consent_covers("Yes, please go ahead with whatever is still pending.", "cancel")
    assert consent_covers("Yes, book it.", "reschedule") and not consent_covers("Yes, book it.", "cancel")


def test_overlap_with_own_pending_hold_is_refused(db):
    orch, state = verified(db)
    slot = orch.next_available(doc_id="DOC-005", limit=1)[0]
    orch.prepare_booking("DOC-005", start(slot), "skin check")
    with pytest.raises(ToolError, match="caller is busy"):
        orch.prepare_booking("DOC-001", start(slot), "x")  # another doctor, same time, same patient
    later = orch.next_available(specialty="Family", limit=10)
    assert all(not (start(s) < start(slot) + timedelta(minutes=15) and start(slot) < start(s) + timedelta(minutes=20))
               for s in later)  # never offered over the held slot


def test_new_choice_replaces_the_declined_or_same_doctor_one(db):
    orch, state = verified(db)
    a, b, c = orch.next_available(doc_id="DOC-002", limit=3)
    orch.prepare_booking("DOC-002", start(a), "x")
    caller_says(state, "No, sorry, the later one.", confirmation="no")
    orch.prepare_booking("DOC-002", start(b), "x")
    assert state.scheduling.pending.start_time == b["start_time"] and not state.scheduling.queued and holds(db) == 1
    caller_says(state, "hmm, the third one", confirmation="unclear")
    orch.prepare_booking("DOC-002", start(c), "x")  # same doctor: a new pick, not a second booking
    assert state.scheduling.pending.start_time == c["start_time"] and not state.scheduling.queued


def test_discard_head_promotes_next_and_discard_all_releases_everything(db):
    orch, state = verified(db)
    orch.prepare_booking("DOC-005", start(orch.next_available(doc_id="DOC-005", limit=1)[0]), "x")
    orch.prepare_booking("DOC-007", start(orch.next_available(doc_id="DOC-007", limit=1)[0]), "x")
    caller_says(state, "no, not Novak", confirmation="no")
    result = orch.discard_pending(head_only=True)
    assert "Patel" in result["next_read_back"] and state.scheduling.pending.doc_id == "DOC-007"
    assert state.scheduling.pending.created_turn == state.conversation.caller_turn  # read back now
    orch.discard_pending()
    assert state.scheduling.pending is None and holds(db) == 0


def test_confirm_refuses_an_action_prepared_for_another_patient(db):
    orch, state = verified(db)
    orch.prepare_booking("DOC-002", start(orch.next_available(doc_id="DOC-002", limit=1)[0]), "x")
    state.identity.claim(first_name="Olivia", last_name="Martinez")  # rename drops verification
    verify_patient(state.identity, "Olivia", "Martinez", "2019-12-03", db_path=db)
    caller_says(state, "yes", confirmation="yes")
    with pytest.raises(ToolError, match="different patient"):
        orch.confirm()


# ---- date of birth, auto-verification, booking for a child (b07, b08, i02) ------------------

@pytest.mark.parametrize("said,iso", [
    ("March 14th, 1978", "1978-03-14"), ("3/14/1978", "1978-03-14"), ("February 28th, 1960", "1960-02-28"),
    ("the 3rd of December 2019", "2019-12-03"), ("3/14/78", "1978-03-14"), ("Friday the 6th", None),
    ("February 30th, 1990", None), (f"January 1st, {date.today().year + 1}", None),
])
def test_parse_dob(said, iso):
    assert parse_dob(said) == iso


def test_dob_in_first_message_verifies_before_the_agent_runs(db):
    session, client, _ = make_session(db, [response(text("Thanks, Maria."))], [triaged(
        intents=["modify_appointment"], first_name="Maria", last_name="Gonzalez", dob="March 14th, 1978")])
    session.send("Hi, this is Maria Gonzalez, born March 14th, 1978. I need to move my appointment.")
    assert session.session.identity.verified_patient_id == "PAT-1001"
    assert "Patient verified: Maria Gonzalez" in client.calls[0]["messages"][-1]["content"]


def test_parent_books_for_child_by_the_childs_name_and_dob(db):
    session, _, _ = make_session(db, [response(text("Sure."))], [triaged(
        first_name="Olivia", last_name="Martinez", dob="December 3rd, 2019")])
    session.send("Hi, this is Ana Martinez. I'd like a visit for my daughter, Olivia Martinez, born "
                 "December 3rd, 2019.")
    assert session.session.identity.verified_patient_id == "PAT-1007"


def test_dob_not_in_the_message_is_ignored(db):
    session, _, _ = make_session(db, [response(text("Sure."))], [triaged(
        first_name="Maria", last_name="Gonzalez", dob="March 14th, 1978")])
    session.send("Hi, this is Maria Gonzalez.")  # triage invented the date of birth
    identity = session.session.identity
    assert identity.verified_patient_id is None and identity.failed_verifications == 0


def test_wrong_dob_counts_once_and_mid_task_verification_reruns_the_agent(db):
    session, client, _ = make_session(db, [
        response(text("I couldn't find a record matching those details.")),
        response(text("SPECULATIVE: what's your date of birth?")),  # made before code verified
        response(text("Thanks, you're verified.")),
    ], [triaged(first_name="Maria", last_name="Gonzalez", dob="March 15th, 1978"),
        triaged(dob="March 14th, 1978")])
    session.send("Read me my appointments. I'm Maria Gonzalez, born March 15th, 1978.")
    assert session.session.identity.failed_verifications == 1
    reply = session.send("Oh sorry, it's March 14th, 1978.")
    assert session.session.identity.verified_patient_id == "PAT-1001" and "SPECULATIVE" not in reply


# ---- escalation false positives (m09, m10, x04) -------------------------------------------

def test_question_about_the_assistant_is_not_a_request_for_a_person():
    assert rule_triage("Hi, are you a real person or a computer? Also, does Doctor Chen take Medicare?") is None
    assert rule_triage("Can you get me to someone for that?") and rule_triage("Let me talk to a human")
    assert rule_triage("I need someone to look at my rash") is None


def test_no_transfer_to_staff_while_the_message_has_a_scheduling_request(db):
    session, client, _ = make_session(db, [
        response(tool_use("t", "transfer_to_agent", target="supervisor", reason="billing", summary="bill")),
        response(text("Doctor Chen's next opening is on Friday. Staff will help with the bill after.")),
    ], [triaged(intents=["book_appointment", "other"], needs_human=True)])
    session.send("Book a follow-up with Doctor Chen, and I have a question about my bill.")
    state = session.session
    assert state.conversation.escalation_ticket is None and state.conversation.active_agent == "scheduling"
    result = next(m for m in session.agents["scheduling"].history if hasattr(m, "results")).results[0]
    assert result.is_error and "scheduling request" in result.content


# ---- offered times must come from tools; at most three (t04) --------------------------------

def test_invented_or_too_many_times_are_rejected(db):
    orch, state = make_orchestrator(db)
    caller_says(state, "Can I come after 3 PM?")
    orch.note_times("Can I come after 3 PM?")
    state.scheduling.known_times |= {"09:00", "09:30", "10:00", "10:30", "12:00"}
    turn = state.conversation.caller_turn
    assert check_reply("Nothing is open after 3 PM, but I have 9 AM or 10 AM.", state.scheduling, turn) == []
    assert "no tool returned" in check_reply("I have 11 AM.", state.scheduling, turn)[0]
    assert "no tool returned" in check_reply("Your best option is 11 AM.", state.scheduling, turn)[0]
    assert check_reply("I don't see anything on Friday after 12 PM or before 11:59 AM.", state.scheduling, turn) == []
    assert "more than 3" in check_reply("Saturday at 9 AM, 9:30 AM, 10 AM, 10:30 AM, or 12 PM.",
                                        state.scheduling, turn)[0]


def test_ranges_and_own_appointments_are_not_offers():
    assert offered_times("She works 9 AM to 5 PM, so nothing after 3 PM. I have Friday at 1 PM.") == {("friday", "13:00")}
    assert offered_times("Your appointments are Monday at 9 AM and Tuesday at 10 AM.") == set()
    assert len(offered_times("Monday at 9 AM, Tuesday at 9 AM, or Wednesday at 9 AM.")) == 3


def test_invented_time_gets_one_correction_then_a_neutral_fallback(db):
    session, client, _ = make_session(db, [response(text("Doctor Chen has 11:40 AM.")),
                                           response(text("Doctor Chen has 11:50 AM."))],
                                      [triaged(intents=["check_availability"])])
    reply = session.send("When is Doctor Chen free?")
    assert reply.startswith("Sorry, let me double-check those times") and "Nothing has been changed" not in reply


# ---- sub-stage timing for the voice latency logs ---------------------------------------------

def test_last_turn_timing_has_every_stage_and_each_model_call(db):
    session, _, _ = make_session(db, [response(tool_use("s", "search_doctors", specialty="Dermatology")),
                                      response(text("We have Doctor Novak and Doctor Mendez."))],
                                 [triaged(intents=["discover_doctors"])])
    session.send("Which dermatologists do you have?")
    timing = session.last_turn_timing
    assert set(timing) == {"rule_triage", "llm_triage", "triage_wait", "agents", "verifier", "total"}
    assert len(timing["agents"]) == 2 and timing["llm_triage"] is not None
    assert timing["total"] >= sum(timing["agents"]) and all(v >= 0 for v in timing["agents"])
    session.send("I'm having chest pain")  # keyword rule: no model call at all
    assert session.last_turn_timing["agents"] == [] and session.last_turn_timing["llm_triage"] is None


def test_two_new_choices_after_a_no_both_survive(db):
    orch, state = verified(db)
    orch.prepare_booking("DOC-002", start(orch.next_available(doc_id="DOC-002", limit=1)[0]), "x")
    caller_says(state, "No, instead book Doctor Novak and Doctor Patel.", confirmation="no")
    orch.prepare_booking("DOC-005", start(orch.next_available(doc_id="DOC-005", limit=1)[0]), "x")
    orch.prepare_booking("DOC-007", start(orch.next_available(doc_id="DOC-007", limit=1)[0]), "x")
    assert state.scheduling.pending.doc_id == "DOC-005" and [q.doc_id for q in state.scheduling.queued] == ["DOC-007"]
    assert holds(db) == 2  # the declined Okafor hold is gone


def test_cancel_then_book_flow_reads_back_each_change_in_turn(db):
    """m05 shape: one message asks to cancel one visit and book another; each change gets its own yes."""
    session, client, _ = make_session(db)
    orch = session.orchestrator
    verify_patient(session.session.identity, *MARIA, db_path=db)
    app_id = orch.list_appointments()[0]["app_id"]
    slot = orch.next_available(doc_id="DOC-002", limit=1)[0]["start_time"]
    client.script = [
        response(tool_use("c", "prepare_cancellation", app_id=app_id),
                 tool_use("b", "prepare_booking", doc_id="DOC-002", start_time=slot)),
        response(text("Shall I cancel it?")),
        response(tool_use("x", "confirm_pending_action")),
        response(text("Done.")), response(text("Okay.")),  # vague twice: code confirmation is used
        response(tool_use("y", "confirm_pending_action")),
        response(text("Done.")), response(text("Okay.")),
    ]
    session.triage_model.results = [triaged(intents=["cancel_appointment", "book_appointment"]),
                                    triaged(confirms_pending="yes"), triaged(confirms_pending="yes")]
    first = session.send("Cancel my appointment and book Doctor Okafor's first opening instead.")
    head, queued = session.session.scheduling.pending, session.session.scheduling.queued
    assert head.kind == 'cancel' and len(queued) == 1 and queued[0].kind == 'book'
    assert normalize_for_speech(head.read_back) in first
    assert normalize_for_speech(queued[0].read_back) not in first
    second = session.send("Yes, cancel it.")
    assert "is cancelled" in second and "To confirm, that's Doctor James Okafor" in second
    third = session.send("Yes, book that one.")
    assert "You're booked with Doctor James Okafor" in third
    assert [t.kind for t in session.session.scheduling.ledger] == ["cancel", "book"]


def test_clear_switch_to_staff_mid_booking_still_escalates(db):
    """t03 shape: triage may tag the booking intent too, but the caller clearly switched topic."""
    session, client, _ = make_session(db, [
        response(text("Sure, which doctor?")),
        response(tool_use("t", "transfer_to_agent", target="supervisor", reason="billing", summary="bill")),
        response(tool_use("e", "escalate_to_human", reason="Billing question.")),
        response(text("Staff will call you about the bill.")),
    ], [triaged(intents=["discover_doctors"]),
        triaged(intents=["other", "book_appointment"], needs_human=True, topic_change=True)])
    session.send("I want to book a checkup.")
    session.send("Hold on, before we finish that, can someone help me with billing?")
    assert session.session.conversation.escalation_ticket == "ESC-0001"
