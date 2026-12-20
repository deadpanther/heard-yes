"""Short-term memory on disk: the typed session states, saved write-through every turn.

What is saved is the existing state, not a copy: ConversationState, IdentityState and
SchedulingState as one JSON blob (sessions.state), and the transcript as append-only rows
(session_turns). Not saved, by design:
- agent LLM histories: provider-specific (Anthropic thinking blocks are bound to the model).
  A restored session starts fresh agents at cursor 0, so each one's next turn gets the whole
  transcript as catch-up (see Agent.respond / _format_turns);
- PatientMemory: a view of the patient_* tables, reloaded after verification.
Slot holds already live in the DB (slot_holds) with an expiry; a restored PendingAction whose
hold expired is re-checked by SchedulingOrchestrator.confirm.
"""

import logging
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

from app.agent.memory import record_memory
from app.agent.state import SchedulingRequest, SessionState, Turn
from app.core.clock import clinic_now
from app.db.backend import Connection, DB_ERRORS
from app.db.database import connect
from app.ehr import EhrError, EhrPort

logger = logging.getLogger(__name__)

_STATE = TypeAdapter(SessionState)
_NOT_SAVED = {"memory": True, "conversation": {"transcript": True}}


def dump_state(state: SessionState) -> str:
    return _STATE.dump_json(state, exclude=_NOT_SAVED).decode()


def load_state(blob: str, turns: list[Turn]) -> SessionState:
    state = _STATE.validate_json(blob)  # fields added later fall back to their defaults
    state.conversation.transcript = list(turns)
    return state


def save_session(conn: Connection, state: SessionState, saved_turns: int, now: datetime) -> int:
    """Upsert the state and append turns[saved_turns:] (idempotent by seq). Caller commits.
    Returns the number of turns now stored."""
    session_id, stamp = state.conversation.session_id, now.isoformat(timespec="seconds")
    conn.execute(
        "INSERT INTO sessions (session_id, state, created_at, updated_at) VALUES (?, ?, ?, ?) "
        "ON CONFLICT(session_id) DO UPDATE SET state = excluded.state, updated_at = excluded.updated_at",
        (session_id, dump_state(state), stamp, stamp),
    )
    transcript = state.conversation.transcript
    conn.executemany(
        "INSERT INTO session_turns (session_id, seq, speaker, text, created_at) VALUES (?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
        [(session_id, seq, t.speaker, t.text, stamp) for seq, t in enumerate(transcript) if seq >= saved_turns],
    )
    return len(transcript)


def persist_turn(db_path: str | Path | None, state: SessionState, saved_turns: int,
                 stated_before: SchedulingRequest | None, now: datetime, *, ehr: EhrPort | None = None, required: bool = False) -> int:
    """Write-through after greet/send: state, new turns and, after a caller turn (stated_before
    = the request as it began), the verified patient's long-term memory, in one transaction.
    On a DB error the call goes on from memory; logged, and the next turn retries the turns."""
    try:
        directory = None
        if ehr is not None and stated_before is not None and state.identity.verified_patient_id:
            try:
                directory = ehr.practitioners()
            except EhrError:
                directory = []  # still persist the session and outcome when directory lookup fails
        with closing(connect(db_path)) as conn:
            stored = save_session(conn, state, saved_turns, now)
            if stated_before is not None:
                record_memory(conn, state, stated_before, now, directory)
            conn.commit()
        return stored
    except DB_ERRORS:
        if required:
            raise
        logger.exception("Could not save session %s", state.conversation.session_id[:8])  # ID is a bearer token
        return saved_turns


def load_session(db_path: str | Path | None, session_id: str, verified_for: timedelta | None = None,
                 now: datetime | None = None) -> SessionState | None:
    """The saved session, or None if unknown or unreadable (logged: the caller starts a new one).
    verified_for: a session idle longer than this comes back unverified. The session id is a bearer
    token, so a leaked one must not act as the verified patient indefinitely."""
    try:
        with closing(connect(db_path)) as conn:
            row = conn.execute("SELECT state, updated_at FROM sessions WHERE session_id = ?",
                               (session_id,)).fetchone()
            if row is None:
                return None
            turns = [Turn(r["speaker"], r["text"]) for r in conn.execute(
                "SELECT speaker, text FROM session_turns WHERE session_id = ? ORDER BY seq", (session_id,))]
        state = load_state(row["state"], turns)
        idle = (now or clinic_now()) - datetime.fromisoformat(row["updated_at"])
        if verified_for is not None and idle > verified_for:
            state.identity.verified_patient_id = None  # re-verify: name and date of birth again
        return state
    except (*DB_ERRORS, ValidationError, ValueError):
        logger.exception("Could not restore session %s", session_id[:8])
        return None
