import sqlite3
from contextlib import closing
from datetime import date, timedelta

import pytest

from app.db.database import connect, init_db
from app.services.scheduling import available_slots, slots_for_day

MONDAY = date(2026, 11, 2)


@pytest.fixture
def conn(tmp_path):
    path = tmp_path / "ehr.db"
    init_db(path)
    with closing(connect(path)) as c:
        yield c


def test_slots_for_day_respects_weekday_and_lunch_break():
    blocks = [
        {"day": "mon", "start": "09:00", "end": "12:00", "location": "A"},
        {"day": "mon", "start": "13:00", "end": "14:00", "location": "A"},
        {"day": "tue", "start": "09:00", "end": "17:00", "location": "B"},
    ]
    slots = slots_for_day(blocks, 30, MONDAY)
    assert len(slots) == 8
    assert all(s["start"].hour != 12 for s in slots)
    assert slots_for_day(blocks, 30, MONDAY + timedelta(days=2)) == []


def test_available_slots_excludes_live_bookings(conn):
    today = date.today()
    for offset in range(14):
        day = today + timedelta(days=offset)
        for (doc_id,) in conn.execute("SELECT doc_id FROM doctors"):
            free = {s["start"].isoformat(timespec="minutes") for s in available_slots(conn, doc_id, day)}
            booked = {
                r[0] for r in conn.execute(
                    "SELECT start_time FROM appointments WHERE doc_id = ? AND date(start_time) = ? "
                    "AND status != 'cancelled'", (doc_id, day.isoformat()),
                )
            }
            assert not free & booked


def test_seed_has_varied_schedules_and_bookings(conn):
    assert conn.execute("SELECT COUNT(*) FROM doctors").fetchone()[0] == 9
    assert conn.execute("SELECT COUNT(DISTINCT doctor_time) FROM doctors").fetchone()[0] == 9
    assert conn.execute("SELECT COUNT(DISTINCT patient_id) FROM appointments").fetchone()[0] > 10
    # Pediatrics only sees minors.
    assert conn.execute(
        "SELECT COUNT(*) FROM appointments a JOIN patients p USING (patient_id) "
        "WHERE a.doc_id = 'DOC-003' AND p.dob < '2008-01-01'"
    ).fetchone()[0] == 0


def test_double_booking_rejected(conn):
    row = conn.execute(
        "SELECT * FROM appointments WHERE status = 'scheduled' LIMIT 1"
    ).fetchone()
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO appointments (app_id, patient_id, doc_id, start_time, end_time, location, "
            "status, created_at) VALUES ('APT-X', 'PAT-1001', ?, ?, ?, ?, 'scheduled', '2026-01-01T00:00')",
            (row["doc_id"], row["start_time"], row["end_time"], row["location"]),
        )


def test_unknown_doctor_raises(conn):
    with pytest.raises(ValueError):
        available_slots(conn, "DOC-999", MONDAY)
