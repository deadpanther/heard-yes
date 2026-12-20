"""Run the real agent/tools against both EHR adapters. FHIR traffic crosses the HTTP client
and resource mapper; the app database is deliberately empty of mock EHR records in FHIR cases.
No LLM or vendor credentials are used.
"""

import sqlite3
from contextlib import closing
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path

import httpx
import pytest

from app.agent.escalation import HumanEscalationQueue
from app.agent.identity import verify_patient
from app.agent.llm.anthropic_model import AnthropicChatModel
from app.agent.orchestrator import SchedulingOrchestrator
from app.agent.persistence import load_session, persist_turn
from app.agent.runtime import ChatSession
from app.agent.state import SchedulingRequest, SessionState
from app.agent.tools.base import ToolError
from app.agent.verifier import verify_ledger
from app.db.database import SCHEMA, bind_ehr_source, connect, init_db
from app.db.seed import seed
from app.ehr import EhrPort
from app.ehr.fhir.adapter import FhirEhr, allocate_app_id
from app.ehr.fhir.client import FhirClient
from app.ehr.sqlite import SqliteEhr
from tests.fhir_fake import BASE, ID_SYSTEM, FakeFhir, outcome
from tests.helpers import FakeClient, StubTriage, caller_says, response, text, tool_use, triaged

MARIA = ("Maria", "Gonzalez", "1978-03-14")


@dataclass
class Clinic:
    path: Path
    ehr: EhrPort
    state: SessionState
    orchestrator: SchedulingOrchestrator
    doc: str
    now: datetime
    fake: FakeFhir | None = None

    def slot(self):
        return datetime.fromisoformat(self.orchestrator.next_available(doc_id=self.doc, limit=1)[0]["start_time"])

    def confirm(self):
        caller_says(self.state, "yes", confirmation="yes")
        return self.orchestrator.confirm()


def make_clinic(path: Path, is_fhir: bool) -> Clinic:
    now = datetime.now().replace(second=0, microsecond=0)
    init_db(path, seed_mock=not is_fhir)
    fake = FakeFhir(now) if is_fhir else None
    ehr = (FhirEhr(FhirClient(BASE, http=httpx.Client(transport=fake.transport())), ID_SYSTEM,
                   allocate=lambda: allocate_app_id(path)) if is_fhir else SqliteEhr(path, lambda: now))
    state = SessionState.new("integration-session")
    verify_patient(state.identity, *MARIA, ehr=ehr)
    orchestrator = SchedulingOrchestrator(state.scheduling, state.identity, state.conversation, path,
                                          lambda: now, ehr=ehr)
    return Clinic(path, ehr, state, orchestrator, "role1" if is_fhir else "DOC-002", now, fake)


@pytest.fixture(params=["sqlite", "fhir"])
def clinic(request, tmp_path):
    c = make_clinic(tmp_path / "app.db", request.param == "fhir")
    yield c
    c.ehr.close()


@pytest.fixture
def fhir_clinic(tmp_path):
    c = make_clinic(tmp_path / "app.db", True)
    yield c
    c.ehr.close()


