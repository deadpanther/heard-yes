"""Long-term patient memory: curated preferences and call outcomes, per VERIFIED patient.

Owner of SessionState.memory (PatientMemory) and the only code touching patient_preferences /
patient_interactions. Privacy rules, enforced here:
- read and written only for IdentityState.verified_patient_id (set only by
  identity.verify_patient); a name match (identity.lookup) never loads or writes anything;
- every query is scoped to that one patient_id;
- curated: a whitelist of keys (also a DB CHECK) whose values are canonical, from the selected EHR
  (clinic locations, languages, doctor IDs) or fixed sets (weekdays, time of day). Anything
  else is dropped, so no caller free text is stored or shown back;
- attribution: ledger-derived preferences come from transactions for that patient; stated ones
  only from request fields that changed in a turn that ended with that patient verified, so a
  caller who switches patients ("it's for my son") doesn't carry the first one's values over;
- retention: rows older than settings.memory_retention_days are never shown and are deleted.
"""

import logging
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

from app.agent.state import PatientMemory, SchedulingRequest, SessionState, Transaction
from app.core.availability import WEEKDAYS
from app.core.config import settings
from app.db.backend import Connection, DB_ERRORS, is_postgres
from app.db.database import connect
from app.ehr import EhrError, EhrPort
from app.ehr.models import Practitioner
from app.ehr.sqlite import SqliteEhr

logger = logging.getLogger(__name__)

PREFERENCE_LABELS = {  # whitelist (matches the DB CHECK), in display order
    "preferred_location": "location",
    "preferred_doctor": "doctor",
    "preferred_days": "days",
    "preferred_time_of_day": "time of day",
    "language": "language",
}
TIMES_OF_DAY = ("morning", "afternoon", "evening")
MAX_PAST_CALLS = 3
_OUTCOMES = {
    "book": "booked {doctor} for {when} at {location}",
    "reschedule": "moved a visit with {doctor} to {when} at {location}",
    "cancel": "cancelled the {when} visit with {doctor}",
}


