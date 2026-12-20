"""Staff queue API: escalation tickets for staff to call back, behind a bearer token."""

from contextlib import closing
from datetime import datetime

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.agent.escalation import HumanEscalationQueue
from app.agent.state import Claims, SessionState
from app.core.checks import config_errors
from app.core.config import Settings, settings
from app.db.database import connect, init_db
from app.main import app

TOKEN = "s" * 40
AUTH = {"Authorization": f"Bearer {TOKEN}"}
client = TestClient(app)


@pytest.fixture
def queue(db, monkeypatch):
    """The app's queue writes to settings.database_path: point it at the test DB, staff API on."""
    monkeypatch.setattr(settings, "database_path", str(db))
    monkeypatch.setattr(settings, "staff_api_token", SecretStr(TOKEN))
    return HumanEscalationQueue(persist=True)


def _ticket(queue, session_id, reason, urgency, turns=()):
    state = SessionState.new(session_id)
    state.identity.claims = Claims(first_name="Maria", last_name="Gonzalez")
    if turns:
        with closing(connect()) as conn, conn:
            conn.execute("INSERT INTO sessions VALUES (?, '{}', '2026-11-05', '2026-11-05')", (session_id,))
            conn.executemany("INSERT INTO session_turns VALUES (?, ?, ?, ?, '2026-11-05')",
                             [(session_id, i, speaker, text) for i, (speaker, text) in enumerate(turns)])
    return queue.create_ticket(state, reason, urgency)["ticket_id"]


