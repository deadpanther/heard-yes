import sqlite3

from app.agent import escalation
from app.agent.escalation import HumanEscalationQueue
from app.agent.state import Claims, SessionState
from app.core.config import settings
from app.db.database import init_db


def _state(session_id="s1") -> SessionState:
    state = SessionState.new(session_id)
    state.identity.claims = Claims(first_name="Maria")
    return state


def test_in_memory_queues_number_from_one_each():
    for _ in range(2):
        queue = HumanEscalationQueue()
        assert queue.create_ticket(_state(), "help", "routine")["ticket_id"] == "ESC-0001"
        assert queue.create_ticket(_state(), "help", "urgent")["ticket_id"] == "ESC-0002"


def test_persisted_numbering_survives_restart_and_is_per_db(db, tmp_path):
    first = HumanEscalationQueue(db)
    assert first.create_ticket(_state("a"), "billing question", "routine") == {
        "ticket_id": "ESC-0001", "urgency": "routine", "callback_eta": "within 1 business day"}
    assert first.create_ticket(_state("b"), "chest pain", "emergency")["ticket_id"] == "ESC-0002"

    restarted = HumanEscalationQueue(db)  # new process, same DB
    assert restarted.create_ticket(_state("c"), "records", "urgent")["ticket_id"] == "ESC-0003"
    tickets = restarted.tickets
    assert [t["ticket_id"] for t in tickets] == ["ESC-0001", "ESC-0002", "ESC-0003"]
    assert tickets[1]["session_id"] == "b" and tickets[1]["reason"] == "chest pain"
    assert tickets[0]["caller"] == {"first_name": "Maria"}

    other = tmp_path / "other.db"
    init_db(other)
    assert HumanEscalationQueue(other).create_ticket(_state(), "x", "routine")["ticket_id"] == "ESC-0001"


def test_app_queue_writes_to_configured_db_at_call_time(db, monkeypatch):
    monkeypatch.setattr(settings, "database_path", str(db))
    ticket = escalation.human_queue.create_ticket(_state(), "help", "routine")
    assert ticket["ticket_id"] == "ESC-0001"
    assert escalation.human_queue.tickets[-1]["ticket_id"] == "ESC-0001"


def test_init_db_adds_the_table_to_an_older_db(db):
    with sqlite3.connect(db) as conn:
        conn.execute("DROP TABLE escalation_tickets")
    init_db(db)
    assert HumanEscalationQueue(db).create_ticket(_state(), "x", "routine")["ticket_id"] == "ESC-0001"


def test_db_failure_still_gives_the_caller_a_ticket(db, tmp_path, caplog):
    with sqlite3.connect(db) as conn:
        conn.execute("DROP TABLE escalation_tickets")  # stands in for a locked / full / broken DB
    queue = HumanEscalationQueue(db)
    ticket = queue.create_ticket(_state(), "Caller described possible emergency symptoms.", "emergency")
    assert ticket == {"ticket_id": "ESC-M0001", "urgency": "emergency", "callback_eta": "immediately"}
    assert "NOT SAVED" in caplog.text and "Maria" not in caplog.text


def test_emergency_in_a_persisted_session_lands_in_the_app_db(db, monkeypatch):
    """The production path: SessionStore's default ChatSession uses the app's queue."""
    from app.agent.llm.anthropic_model import AnthropicChatModel
    from app.agent.runtime import ChatSession
    from app.agent.session_store import SessionStore
    from tests.helpers import FakeClient, StubTriage

    monkeypatch.setattr(settings, "database_path", str(db))
    stub = StubTriage()
    factory = lambda name: stub if name == "triage" else AnthropicChatModel(
        "claude-opus-5-5", client=FakeClient([]), effort="low")
    store = SessionStore(db, make_session=lambda state: ChatSession(factory, db_path=db, state=state, persist=True))
    session = store.create()
    reply = session.send("I have crushing chest pain right now")  # rule triage: no model call
    assert "ESC-0001" in reply
    saved = HumanEscalationQueue(db).tickets
    assert [(t["ticket_id"], t["session_id"], t["urgency"]) for t in saved] == [
        ("ESC-0001", session.session_id, "emergency")]
