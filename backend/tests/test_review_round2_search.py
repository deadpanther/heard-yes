"""Round-2 review regressions (orchestrator): a follow-up half-bound narrows the caller's stated range
instead of replacing it, and a yes that names its own action is not refused for also mentioning a
queued change of another kind."""

from datetime import date, datetime, time, timedelta

import pytest

from app.agent.identity import verify_patient
from app.agent.tools.base import ToolError
from tests.helpers import caller_says, first_free_slot, make_orchestrator

MARIA = ("Maria", "Gonzalez", "1978-03-14")


def next_monday() -> date:
    today = date.today()
    return today + timedelta(days=(7 - today.weekday()) or 7)


# ---- follow-up bound narrows ---------------------------------------------------------------------

def test_follow_up_time_bound_narrows_the_earlier_one(db):
    orch, state = make_orchestrator(db)
    caller_says(state, "Something after 2 please.")
    orch.merge_request(earliest_time="14:00")
    caller_says(state, "Anything before 4?")
    orch.merge_request(latest_time="16:00")
    assert orch.caller_window() == {"earliest": time(14), "latest": time(16)}


def test_follow_up_date_bound_narrows_the_earlier_week(db):
    orch, state = make_orchestrator(db)
    monday = next_monday()
    caller_says(state, "Next week.")
    orch.merge_request(earliest_date=monday.isoformat(), latest_date=(monday + timedelta(days=6)).isoformat())
    caller_says(state, "Not before Wednesday though.")
    orch.merge_request(earliest_date=(monday + timedelta(days=2)).isoformat())
    assert orch.caller_window() == {"from_date": monday + timedelta(days=2), "to_date": monday + timedelta(days=6)}


def test_follow_up_bound_that_would_invert_the_range_replaces_it(db):
    orch, state = make_orchestrator(db)
    caller_says(state, "After 2.")
    orch.merge_request(earliest_time="14:00")
    caller_says(state, "Actually, before 10.")
    orch.merge_request(latest_time="10:00")
    assert orch.caller_window() == {"latest": time(10)}


def test_bound_stated_with_the_yes_is_all_that_is_kept_for_the_next_visit(db):
    orch, state = make_orchestrator(db)
    verify_patient(state.identity, *MARIA, db_path=db)
    caller_says(state, "After 2.")
    orch.merge_request(earliest_time="14:00")
    orch.prepare_booking("DOC-002", datetime.fromisoformat(first_free_slot(db, "DOC-002")))
    caller_says(state, "Yes. And the next one before 4.", confirmation="yes")
    orch.merge_request(latest_time="16:00")
    orch.confirm()
    assert orch.caller_window() == {"latest": time(16)}


# ---- yes names its own action and a queued one ----------------------------------------------------

def _cancel_then_queued_booking(db):
    orch, state = make_orchestrator(db)
    verify_patient(state.identity, *MARIA, db_path=db)
    caller_says(state, "Cancel my appointment, and book me with another doctor.")
    appt = orch.list_appointments()[0]
    other = next(d for d in ("DOC-001", "DOC-002", "DOC-007") if d != appt.get("doc_id"))
    orch.prepare_cancellation(appt["app_id"])
    queued = orch.prepare_booking(other, datetime.fromisoformat(orch.next_available(doc_id=other, limit=1)[0]["start_time"]))
    assert "Queued" in queued["next_step"]
    return orch, state, state.scheduling.queued[0].doctor_name.split()[-1]


def test_yes_to_the_cancel_that_also_mentions_the_queued_booking_confirms_the_cancel(db):
    orch, state, last = _cancel_then_queued_booking(db)
    caller_says(state, f"Yes, cancel it, and then book Doctor {last} too.", confirmation="yes")
    assert orch.confirm()["done"] == "cancel"


def test_yes_naming_only_the_queued_booking_still_does_not_cancel(db):
    orch, state, last = _cancel_then_queued_booking(db)
    caller_says(state, f"Yes, Doctor {last} please.", confirmation="yes")
    with pytest.raises(ToolError, match="named a different change"):
        orch.confirm()
    assert state.scheduling.ledger == []
