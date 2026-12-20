"""Review regressions (search): caller preferences and slot search. Newer statements win over older
ones, ranges never invert, searches respect location, fallbacks offer real alternatives, and wishes
stated with a "yes" are kept for the next visit while the booked visit's wishes are cleared."""

import json
from contextlib import closing
from datetime import date, datetime, time, timedelta

from app.agent.identity import verify_patient
from app.agent.state import CallerDetails
from app.agent.triage import visit_details
from app.db.database import connect
from tests.helpers import (
    Clock, caller_says, first_free_slot, make_orchestrator, make_session, response, text, tool_use, triaged,
)

MARIA = ("Maria", "Gonzalez", "1978-03-14")


def verified(db, clock=datetime.now):
    orch, state = make_orchestrator(db, clock=clock)
    verify_patient(state.identity, *MARIA, db_path=db)
    caller_says(state, "hi")
    return orch, state


def says(orch, state, text_: str, **fields) -> None:
    """A new caller message whose visit details triage merges, as runtime._apply_triage does."""
    caller_says(state, text_)
    orch.merge_request(**visit_details(triaged(**fields)))


def next_weekday(wd: int, today: date | None = None) -> date:
    today = today or date.today()
    return today + timedelta(days=(wd - today.weekday()) % 7 or 7)


def hhmm(slot: dict) -> str:
    return slot["start_time"][11:16]


# ---- confirm-wipes-same-turn-prefs -----------------------------------------------------------

def test_wishes_stated_with_the_yes_are_kept_for_the_next_visit_and_not_booked(db):
    slot = first_free_slot(db, "DOC-005")
    monday = next_weekday(0)
    sunday = monday + timedelta(days=6)
    session, client, _ = make_session(db, [
        response(tool_use("t1", "prepare_booking", doc_id="DOC-005", start_time=slot)),
        response(text("Shall I book it?")),
        response(tool_use("t2", "confirm_pending_action")),
        response(tool_use("t3", "find_next_available", specialty="Family Medicine")),
        response(text("Okay.")), response(text("Okay.")), response(text("Okay.")),
    ], [
        triaged(first_name="Maria", last_name="Gonzalez", dob="1978-03-14"),
        triaged(confirms_pending="yes", earliest_date=monday.isoformat(), latest_date=sunday.isoformat(),
                time_of_day="morning", reason="diabetes checkup"),
    ])
    session.send(f"I'm Maria Gonzalez, born March 14 1978. Book Doctor Novak at {slot}.")
    session.send("Yes. And I also need a family medicine visit next week, mornings, for my diabetes checkup.")

    ledger = session.session.scheduling.ledger
    assert [t.doc_id for t in ledger] == ["DOC-005"]
    with closing(connect(db)) as conn:
        saved = conn.execute("SELECT reason FROM appointments WHERE app_id = ?", (ledger[0].app_id,)).fetchone()
    assert saved["reason"] == "Not stated"  # the next visit's reason never lands on this record
    req = session.session.scheduling.request
    assert (req.earliest_date, req.latest_date, req.time_of_day, req.reason) == (
        monday.isoformat(), sunday.isoformat(), "morning", "diabetes checkup")

    result = next(b for b in client.calls[4]["messages"][-1]["content"] if b.get("type") == "tool_result")
    found = json.loads(result["content"])
    assert found["caller_preferences_applied"] and found["slots"]
    assert all(monday <= datetime.fromisoformat(s["start_time"]).date() <= sunday
               and datetime.fromisoformat(s["start_time"]).time() < time(12) for s in found["slots"])


def test_confirm_clears_the_booked_visits_wishes_but_keeps_this_turns(db):
    orch, state = verified(db)
    orch.merge_request(preferred_days="tue", time_of_day="afternoon", reason="checkup")
    orch.prepare_booking("DOC-002", datetime.fromisoformat(first_free_slot(db, "DOC-002")))
    says(orch, state, "Yes. Next one in the mornings please.", time_of_day="morning")
    state.conversation.confirmation = "yes"
    orch.confirm()
    req = state.scheduling.request
    assert (req.preferred_days, req.time_of_day, req.reason) == (None, "morning", None)


def test_wishes_restated_with_the_yes_survive_for_the_next_visit(db):
    """'Both next week mornings': the yes restates the same wishes, which still count as stated."""
    orch, state = verified(db)
    monday = next_weekday(0)
    week = dict(earliest_date=monday.isoformat(), latest_date=(monday + timedelta(days=6)).isoformat())
    says(orch, state, "Novak next week, mornings.", time_of_day="morning", **week)
    slot = orch.find_slots(doc_id="DOC-005")["slots"][0]["start_time"]
    orch.prepare_booking("DOC-005", datetime.fromisoformat(slot))
    says(orch, state, "Yes, and a family medicine one too, next week mornings.", time_of_day="morning", **week)
    state.conversation.confirmation = "yes"
    orch.confirm()
    req = state.scheduling.request
    assert (req.time_of_day, req.earliest_date, req.latest_date) == ("morning", *week.values())


# ---- preferred-date-time-leak --------------------------------------------------------------------

def test_preferred_date_and_time_cleared_after_booking(db):
    orch, state = verified(db)
    slot = first_free_slot(db, "DOC-002")
    orch.update_request(CallerDetails(preferred_date=slot[:10], preferred_time=slot[11:16]))
    orch.prepare_booking("DOC-002", datetime.fromisoformat(slot))
    caller_says(state, "yes", "yes")
    orch.confirm()
    details = state.caller_details()
    assert "preferred_date" not in details and "preferred_time" not in details


# ---- halfrange-merge-inverts-window -------------------------------------------------------------

