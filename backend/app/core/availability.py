"""Merge-intervals availability: a doctor's free time = working hours minus merged bookings."""

import json
import sqlite3
from collections import defaultdict
from collections.abc import Iterable
from datetime import date, datetime, time

from app.core.clock import clinic_now

WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")

Interval = tuple[datetime, datetime]


def merge_intervals(intervals: Iterable[Interval]) -> list[Interval]:
    """Sort and merge overlapping or touching intervals: [(9,10),(10,11),(13,14)] -> [(9,11),(13,14)]."""
    merged: list[Interval] = []
    for start, end in sorted(intervals):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def subtract_intervals(window: Interval, busy: list[Interval]) -> list[Interval]:
    """Parts of `window` not covered by `busy` (which must be merged and sorted)."""
    free: list[Interval] = []
    cursor, window_end = window
    for b_start, b_end in busy:
        if b_start >= window_end:
            break
        if b_end <= cursor:
            continue
        if b_start > cursor:
            free.append((cursor, b_start))
        cursor = max(cursor, b_end)
    if cursor < window_end:
        free.append((cursor, window_end))
    return free


def busy_intervals(
    conn: sqlite3.Connection, doc_id: str, day: date,
    now: datetime | None = None, session_id: str | None = None,
) -> list[Interval]:
    """Everything that blocks a doctor's time on `day`: live appointments plus unexpired slot
    holds of *other* sessions (a session's own hold doesn't block itself). The single source of
    truth for availability; every availability query must go through here."""
    now_iso = (now or clinic_now()).isoformat(timespec="seconds")
    rows = conn.execute(
        "SELECT start_time, end_time FROM appointments "
        "WHERE doc_id = ? AND date(start_time) = ? AND status != 'cancelled' "
        "UNION ALL "
        "SELECT start_time, end_time FROM slot_holds "
        "WHERE doc_id = ? AND date(start_time) = ? AND expires_at > ? AND session_id IS NOT ?",
        (doc_id, day.isoformat(), doc_id, day.isoformat(), now_iso, session_id),
    )
    return [(datetime.fromisoformat(r["start_time"]), datetime.fromisoformat(r["end_time"])) for r in rows]


def free_time(
    conn: sqlite3.Connection, doc_id: str, day: date,
    now: datetime | None = None, session_id: str | None = None,
) -> list[dict]:
    """Continuous free windows for a doctor on `day`, sorted by start time."""
    doctor = conn.execute("SELECT doctor_time FROM doctors WHERE doc_id = ?", (doc_id,)).fetchone()
    if doctor is None:
        raise ValueError(f"Unknown doc_id: {doc_id}")

    # Working hours for the day, merged per location (adjacent blocks at one site become one).
    work_by_location: dict[str, list[Interval]] = defaultdict(list)
    for block in json.loads(doctor["doctor_time"]):
        if block["day"] == WEEKDAYS[day.weekday()]:
            work_by_location[block["location"]].append((
                datetime.combine(day, time.fromisoformat(block["start"])),
                datetime.combine(day, time.fromisoformat(block["end"])),
            ))

    busy = merge_intervals(busy_intervals(conn, doc_id, day, now, session_id))

    windows = [
        {"start": f_start, "end": f_end, "location": location,
         "minutes": int((f_end - f_start).total_seconds() // 60)}
        for location, blocks in work_by_location.items()
        for work in merge_intervals(blocks)
        for f_start, f_end in subtract_intervals(work, busy)
    ]
    return sorted(windows, key=lambda w: w["start"])