def _stamp(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")


def _cutoff(now: datetime) -> str:
    return _stamp(now - timedelta(days=settings.memory_retention_days))


# ---- read ------------------------------------------------------------------------

def load_memory(conn: Connection, patient_id: str, session_id: str, now: datetime,
                directory: list[Practitioner] | None = None) -> PatientMemory:
    """This patient's unexpired memory from OTHER sessions."""
    rows = conn.execute(
        "SELECT p.key, p.value FROM patient_preferences p "
        "WHERE p.patient_id = ? AND p.updated_at >= ? AND p.source_session != ?",
        (patient_id, _cutoff(now), session_id),
    ).fetchall()
    providers = directory if directory is not None else ([] if is_postgres(conn) else SqliteEhr(connection=conn).practitioners())
    names = {d.id: d.name for d in providers}
    shown = {r["key"]: f"Doctor {names[r['value']]} ({r['value']})"
             if r["key"] == "preferred_doctor" and r["value"] in names else r["value"] for r in rows}
    calls = conn.execute(
        "SELECT outcome, created_at FROM patient_interactions "
        "WHERE patient_id = ? AND updated_at >= ? AND session_id != ? ORDER BY updated_at DESC LIMIT ?",
        (patient_id, _cutoff(now), session_id, MAX_PAST_CALLS),
    ).fetchall()
    return PatientMemory(
        patient_id,
        tuple((k, shown[k]) for k in PREFERENCE_LABELS if k in shown),
        tuple(f"{r['created_at'][:10]}: {r['outcome']}" for r in calls),
    )


def refresh_memory(session: SessionState, db_path: str | Path | None, now: datetime,
                   *, ehr: EhrPort | None = None) -> PatientMemory | None:
    """Keep session.memory in step with verification: load it for the verified patient, drop it
    when verification is gone. A DB error leaves it unloaded (logged; retried next turn)."""
    patient_id = session.identity.verified_patient_id
    if patient_id is None:
        session.memory = None
    elif session.memory is None or session.memory.patient_id != patient_id:
        try:
            directory = ehr.practitioners() if ehr is not None else None
            with closing(connect(db_path)) as conn:
                session.memory = load_memory(conn, patient_id, session.conversation.session_id, now, directory)
        except (*DB_ERRORS, EhrError):
            logger.exception("Could not load patient memory for session %s", session.conversation.session_id[:8])
            session.memory = None
    return session.memory


def memory_text(session: SessionState) -> str | None:
    """Memory to show the agent, only while it belongs to the patient verified right now."""
    memory = session.memory
    if memory is None or memory.patient_id != session.identity.verified_patient_id:
        return None
    parts = []
    if memory.preferences:
        parts.append("Preferences: " + "; ".join(f"{PREFERENCE_LABELS[k]} {v}" for k, v in memory.preferences) + ".")
    if memory.past_calls:
        parts.append("Previous calls: " + " | ".join(memory.past_calls) + ".")
    return " ".join(parts) or None


# ---- write -----------------------------------------------------------------------

def _vocabulary(directory: list[Practitioner]) -> tuple[set[str], set[str]]:
    return ({x for d in directory for x in d.locations}, {x for d in directory for x in d.languages})


def _one_of(value: str | None, options: set[str]) -> str | None:
    """The single canonical option the caller's words refer to ("westlake" -> "Westlake Health Pavilion")."""
    v = (value or "").strip().lower()
    hits = [o for o in options if v and (v in o.lower() or o.lower() in v)]
    return hits[0] if len(hits) == 1 else None


def _days(value: str | None) -> str | None:
    codes = {d.strip().lower() for d in (value or "").split(",")}
    return ", ".join(d for d in WEEKDAYS if d in codes) or None


def _time_of_day(start_time: str) -> str:
    hour = datetime.fromisoformat(start_time).hour
    return "morning" if hour < 12 else "afternoon" if hour < 17 else "evening"


def _stated(directory: list[Practitioner], before: SchedulingRequest, after: SchedulingRequest) -> dict[str, str]:
    """Preferences the caller stated this turn (request fields that changed), canonicalized."""
    def changed(field: str) -> str | None:
        value = getattr(after, field)
        return value if value and value != getattr(before, field) else None

    locations, languages = _vocabulary(directory)
    time_of_day = changed("time_of_day")
    found = {
        "preferred_location": _one_of(changed("location"), locations),
        "language": _one_of(changed("language"), languages),
        "preferred_days": _days(changed("preferred_days")),
        "preferred_time_of_day": time_of_day if time_of_day in TIMES_OF_DAY else None,
    }
    return {k: v for k, v in found.items() if v}


def _booked(txns: list[Transaction]) -> dict[str, str]:
    """Preferences implied by confirmed bookings (DB values); the latest one wins."""
    prefs: dict[str, str] = {}
    for t in txns:
        if t.kind != "cancel":
            prefs = {**prefs, "preferred_doctor": t.doc_id, "preferred_location": t.location,
                     "preferred_time_of_day": _time_of_day(t.start_time)}
    return prefs


def _outcome(session: SessionState, txns: list[Transaction]) -> str:
    doctors = session.scheduling.discussed_doctors

    def doctor(doc_id: str) -> str:
        ref = doctors.get(doc_id)
        return f"Doctor {ref.name} ({doc_id})" if ref else doc_id

    parts = [_OUTCOMES[t.kind].format(
        doctor=doctor(t.doc_id), location=t.location,
        when=datetime.fromisoformat(t.start_time).strftime("%a %b %d, %I:%M %p")) for t in txns]
    if session.conversation.escalation_ticket:
        parts.append("handed to clinic staff")
    return "; ".join(parts) or "no appointment changes"


def record_memory(conn: Connection, session: SessionState, stated_before: SchedulingRequest,
                  now: datetime, directory: list[Practitioner] | None = None) -> None:
    """At the end of a caller turn: save preferences and the call outcome for the patient verified
    now. stated_before is the request as the turn began. Caller commits."""
    patient_id = session.identity.verified_patient_id
    if patient_id is None:
        return
    session_id, stamp, turn = session.conversation.session_id, _stamp(now), session.conversation.caller_turn
    confirmed = [t for t in session.scheduling.ledger if t.verified and t.patient_id == patient_id]
    directory = directory if directory is not None else ([] if is_postgres(conn) else SqliteEhr(connection=conn).practitioners())
    prefs = {**_booked([t for t in confirmed if t.turn == turn]),
             **_stated(directory, stated_before, session.scheduling.request)}
    conn.executemany(
        "INSERT INTO patient_preferences (patient_id, key, value, source_session, updated_at) VALUES (?, ?, ?, ?, ?) "
        "ON CONFLICT(patient_id, key) DO UPDATE SET value = excluded.value, "
        "source_session = excluded.source_session, updated_at = excluded.updated_at",
        [(patient_id, k, v, session_id, stamp) for k, v in prefs.items()],
    )
    conn.execute(
        "INSERT INTO patient_interactions (session_id, patient_id, outcome, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?) ON CONFLICT(session_id, patient_id) DO UPDATE SET "
        "outcome = excluded.outcome, updated_at = excluded.updated_at",
        (session_id, patient_id, _outcome(session, confirmed), stamp, stamp),
    )


def prune_expired(db_path: str | Path | None, now: datetime) -> None:
    """Delete memory past retention: sessions (with their turns and interaction links),
    preferences and escalation tickets (they hold caller details). Ticket numbering survives
    (AUTOINCREMENT). A failure is logged; expired rows are never shown either way."""
    cutoff = _cutoff(now)
    try:
        with closing(connect(db_path)) as conn:
            conn.execute("DELETE FROM patient_preferences WHERE updated_at < ?", (cutoff,))
            conn.execute("DELETE FROM patient_interactions WHERE updated_at < ?", (cutoff,))
            conn.execute("DELETE FROM sessions WHERE updated_at < ?", (cutoff,))  # cascades to turns
            conn.execute("DELETE FROM escalation_tickets WHERE created_at < ?", (cutoff,))
            conn.commit()
    except DB_ERRORS:
        logger.exception("Pruning expired memory failed")