def test_booking_move_and_cancel_are_verified_in_the_selected_ehr(clinic):
    c = clinic
    first = c.slot()
    c.orchestrator.prepare_booking(c.doc, first, "checkup")
    with pytest.raises(ToolError, match="hasn't heard"):
        c.orchestrator.confirm()
    booked = c.confirm()
    assert verify_ledger(c.state.scheduling, ehr=c.ehr) == []
    assert c.state.scheduling.ledger[-1].verified is True
    assert any(a["app_id"] == booked["app_id"] for a in c.orchestrator.list_appointments())

    c.orchestrator.prepare_reschedule(booked["app_id"], c.slot())
    moved = c.confirm()
    assert moved["app_id"] != booked["app_id"]
    assert verify_ledger(c.state.scheduling, ehr=c.ehr) == []
    assert c.ehr.appointment(booked["app_id"]).status == "cancelled"
    c.orchestrator.prepare_cancellation(moved["app_id"])
    c.confirm()
    assert verify_ledger(c.state.scheduling, ehr=c.ehr) == []
    assert c.ehr.appointment(moved["app_id"]).status == "cancelled"
    with closing(connect(c.path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM slot_holds").fetchone()[0] == 0
        if c.fake:
            assert conn.execute("SELECT COUNT(*) FROM appointments").fetchone()[0] == 0
            assert conn.execute("SELECT COUNT(*) FROM patients").fetchone()[0] == 0


def test_pending_hold_and_patient_memory_survive_a_restart(clinic):
    c = clinic
    c.orchestrator.search_doctors(name=c.ehr.practitioner(c.doc).name)
    c.orchestrator.prepare_booking(c.doc, c.slot(), "checkup")
    assert persist_turn(c.path, c.state, 0, SchedulingRequest(), c.now, ehr=c.ehr) == 0
    restored = load_session(c.path, c.state.conversation.session_id, now=c.now)
    assert restored is not None and restored.scheduling.pending == c.state.scheduling.pending
    c.state = restored
    c.orchestrator = SchedulingOrchestrator(restored.scheduling, restored.identity, restored.conversation,
                                            c.path, lambda: c.now, ehr=c.ehr)
    done = c.confirm()
    assert verify_ledger(c.state.scheduling, ehr=c.ehr) == []
    persist_turn(c.path, c.state, 0, SchedulingRequest(), c.now, ehr=c.ehr)
    with closing(connect(c.path)) as conn:
        assert conn.execute("SELECT patient_id FROM patient_interactions").fetchone()[0] == c.state.identity.verified_patient_id
        assert conn.execute("SELECT value FROM patient_preferences WHERE key='preferred_doctor'").fetchone()[0] == c.doc
    assert c.ehr.appointment(done["app_id"]).status == "booked"


def test_a_different_patient_cannot_confirm_another_patients_change(clinic):
    c = clinic
    c.orchestrator.prepare_booking(c.doc, c.slot(), "checkup")
    booked = c.confirm()
    c.orchestrator.prepare_cancellation(booked["app_id"])
    c.state.identity.verified_patient_id = "someone-else"
    with pytest.raises(ToolError, match="different patient"):
        c.confirm()
    assert c.ehr.appointment(booked["app_id"]).status == "booked"


def test_an_appointment_changed_since_read_back_is_not_cancelled(clinic):
    c = clinic
    c.orchestrator.prepare_booking(c.doc, c.slot(), "checkup")
    booked = c.confirm()
    c.orchestrator.prepare_cancellation(booked["app_id"])
    pending = c.state.scheduling.pending
    c.state.scheduling.pending = replace(pending, original_location="a different location")
    with pytest.raises(ToolError, match="changed after"):
        c.confirm()
    assert c.ehr.appointment(booked["app_id"]).status == "booked"


def test_verifier_rejects_a_wrong_location(clinic):
    c = clinic
    c.orchestrator.prepare_booking(c.doc, c.slot(), "checkup")
    c.confirm()
    txn = c.state.scheduling.ledger[-1]
    c.state.scheduling.ledger = [replace(txn, location="wrong location")]
    assert verify_ledger(c.state.scheduling, ehr=c.ehr)
    assert c.state.scheduling.ledger[-1].verified is False


def test_fhir_unknown_directory_data_stays_unknown(fhir_clinic):
    c = fhir_clinic
    doctor = c.orchestrator.search_doctors(name="Chen", insurance="Aetna")[0]
    assert doctor["accepted_insurance"] is None and doctor["takes_patient_insurance"] is None
    assert doctor["insurance_match_unknown"] is True and doctor["weekly_hours"] is None
    assert c.orchestrator.availability("role2", c.now.date())["works_this_day"] is None
    assert c.orchestrator.search_doctors(name="Novak")[0]["accepting_new_patients"] is None


def test_active_local_hold_does_not_override_a_slot_taken_in_the_ehr(fhir_clinic):
    c = fhir_clinic
    fake = c.fake
    c.orchestrator.prepare_booking(c.doc, c.slot(), "checkup")
    slot_id = c.state.scheduling.pending.slot_id
    fake.store["Slot"][slot_id]["status"] = "busy"
    with pytest.raises(ToolError, match="taken or changed"):
        c.confirm()
    assert c.state.scheduling.ledger == [] and c.state.scheduling.pending is None
    assert not any(r.method == "POST" and r.url.path.endswith("/Appointment") for r in fake.requests)
    with closing(connect(c.path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM slot_holds").fetchone()[0] == 0


def test_agent_turns_use_fhir_for_auto_verification_and_real_tools(fhir_clinic):
    c = fhir_clinic
    fake = c.fake
    start = c.slot().isoformat(timespec="minutes")
    client = FakeClient([
        response(tool_use("prepare", "prepare_booking", doc_id=c.doc, start_time=start, reason="checkup")),
        response(text("Please confirm the appointment.")),
        response(tool_use("confirm", "confirm_pending_action")),
        response(text(f"You're booked with Doctor Sarah Chen on {start} at Downtown Medical Center. "
                      "Your appointment ID is APT-00001.")),
    ])
    triage = StubTriage([
        triaged(first_name="Maria", last_name="Gonzalez", dob="1978-03-14"),
        triaged(confirms_pending="yes"),
    ])
    factory = lambda name: triage if name == "triage" else AnthropicChatModel("claude-opus-5-5", client=client)
    session = ChatSession(factory, c.path, HumanEscalationQueue(), lambda: c.now, persist=True, ehr=c.ehr)
    first = session.send("I'm Maria Gonzalez, born March 14, 1978. Please book the first appointment.")
    assert "Shall I book it?" in first and session.session.identity.verified_patient_id == "pat1"
    reply = session.send("Yes, book it.")
    assert "You're booked" in reply and "APT-00001" in reply
    assert session.session.scheduling.ledger[-1].verified is True
    saved = load_session(c.path, session.session_id, now=c.now)
    assert saved is not None and saved.scheduling.ledger[-1].verified is True
    search = [r for r in fake.requests if r.url.path.endswith("/Patient/_search")]
    assert search and all(r.method == "POST" and "Maria" not in str(r.url) for r in search)
    assert any(r.method == "POST" and r.url.path.endswith("/Appointment") for r in fake.requests)


def test_fhir_identity_outage_does_not_count_as_a_wrong_dob(fhir_clinic):
    c = fhir_clinic
    fake = c.fake
    fake.fail_next = [outcome(503, "exception"), outcome(503, "exception")]
    client = FakeClient([])
    triage = StubTriage([triaged(first_name="Maria", last_name="Gonzalez", dob="1978-03-14")])
    factory = lambda name: triage if name == "triage" else AnthropicChatModel("claude-opus-5-5", client=client)
    session = ChatSession(factory, c.path, clock=lambda: c.now, ehr=c.ehr)
    reply = session.send("I'm Maria Gonzalez, born March 14, 1978.")
    assert "trouble reaching" in reply and session.session.identity.failed_verifications == 0
    assert session.session.identity.verified_patient_id is None


def test_unreachable_fhir_during_verification_prevents_a_success_claim(fhir_clinic):
    c = fhir_clinic
    fake = c.fake
    c.orchestrator.prepare_booking(c.doc, c.slot(), "checkup")
    c.confirm()
    fake.fail_next = [outcome(503, "exception"), outcome(503, "exception")]
    assert verify_ledger(c.state.scheduling, ehr=c.ehr)
    assert c.state.scheduling.ledger[-1].verified is False


def test_database_binding_rejects_switching_ehr_sources(tmp_path):
    path = tmp_path / "app.db"
    init_db(path, seed_mock=False)
    source = f"fhir|{BASE}|{ID_SYSTEM}"
    bind_ehr_source(source, path)
    bind_ehr_source(source, path)
    with pytest.raises(RuntimeError, match="another EHR source"):
        bind_ehr_source("sqlite", path)
    with pytest.raises(RuntimeError, match="another EHR source"):
        bind_ehr_source(source + "different", path)
    with closing(connect(path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM doctors").fetchone()[0] == 0


def test_existing_unbound_mock_sessions_are_not_restored_as_fhir(db):
    state = SessionState.new("old-mock-session")
    persist_turn(db, state, 0, None, datetime.now())
    with pytest.raises(RuntimeError, match="separate database for FHIR"):
        bind_ehr_source(f"fhir|{BASE}|{ID_SYSTEM}", db)
    bind_ehr_source("sqlite", db)


def test_migration_preserves_app_data_and_session_foreign_keys(tmp_path):
    path = tmp_path / "legacy.db"
    legacy = SCHEMA.replace("doc_id     TEXT NOT NULL,\n    start_time", "doc_id     TEXT NOT NULL REFERENCES doctors(doc_id),\n    start_time")
    legacy = legacy.replace("patient_id     TEXT NOT NULL,", "patient_id     TEXT NOT NULL REFERENCES patients(patient_id),")
    legacy = legacy.replace("patient_id TEXT NOT NULL,\n    outcome", "patient_id TEXT NOT NULL REFERENCES patients(patient_id),\n    outcome")
    with closing(connect(path)) as conn:
        conn.executescript(legacy)
        seed(conn)
        conn.execute("INSERT INTO sessions VALUES ('s', '{}', '2026-01-01', '2026-01-01')")
        conn.execute("INSERT INTO slot_holds VALUES ('h', 's', 'DOC-002', '2027-01-01T09:00', '2027-01-01T09:20', 'Clinic', '2027-01-01T08:00')")
        conn.execute("INSERT INTO patient_preferences VALUES ('PAT-1001', 'language', 'English', 's', '2026-01-01')")
        conn.execute("INSERT INTO patient_interactions VALUES ('s', 'PAT-1001', 'no changes', '2026-01-01', '2026-01-01')")
        conn.commit()
        before = {t: [tuple(r) for r in conn.execute(f"SELECT * FROM {t}")] for t in
                  ("slot_holds", "patient_preferences", "patient_interactions")}
        assert all(conn.execute(f"PRAGMA foreign_key_list({t})").fetchall() for t in before)
    init_db(path)
    init_db(path)  # repeatable after a restart
    with closing(connect(path)) as conn:
        assert before == {t: [tuple(r) for r in conn.execute(f"SELECT * FROM {t}")] for t in before}
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        assert [r["table"] for r in conn.execute("PRAGMA foreign_key_list(patient_interactions)")] == ["sessions"]
        conn.execute("UPDATE slot_holds SET doc_id = 'fhir-role-id'")
        conn.execute("UPDATE patient_preferences SET patient_id = 'fhir-patient-id'")
        conn.execute("DELETE FROM sessions WHERE session_id='s'")
        assert conn.execute("SELECT COUNT(*) FROM patient_interactions").fetchone()[0] == 0
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO slot_holds SELECT 'duplicate', session_id, doc_id, start_time, end_time, location, expires_at FROM slot_holds")


@pytest.mark.parametrize("during_correction", [False, True])
def test_uncertain_fhir_write_is_escalated_and_never_retried_blindly(fhir_clinic, during_correction):
    c = fhir_clinic
    start = c.slot().isoformat(timespec="minutes")
    handle = c.fake.handle

    def lose_create_responses(request):
        result = handle(request)
        if request.method == "POST" and request.url.path.endswith("/Appointment"):
            return outcome(503, "exception")  # server committed; both response attempts are lost
        return result

    c.fake.handle = lose_create_responses
    client = FakeClient([
        response(tool_use("prepare", "prepare_booking", doc_id=c.doc, start_time=start)),
        response(text("Please confirm.")),
        *([response(text("You're booked!"))] if during_correction else []),
        response(tool_use("confirm", "confirm_pending_action")),
        response(text("Nothing has changed.")),  # code must replace this unsupported claim
    ])
    triage = StubTriage([
        triaged(first_name="Maria", last_name="Gonzalez", dob="1978-03-14"),
        triaged(confirms_pending="yes"),
    ])
    queue = HumanEscalationQueue(c.path)
    factory = lambda name: triage if name == "triage" else AnthropicChatModel("claude-opus-5-5", client=client)
    session = ChatSession(factory, c.path, queue, lambda: c.now, persist=True, ehr=c.ehr)
    session.send("I'm Maria Gonzalez, born March 14, 1978. Book it please.")
    reply = session.send("Yes, book it.")
    assert "may have gone through" in reply and "Nothing has changed" not in reply
    assert session.session.scheduling.ehr_change_uncertain is True
    assert len(queue.tickets) == 1 and queue.tickets[0]["requested_action"]
    assert len([a for a in c.fake.store["Appointment"].values() if a["status"] == "booked"]) == 1
    with pytest.raises(ToolError, match="uncertain result"):
        session.orchestrator.confirm()
    restored = load_session(c.path, session.session_id, now=c.now)
    assert restored.scheduling.ehr_change_uncertain is True


def test_fhir_factory_uses_the_selected_backend_and_app_database(tmp_path):
    from app.core.config import Settings
    from app.ehr import ehr_from_settings

    path = tmp_path / "configured.db"
    init_db(path, seed_mock=False)
    config = Settings(ehr_backend="fhir", fhir_base_url=BASE, database_path=str(tmp_path / "wrong.db"),
                      fhir_client_id=None, fhir_private_key_path=None, fhir_key_id=None)
    ehr = ehr_from_settings(config, db_path=path)
    try:
        assert isinstance(ehr, FhirEhr)
        assert ehr.allocate() == "APT-00001"
        assert ehr.allocate() == "APT-00002"
        assert not (tmp_path / "wrong.db").exists()
    finally:
        ehr.close()


def test_api_lifespan_shares_and_closes_the_configured_ehr(fhir_clinic, monkeypatch):
    from fastapi.testclient import TestClient

    from app import main
    from app.agent import session_store
    from app.api.routes import chat
    from app.core.config import settings

    c = fhir_clinic
    monkeypatch.setattr(settings, "database_path", str(c.path))
    monkeypatch.setattr(settings, "ehr_backend", "fhir")
    monkeypatch.setattr(settings, "fhir_base_url", BASE)
    monkeypatch.setattr(settings, "fhir_client_id", None)
    monkeypatch.setattr(settings, "fhir_private_key_path", None)
    monkeypatch.setattr(settings, "fhir_key_id", None)
    monkeypatch.delenv("WEB_CONCURRENCY", raising=False)
    monkeypatch.setattr("sys.argv", ["uvicorn", "app.main:app"])
    monkeypatch.setattr(main, "ehr_from_settings", lambda: c.ehr)
    factory = lambda name: StubTriage() if name == "triage" else AnthropicChatModel("claude-opus-5-5", client=FakeClient([]))
    monkeypatch.setattr(session_store, "ChatSession", lambda **kw: ChatSession(model_factory=factory, **kw))
    with TestClient(main.app) as api:
        ids = [api.post("/chat/sessions").json()["session_id"] for _ in range(2)]
        sessions = [chat._sessions[i] for i in ids]
        assert all(s.ehr is c.ehr and s.orchestrator.ehr is c.ehr for s in sessions)
        chat._sessions._cache.clear()
        chat._sessions._live.clear()
        assert chat._sessions[ids[0]].ehr is c.ehr
        assert api.get("/health").status_code == 200
    assert c.ehr.client.http.is_closed


def test_growing_appointment_counter_does_not_bypass_unknown_id_checks():
    from app.agent.state import SchedulingState
    from app.agent.verifier import check_reply

    assert any("which no tool returned" in p for p in check_reply(
        "Your reference is APT-100000.", SchedulingState(), 1))


def test_unknown_backend_never_falls_back_to_mock_records():
    from app.core.config import Settings
    from app.ehr import ehr_from_settings

    with pytest.raises(ValueError, match="EHR_BACKEND"):
        ehr_from_settings(Settings(ehr_backend="typo"))
