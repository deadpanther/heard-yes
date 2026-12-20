import json
import sqlite3
from datetime import date, datetime, time, timedelta

from app.core.availability import WEEKDAYS, busy_intervals


def slots_for_day(doctor_time: list[dict], slot_minutes: int, day: date) -> list[dict]:
    """Every slot a doctor works on `day`, per their weekly schedule (booked or not)."""
    weekday = WEEKDAYS[day.weekday()]
    step = timedelta(minutes=slot_minutes)
    slots = []
    for block in (b for b in doctor_time if b["day"] == weekday):
        start = datetime.combine(day, time.fromisoformat(block["start"]))
        end = datetime.combine(day, time.fromisoformat(block["end"]))
        while start + step <= end:
            slots.append({"start": start, "end": start + step, "location": block["location"]})
            start += step
    return slots


def available_slots(
    conn: sqlite3.Connection, doc_id: str, day: date,
    now: datetime | None = None, session_id: str | None = None,
) -> list[dict]:
    """Free slots for a doctor on `day`: schedule minus live appointments and other sessions'
    unexpired holds."""
    doctor = conn.execute(
        "SELECT doctor_time, slot_minutes FROM doctors WHERE doc_id = ?", (doc_id,)
    ).fetchone()
    if doctor is None:
        raise ValueError(f"Unknown doc_id: {doc_id}")

    booked = busy_intervals(conn, doc_id, day, now, session_id)
    slots = slots_for_day(json.loads(doctor["doctor_time"]), doctor["slot_minutes"], day)
    return [
        s for s in slots
        if not any(b_start < s["end"] and s["start"] < b_end for b_start, b_end in booked)
    ]

