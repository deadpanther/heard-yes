"""SchedulingOrchestrator: two-step changes, slot holds, ledger, rules, discovery."""

import json
from contextlib import closing
from datetime import datetime, time, timedelta

import pytest

from app.agent.identity import verify_patient
from app.agent.tools.base import ToolError
from app.db.database import connect, init_db
from tests.helpers import caller_says, first_free_slot, make_orchestrator

MARIA = ("Maria", "Gonzalez", "1978-03-14")


class Clock:
    def __init__(self):
        self.now = datetime.now().replace(second=0, microsecond=0)

    def __call__(self):
        return self.now


def verified(db, **kw):
    orch, state = make_orchestrator(db, **kw)
    verify_patient(state.identity, *MARIA, db_path=db)
    return orch, state


def first_slot(orch, **kw):
    return datetime.fromisoformat(orch.next_available(limit=1, **kw)[0]["start_time"])


def book(orch, state, doc_id, start):
    orch.prepare_booking(doc_id, start, "checkup")
    caller_says(state, "yes", confirmation="yes")
    return orch.confirm()


# ---- two-step protocol ------------------------------------------------------

def test_book_needs_later_turn_yes_and_verification(db):
    orch, state = make_orchestrator(db)
    caller_says(state, "the first one please")
    start = datetime.fromisoformat(first_free_slot(db))  # Maria verifies later: a time she can take
    prepared = orch.prepare_booking("DOC-002", start, "checkup")
    assert "Shall I book it?" in prepared["read_back"] and prepared["caller_verified"] is False

    state.conversation.confirmation = "yes"
    with pytest.raises(ToolError, match="Verify the caller"):
        orch.confirm()
    verify_patient(state.identity, *MARIA, db_path=db)
    with pytest.raises(ToolError, match="hasn't heard the read-back"):
        orch.confirm()  # same turn the read-back was created

    caller_says(state, "hmm, maybe", confirmation="unclear")
    with pytest.raises(ToolError, match="hasn't clearly said yes"):
        orch.confirm()
    orch.note_heard(state.scheduling.pending.read_back)  # the agent reads it back again this turn

    caller_says(state, "yes", confirmation="yes")
    done = orch.confirm()
    assert done["app_id"] in done["confirmation"] and state.scheduling.pending is None
    txn = state.scheduling.ledger[-1]
    assert (txn.kind, txn.app_id, txn.expected_status, txn.verified) == ("book", done["app_id"], "scheduled", None)
    with closing(connect(db)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM slot_holds").fetchone()[0] == 0  # hold released


def test_nothing_pending_and_discard(db):
    orch, state = verified(db)
    with pytest.raises(ToolError, match="Nothing to confirm"):
        orch.confirm()
    orch.prepare_booking("DOC-002", first_slot(orch, doc_id="DOC-002"), "x")
    orch.discard_pending()
    assert state.scheduling.pending is None
    with closing(connect(db)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM slot_holds").fetchone()[0] == 0


def test_reschedule_and_cancel_are_two_step(db):
    orch, state = verified(db)
    booked = book(orch, state, "DOC-002", first_slot(orch, doc_id="DOC-002"))
    later = orch.next_available(doc_id="DOC-002", limit=5)[-1]["start_time"]

    orch.prepare_reschedule(booked["app_id"], datetime.fromisoformat(later))
    caller_says(state, "yes", confirmation="yes")
    moved = orch.confirm()
    txn = state.scheduling.ledger[-1]
    assert txn.kind == "reschedule" and txn.old_app_id == booked["app_id"] and txn.start_time == later

    orch.prepare_cancellation(moved["app_id"])
    caller_says(state, "yes", confirmation="yes")
    orch.confirm()
    assert state.scheduling.ledger[-1].expected_status == "cancelled"
    with closing(connect(db)) as conn:
        statuses = dict(conn.execute("SELECT app_id, status FROM appointments WHERE app_id IN (?, ?)",
                                     (booked["app_id"], moved["app_id"])).fetchall())
    assert statuses == {booked["app_id"]: "cancelled", moved["app_id"]: "cancelled"}


def test_name_change_drops_verification(db):
    orch, state = verified(db)
    state.identity.claim(first_name="Sofia")  # "it's actually for my daughter"
    assert state.identity.verified_patient_id is None
    with pytest.raises(ToolError, match="not verified"):
        orch.list_appointments()


# ---- holds ------------------------------------------------------------------

def test_hold_blocks_other_sessions_until_expiry(db):
    clock = Clock()
    a, a_state = verified(db, session_id="A", clock=clock)
    b, _ = make_orchestrator(db, session_id="B", clock=clock)
    start = first_slot(a, doc_id="DOC-002", from_date=clock.now.date() + timedelta(days=1))  # not past in 6 min
    a.prepare_booking("DOC-002", start, "x")

    day = b.availability("DOC-002", start.date())
    assert start.isoformat(timespec="minutes") not in {s["start_time"] for s in day["bookable_slots"]}
    with pytest.raises(ToolError):
        b.prepare_booking("DOC-002", start, "x")

    clock.now += timedelta(minutes=6)  # A's 5-minute hold lapses
    b.prepare_booking("DOC-002", start, "x")  # B can take it now
    caller_says(a_state, "yes", confirmation="yes")
    with pytest.raises(ToolError, match="hold expired"):
        a.confirm()
    assert a_state.scheduling.pending is None


def test_expired_hold_still_confirms_if_slot_free(db):
    clock = Clock()
    orch, state = verified(db, clock=clock)
    start = next(datetime.fromisoformat(s["start_time"]) for s in orch.next_available(doc_id="DOC-002", limit=10)
                 if datetime.fromisoformat(s["start_time"]) > clock.now + timedelta(hours=1))
    orch.prepare_booking("DOC-002", start, "x")
    clock.now += timedelta(minutes=10)
    caller_says(state, "yes", confirmation="yes")
    assert orch.confirm()["done"] == "book"


# ---- rules ------------------------------------------------------------------

def test_business_rules(db):
    orch, state = verified(db)
    with pytest.raises(ToolError, match="Pediatrics"):
        orch.prepare_booking("DOC-003", first_slot(orch, doc_id="DOC-003"), "x")
    with pytest.raises(ToolError, match="past"):
        orch.prepare_booking("DOC-001", datetime(2020, 1, 6, 9), "x")
    with closing(connect(db)) as conn:
        seen = conn.execute("SELECT 1 FROM appointments WHERE doc_id='DOC-004' AND patient_id='PAT-1001' "
                            "AND status='completed'").fetchone()
        other = conn.execute("SELECT app_id FROM appointments WHERE patient_id != 'PAT-1001' AND status='scheduled' "
                             "AND start_time > ? LIMIT 1", (datetime.now().isoformat(),)).fetchone()["app_id"]
    if not seen:
        with pytest.raises(ToolError, match="not accepting"):
            orch.prepare_booking("DOC-004", first_slot(orch, doc_id="DOC-004"), "x")
    with pytest.raises(ToolError, match="No appointment"):
        orch.prepare_cancellation(other)  # someone else's record


def test_verified_patient_never_offered_own_busy_times(db):
    orch, _ = verified(db)
    with closing(connect(db)) as conn:
        mine = [(r[0], r[1]) for r in conn.execute(
            "SELECT start_time, end_time FROM appointments WHERE patient_id='PAT-1001' AND status='scheduled' "
            "AND start_time > ?", (datetime.now().isoformat(),))]
    offered = orch.next_available(specialty="family", limit=10) + orch.next_available(specialty="cardio", limit=10)
    for s in offered:
        assert not any(b0 <= s["start_time"] < b1 for b0, b1 in mine)


# ---- discovery --------------------------------------------------------------

def test_dermatologists_insurance_and_compare(db):
    orch, state = make_orchestrator(db)
    derm = orch.search_doctors(specialty="dermatology", include_next_available=True)
    assert {d["doc_id"] for d in derm} == {"DOC-005", "DOC-009"} and all(d["next_available"] for d in derm)
    novak = orch.search_doctors(name="novak")[0]
    assert "Aetna" not in novak["accepted_insurance"] and novak["bio"]
    assert [d["doc_id"] for d in orch.search_doctors(specialty="derm", insurance="aetna")] == ["DOC-009"]
    assert state.scheduling.focus_doc_id == "DOC-005"
    assert state.conversation.intents == ["discover_doctors", "doctor_info"]


def test_weekday_and_time_filters(db):
    orch, _ = make_orchestrator(db)
    slots = orch.next_available(specialty="dermatology", weekdays=["fri"], earliest=time(15), limit=5)
    assert slots and {s["doc_id"] for s in slots} == {"DOC-009"}
    for s in slots:
        start = datetime.fromisoformat(s["start_time"])
        assert start.strftime("%a").lower() == "fri" and start.hour >= 15


def test_doctor_off_that_day(db):
    orch, _ = make_orchestrator(db)
    day = datetime.now().date()
    while day.weekday() in (0, 2, 4):  # Novak works Mon/Wed/Fri
        day += timedelta(days=1)
    avail = orch.availability("DOC-005", day)
    assert avail["works_this_day"] is False and avail["bookable_slots"] == []


def test_migration_adds_columns_new_doctors_and_holds_table(db):
    with closing(connect(db)) as conn:
        conn.execute("DELETE FROM appointments WHERE doc_id = 'DOC-009'")
        conn.execute("DELETE FROM doctors WHERE doc_id = 'DOC-009'")
        conn.execute("ALTER TABLE doctors DROP COLUMN accepted_insurance")
        conn.execute("ALTER TABLE doctors DROP COLUMN bio")
        conn.execute("DROP TABLE slot_holds")
        before = conn.execute("SELECT COUNT(*) FROM appointments").fetchone()[0]
        conn.commit()
    init_db(db)
    with closing(connect(db)) as conn:
        novak = conn.execute("SELECT accepted_insurance, bio FROM doctors WHERE doc_id='DOC-005'").fetchone()
        assert "Cigna" in json.loads(novak["accepted_insurance"]) and novak["bio"]
        assert conn.execute("SELECT 1 FROM doctors WHERE doc_id='DOC-009'").fetchone()
        assert conn.execute("SELECT COUNT(*) FROM slot_holds").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM appointments").fetchone()[0] == before


def test_patient_clash_checked_at_confirm_even_if_prepared_unverified(db):
    """Regression: preparing before verification skipped the 'patient already busy' check."""
    orch, state = make_orchestrator(db)
    start = first_slot(orch, doc_id="DOC-002")
    end = start + timedelta(minutes=20)
    iso = start.isoformat(timespec="minutes")
    with closing(connect(db)) as conn:  # Maria already has something at that exact time
        other = conn.execute(  # a doctor free then (seeded appointments depend on the clock)
            "SELECT doc_id FROM doctors WHERE doc_id != 'DOC-002' AND doc_id NOT IN (SELECT doc_id FROM "
            "appointments WHERE start_time = ? AND status != 'cancelled') LIMIT 1", (iso,)).fetchone()[0]
        conn.execute("INSERT INTO appointments (app_id, patient_id, doc_id, start_time, end_time, location, "
                     "status, created_at) VALUES ('APT-99998', 'PAT-1001', ?, ?, ?, 'Telehealth', "
                     "'scheduled', '2026-01-01T00:00')", (other, iso, end.isoformat(timespec="minutes")))
        conn.commit()
    orch.prepare_booking("DOC-002", start, "x")  # not verified yet: can't know about the clash
    verify_patient(state.identity, *MARIA, db_path=db)
    caller_says(state, "yes", confirmation="yes")
    with pytest.raises(ToolError, match="hasn't heard the read-back for this patient"):
        orch.confirm()  # a yes from before verification never covered who it is for: read back again
    caller_says(state, "yes", confirmation="yes")
    with pytest.raises(ToolError, match="already has appointment APT-"):  # seeded ones may clash too
        orch.confirm()
