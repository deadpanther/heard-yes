from contextlib import closing
from datetime import date, datetime, timedelta

import pytest

from app.core.availability import free_time, merge_intervals, subtract_intervals
from app.db.database import connect, init_db
from app.services.scheduling import available_slots


def t(hhmm: str) -> datetime:
    return datetime.fromisoformat(f"2026-11-02T{hhmm}")


@pytest.fixture
def conn(tmp_path):
    path = tmp_path / "ehr.db"
    init_db(path)
    with closing(connect(path)) as c:
        yield c


def test_merge_intervals_overlapping_touching_unsorted():
    got = merge_intervals([(t("13:00"), t("14:00")), (t("09:00"), t("10:00")),
                           (t("10:00"), t("10:30")), (t("09:30"), t("09:45"))])
    assert got == [(t("09:00"), t("10:30")), (t("13:00"), t("14:00"))]
    assert merge_intervals([]) == []


def test_subtract_intervals():
    window = (t("09:00"), t("17:00"))
    busy = [(t("08:00"), t("09:30")), (t("11:00"), t("12:00")), (t("16:30"), t("18:00"))]
    assert subtract_intervals(window, busy) == [
        (t("09:30"), t("11:00")), (t("12:00"), t("16:30")),
    ]
    assert subtract_intervals(window, []) == [window]
    assert subtract_intervals(window, [(t("08:00"), t("18:00"))]) == []


def test_free_time_matches_available_slots(conn):
    """Free windows must cover exactly the open slots: same total minutes, no booked overlap."""
    today = date.today()
    for offset in range(14):
        day = today + timedelta(days=offset)
        for doc in conn.execute("SELECT doc_id, slot_minutes FROM doctors").fetchall():
            windows = free_time(conn, doc["doc_id"], day)
            slots = available_slots(conn, doc["doc_id"], day)
            assert sum(w["minutes"] for w in windows) == len(slots) * doc["slot_minutes"]
            for s in slots:
                assert any(w["start"] <= s["start"] and s["end"] <= w["end"] for w in windows)
            # Windows are maximal: no two windows at the same location touch.
            for a, b in zip(windows, windows[1:]):
                assert a["end"] < b["start"] or a["location"] != b["location"]


def test_free_time_unknown_doctor(conn):
    with pytest.raises(ValueError):
        free_time(conn, "DOC-999", date.today())