def test_newer_time_bound_replaces_an_older_exact_pick(db):
    orch, state = verified(db)
    says(orch, state, "Can I do 10 AM?", earliest_time="10:00", latest_time="10:00")
    says(orch, state, "Anything after 2 works too.", earliest_time="14:00")
    assert orch.caller_window() == {"earliest": time(14)}
    shown = orch.availability("DOC-002", next_weekday(1))["bookable_slots"]
    assert shown and all(hhmm(s) >= "14:00" for s in shown)
    slots = orch.find_slots(doc_id="DOC-002")["slots"]
    assert slots and all(hhmm(s) >= "14:00" for s in slots)


def test_after_3_following_a_3pm_pick_still_filters(db):
    orch, state = verified(db)
    says(orch, state, "3 PM?", earliest_time="15:00", latest_time="15:00")
    says(orch, state, "Anything after 3?", earliest_time="15:00")
    assert orch.caller_window() == {"earliest": time(15)}
    slots = orch.find_slots(doc_id="DOC-002", limit=10)["slots"]
    assert slots and all(hhmm(s) >= "15:00" for s in slots)


def test_newer_start_date_replaces_an_older_end_date(db):
    orch, state = verified(db)
    later = date.today() + timedelta(days=10)
    says(orch, state, "Before the 10th.", latest_date=(date.today() + timedelta(days=5)).isoformat())
    says(orch, state, "Actually after the 15th.", earliest_date=later.isoformat())
    assert orch.caller_window() == {"from_date": later}
    docs = orch.search_doctors(specialty="Family Medicine", include_next_available=True)
    assert all(d["next_available"] and d["next_available"]["start_time"][:10] >= later.isoformat() for d in docs)


def test_window_inverted_in_one_statement_never_empties_the_search(db):
    orch, _ = verified(db)
    soon, later = date.today() + timedelta(days=5), date.today() + timedelta(days=10)
    orch.merge_request(earliest_time="14:00", latest_time="10:00",
                       earliest_date=later.isoformat(), latest_date=soon.isoformat())
    assert orch.caller_window() == {"earliest": time(14), "from_date": later}
    docs = orch.search_doctors(specialty="Family Medicine", include_next_available=True)
    assert all(d["next_available"] for d in docs)


# ---- exact-pick-hidden-by-stale-tod -------------------------------------------------------------

def test_exact_pick_is_not_hidden_by_an_older_time_of_day(db):
    orch, state = verified(db)
    tue = next_weekday(1)
    morning = [hhmm(s) for s in orch.availability("DOC-002", tue, ignore_preferences=True)["bookable_slots"]
               if hhmm(s) < "12:00"]
    pick = morning[-1]
    says(orch, state, "Afternoons are best.", time_of_day="afternoon")
    says(orch, state, f"Can I do {pick} Tuesday?", earliest_time=pick, latest_time=pick)
    assert pick in [hhmm(s) for s in orch.availability("DOC-002", tue)["bookable_slots"]]


def test_newer_time_of_day_replaces_an_older_after_time(db):
    orch, state = verified(db)
    says(orch, state, "After 3.", earliest_time="15:00")
    says(orch, state, "Actually, mornings.", time_of_day="morning")
    assert orch.caller_window() == {"earliest": time(0), "latest": time(11, 59)}
    slots = orch.find_slots(doc_id="DOC-002")["slots"]
    assert slots and all(hhmm(s) < "12:00" for s in slots)


# ---- next-available-ignores-location ------------------------------------------------------------

def test_search_doctors_next_openings_are_at_the_requested_location(db):
    orch, state = verified(db, clock=Clock(datetime.combine(next_weekday(0), time(7, 0))))
    docs = orch.search_doctors(location="Northside", include_next_available=True)
    assert all("Northside" in d["next_available"]["location"] for d in docs)
    says(orch, state, "Evenings.", time_of_day="evening")  # Chen's Northside Friday ends at noon
    docs = orch.search_doctors(location="Northside", include_next_available=True)
    fallback = [d["next_available_any_time"] for d in docs if "next_available_any_time" in d]
    assert fallback and all("Northside" in s["location"] for s in fallback)


# ---- fallback-reuses-explicit-filters -----------------------------------------------------------

def test_nearest_other_times_offered_when_filters_are_passed_explicitly(db):
    orch, state = verified(db)
    says(orch, state, "Fridays after 3.", preferred_days=["fri"], earliest_time="15:00")
    result = orch.find_slots(doc_id="DOC-005", weekdays=["fri"], earliest=time(15))
    assert result["no_slot_fits_caller_preferences"] and result["nearest_other_times"]


def test_search_doctors_any_time_fallback_keeps_the_callers_start_date(db):
    orch, state = verified(db)
    later = date.today() + timedelta(days=10)
    says(orch, state, "After the 15th, evenings.", earliest_date=later.isoformat(), time_of_day="evening")
    okafor = orch.search_doctors(name="Okafor", include_next_available=True)[0]  # done by 4 PM
    assert okafor["next_available"] is None
    assert okafor["next_available_any_time"]["start_time"][:10] >= later.isoformat()


# ---- today-window-dropped -----------------------------------------------------------------------

def test_today_window_bounds_the_search(db):
    thu_5pm = datetime.combine(next_weekday(3), time(17, 0))  # Dermatology is done for the day
    orch, state = verified(db, clock=Clock(thu_5pm))
    today = thu_5pm.date()
    says(orch, state, "Anything today?", earliest_date=today.isoformat(), latest_date=today.isoformat())
    assert orch.caller_window() == {"to_date": today}
    result = orch.find_slots(specialty="Dermatology")
    assert result["slots"] == [] and result["no_slot_fits_caller_preferences"]
    assert result["nearest_other_times"] and all(s["start_time"][:10] > today.isoformat()
                                                  for s in result["nearest_other_times"])
