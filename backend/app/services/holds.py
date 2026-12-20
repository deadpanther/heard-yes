"""Slot holds: reserve a slot for one session for a few minutes while the caller confirms.

All functions expect the caller to hold a write transaction (BEGIN IMMEDIATE), so the
check-then-insert can't race with another session.
"""

import sqlite3
from datetime import datetime, timedelta
from uuid import uuid4


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")


def place_hold(
    conn: sqlite3.Connection, session_id: str, doc_id: str, start: datetime, end: datetime,
    location: str, now: datetime, ttl_minutes: int,
) -> dict:
    """Hold one slot for this session; a session may hold several (one per prepared action).
    Raises sqlite3.IntegrityError if the slot is already held. Caller must have checked the slot
    is otherwise free."""
    conn.execute("DELETE FROM slot_holds WHERE expires_at <= ?", (_iso(now),))
    hold = {
        "hold_id": f"HLD-{uuid4().hex[:8].upper()}",
        "expires_at": _iso(now + timedelta(minutes=ttl_minutes)),
    }
    conn.execute(
        "INSERT INTO slot_holds (hold_id, session_id, doc_id, start_time, end_time, location, expires_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (hold["hold_id"], session_id, doc_id, start.isoformat(timespec="minutes"),
         end.isoformat(timespec="minutes"), location, hold["expires_at"]),
    )
    return hold


def release_hold(conn: sqlite3.Connection, hold_id: str) -> None:
    conn.execute("DELETE FROM slot_holds WHERE hold_id = ?", (hold_id,))


def own_hold_is_active(conn: sqlite3.Connection, hold_id: str, session_id: str, now: datetime) -> bool:
    return conn.execute(
        "SELECT 1 FROM slot_holds WHERE hold_id = ? AND session_id = ? AND expires_at > ?",
        (hold_id, session_id, _iso(now)),
    ).fetchone() is not None