def test_off_without_token_and_401_without_the_right_one(queue, monkeypatch):
    assert client.get("/staff/tickets").status_code == 401
    assert client.get("/staff/tickets", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.get("/staff/tickets", headers={"Authorization": TOKEN}).status_code == 401  # no scheme
    assert client.get(f"/staff/tickets?token={TOKEN}").status_code == 401  # never from the URL
    monkeypatch.setattr(settings, "staff_api_token", None)
    assert client.get("/staff/tickets", headers=AUTH).status_code == 404


def test_queue_orders_open_by_urgency_then_age_and_is_not_cached(queue):
    routine = _ticket(queue, "a", "Billing question", "routine")
    emergency = _ticket(queue, "b", "Chest pain", "emergency")
    urgent = _ticket(queue, "c", "Out of medication", "urgent")
    response = client.get("/staff/tickets", headers=AUTH)
    assert response.headers["Cache-Control"] == "no-store"
    tickets = response.json()["tickets"]
    assert [t["ticket_id"] for t in tickets] == [emergency, urgent, routine]
    assert tickets[2] == {**tickets[2], "status": "open", "reason": "Billing question",
                          "caller": {"first_name": "Maria", "last_name": "Gonzalez"}, "resolved_at": None}


def test_late_priority_calls_are_not_hidden_by_the_loaded_queue_limit(queue):
    with closing(connect()) as conn, conn:
        conn.executemany("INSERT INTO escalation_tickets (session_id, reason, urgency, callback_eta, caller, created_at) "
                         "VALUES (?, 'Synthetic routine request', 'routine', 'soon', '{}', '2026-11-01T09:00:00')",
                         [(f'routine-{i}',) for i in range(200)])
    emergency = _ticket(queue, 'late-emergency', 'Synthetic emergency request', 'emergency')
    urgent = _ticket(queue, 'late-urgent', 'Synthetic urgent request', 'urgent')
    response = client.get('/staff/tickets', headers=AUTH)
    tickets = response.json()['tickets']
    assert len(tickets) == 200
    assert [t['ticket_id'] for t in tickets[:2]] == [emergency, urgent]


def test_all_status_view_keeps_open_calls_before_resolved_at_the_limit(queue):
    resolved = _ticket(queue, 'old', 'Synthetic resolved emergency', 'emergency')
    queue.resolve(resolved)
    opened = _ticket(queue, 'new', 'Synthetic open routine request', 'routine')
    assert [t['ticket_id'] for t in queue.queue('all', limit=1)] == [opened]


def test_detail_has_transcript_and_resolve_moves_it_out_of_the_open_queue(queue):
    ticket_id = _ticket(queue, "s1", "Wants a refill", "routine",
                        turns=[("supervisor", "How can I help?"), ("caller", "I need a refill.")])
    detail = client.get(f"/staff/tickets/{ticket_id.lower()}", headers=AUTH).json()
    assert "session_id" not in detail  # the caller's credential never reaches staff
    assert detail["transcript"] == [{"speaker": "supervisor", "text": "How can I help?"},
                                    {"speaker": "caller", "text": "I need a refill."}]

    resolved = client.post(f"/staff/tickets/{ticket_id}/resolve", headers=AUTH, json={"revision": 1}).json()
    assert resolved["status"] == "resolved" and resolved["resolved_at"]
    again = client.post(f"/staff/tickets/{ticket_id}/resolve", headers=AUTH, json={"revision": resolved["revision"]}).json()
    assert again["resolved_at"] == resolved["resolved_at"]  # resolving twice is harmless
    assert client.get("/staff/tickets", headers=AUTH).json()["tickets"] == []
    assert [t["ticket_id"] for t in client.get("/staff/tickets?status=resolved", headers=AUTH).json()["tickets"]] \
        == [ticket_id]


def test_unknown_or_unsaved_tickets_are_404(queue):
    _ticket(queue, "a", "x", "routine")
    for ticket_id in ("ESC-9999", "ESC-M0001", "nonsense"):
        assert client.get(f"/staff/tickets/{ticket_id}", headers=AUTH).status_code == 404
        assert client.post(f"/staff/tickets/{ticket_id}/resolve", headers=AUTH, json={"revision": 1}).status_code == 404


def test_only_failed_attempts_are_rate_limited(queue, monkeypatch):
    """Guessers can't lock out real staff, who share the proxy's IP."""
    monkeypatch.setattr(settings, "rate_limit_staff_per_minute", 2)
    staff = TestClient(app, client=("10.9.0.1", 1))
    guess = {"Authorization": "Bearer guess"}
    assert [staff.get("/staff/tickets", headers=guess).status_code for _ in range(3)] == [401, 401, 429]
    assert all(staff.get("/staff/tickets", headers=AUTH).status_code == 200 for _ in range(5))


def test_short_token_refused_at_startup():
    assert any("STAFF_API_TOKEN" in e for e in config_errors(Settings(staff_api_token="short")))
    assert not any("STAFF_API_TOKEN" in e for e in config_errors(Settings(staff_api_token=TOKEN)))
    assert not any("STAFF_API_TOKEN" in e for e in config_errors(Settings(staff_api_token="")))


def test_migration_adds_status_to_existing_tickets(tmp_path):
    path = tmp_path / "old.db"
    init_db(path)
    with closing(connect(path)) as conn, conn:  # a DB from before the staff queue
        conn.execute("DROP TABLE escalation_tickets")
        conn.execute("CREATE TABLE escalation_tickets (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL, "
                     "reason TEXT NOT NULL, urgency TEXT NOT NULL, callback_eta TEXT NOT NULL, caller TEXT NOT NULL, "
                     "verified_patient_id TEXT, requested_action TEXT, created_at TEXT NOT NULL)")
        conn.execute("INSERT INTO escalation_tickets (session_id, reason, urgency, callback_eta, caller, created_at) "
                     "VALUES ('s', 'old', 'routine', 'soon', '{}', ?)", (datetime.now().isoformat(),))
    init_db(path)
    queue = HumanEscalationQueue(path)
    assert [(t["reason"], t["status"]) for t in queue.queue()] == [("old", "open")]
    assert queue.resolve("ESC-0001")["status"] == "resolved"


def test_ticket_times_are_clinic_wall_clock(queue, monkeypatch):
    """Staff read naive clinic-local times; a server on UTC must not shift them."""
    from zoneinfo import ZoneInfo

    monkeypatch.setattr(settings, "clinic_timezone", "Pacific/Kiritimati")  # UTC+14: never the test host's zone
    ticket_id = _ticket(queue, "tz", "x", "routine")
    clinic = datetime.now(ZoneInfo("Pacific/Kiritimati")).replace(tzinfo=None)
    created = datetime.fromisoformat(queue.ticket(ticket_id)["created_at"])
    assert abs((created - clinic).total_seconds()) < 60
    resolved = datetime.fromisoformat(queue.resolve(ticket_id)["resolved_at"])
    assert abs((resolved - clinic).total_seconds()) < 60


def test_unsaved_tickets_still_reach_staff(queue, monkeypatch):
    """A ticket the DB refused (full disk, lock) is still listed, readable and resolvable."""
    monkeypatch.setattr(queue, "_insert", lambda ticket: None)
    ticket_id = _ticket(queue, "lost", "Chest pain", "emergency")
    assert ticket_id.startswith("ESC-M")
    assert [t["ticket_id"] for t in queue.queue()] == [ticket_id]
    assert queue.ticket(ticket_id)["reason"] == "Chest pain"
    assert queue.resolve(ticket_id)["status"] == "resolved"
    assert queue.queue() == [] and queue.queue("resolved")[0]["ticket_id"] == ticket_id
