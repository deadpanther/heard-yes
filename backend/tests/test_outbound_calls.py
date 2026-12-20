"""Outbound calls: only a staff-approved, consented `phone.call` task dials; whoever answers hears the
business and the patient's first name only, and the agent learns why we called after verification."""

import asyncio

import pytest

from app.agent.identity import verify_patient
from app.core.checks import outbound_errors
from app.core.config import Settings, settings
from app.integrations.hub import ConnectorError, IntegrationHub
from app.voice import outbound, phone
from app.voice import receiver as voice
from app.workflows.models import Actor
from app.workflows.service import WorkflowService
from tests.helpers import make_session

STAFF = Actor(id="op", role="operator")
NUMBER = "+15550100101"
PURPOSE = "An earlier appointment with Doctor Okafor opened on Friday at 9 AM."


@pytest.fixture
def calls(monkeypatch):
    monkeypatch.setattr(settings, "phone_calls_enabled", True)
    monkeypatch.setattr(settings, "phone_outbound_trunk_id", "ST_outboundtest")
    placed = []
    monkeypatch.setattr(outbound, "ready", lambda: True)
    monkeypatch.setattr(outbound, "place_call", lambda *args: placed.append(args))
    return placed


def call_payload(consent=True):
    return {"connector_id": "phone.call", "recipient": NUMBER, "body": PURPOSE, "consent": consent}


def test_the_call_connector_is_off_until_configured():
    with pytest.raises(ConnectorError, match="unavailable"):
        IntegrationHub().dispatch("phone.call", call_payload(), "clinic:task-1:hash")


def test_a_call_needs_consent_a_patient_and_an_e164_number(calls):
    hub = IntegrationHub()
    with pytest.raises(ConnectorError, match="consent"):
        hub.dispatch("phone.call", call_payload(consent=False), "k1", patient_id="PAT-1001", task_id="TSK-1")
    with pytest.raises(ConnectorError, match="patient record"):
        hub.dispatch("phone.call", call_payload(), "k1")
    with pytest.raises(ConnectorError, match="E.164"):
        hub.dispatch("phone.call", {**call_payload(), "recipient": "555-0101"}, "k1", patient_id="PAT-1001", task_id="TSK-1")
    assert calls == []


def test_an_approved_call_task_places_one_call_for_its_patient(calls, db):
    service = WorkflowService(db, hub=IntegrationHub())
    task = service.submit(STAFF, "communication", call_payload(), patient_id="PAT-1001")
    task = service.execute(STAFF, task.id, service.decide(STAFF, task.id, task.revision).revision)
    assert task.status == "completed" and task.receipt["status"] == "accepted"
    assert "does not confirm it was answered" in task.receipt["summary"]
    (recipient, purpose, patient_id, task_id, _key), = calls
    assert (recipient, purpose, patient_id, task_id) == (NUMBER, PURPOSE, "PAT-1001", task.id)


def prepare_dial(db, monkeypatch, answered=True, cap=3, ehr=None):
    """LiveKit replaced and the dialer bound; returns (events, started receivers, hung-up rooms)."""
    from app.agent.session_store import SessionStore
    from app.ehr import ehr_from_settings
    events, started, hung_up = [], {}, []

    async def ensure_room(room, *, idle_timeout):
        assert idle_timeout > 0

    async def dial_room(room, identity, number, trunk, ringing, max_seconds):
        await asyncio.sleep(0.01)
        if not answered:
            raise TimeoutError("no answer")

    async def start(session_id, get_session, **call):
        started[session_id] = {**call, "session": get_session()}

    async def stop(session_id):
        started.pop(session_id, None)

    async def delete_room(room):
        hung_up.append(room)

    async def outcome(task_id, action, note):
        events.append((task_id, action))

    monkeypatch.setattr(outbound.rooms, "ensure_room", ensure_room)
    monkeypatch.setattr(outbound.rooms, "dial", dial_room)
    monkeypatch.setattr(outbound.rooms, "delete_room", delete_room)
    monkeypatch.setattr(voice, "start", start)
    monkeypatch.setattr(voice, "stop", stop)
    monkeypatch.setattr(voice, "running", lambda sid: sid in started)
    monkeypatch.setattr(outbound, "_outcome", outcome)
    monkeypatch.setattr(settings, "phone_max_concurrent_calls", cap)
    for state in (phone._calls, phone._connecting):
        state.clear()
    outbound.bind(None, SessionStore(db), ehr or ehr_from_settings(db_path=db), WorkflowService(db))
    return events, started, hung_up


def dial(db, monkeypatch, **kw):
    events, started, hung_up = prepare_dial(db, monkeypatch, **kw)
    asyncio.run(outbound._dial(NUMBER, PURPOSE, "PAT-1001", "TSK-1", "a" * 64))
    phone._calls.clear()
    return events, started, hung_up


def test_two_calls_at_once_cannot_both_pass_the_cap(db, monkeypatch, calls):
    events, started, _ = prepare_dial(db, monkeypatch, cap=1)

    async def both():
        await asyncio.gather(outbound._dial(NUMBER, PURPOSE, "PAT-1001", "TSK-1", "a" * 64),
                             outbound._dial(NUMBER, PURPOSE, "PAT-1001", "TSK-2", "b" * 64))
    asyncio.run(both())
    phone._calls.clear()
    assert sorted(action for _, action in events) == ["call_answered", "call_not_placed"] and len(started) == 1


def test_a_failure_before_dialing_is_recorded_and_frees_the_line(db, monkeypatch, calls):
    class BrokenEhr:
        def patient(self, patient_id):
            raise ConnectionError("EHR down")
    events, started, hung_up = dial(db, monkeypatch, ehr=BrokenEhr())
    assert events == [("TSK-1", "call_failed")] and started == {} and phone._connecting == set()


def test_an_answered_call_greets_with_the_first_name_only(db, monkeypatch, calls):
    events, started, _ = dial(db, monkeypatch)
    (call,) = started.values()
    assert call["room"].startswith("outbound-") and call["caller"] == outbound.CALLEE
    assert call["greeting"] == "Hello, this is Meridian Health calling for Maria. Is this Maria?"
    chat = call["session"]
    assert chat.session.conversation.caller_id == NUMBER and events == [("TSK-1", "call_answered")]
    assert PURPOSE not in " ".join(t.text for t in chat.session.conversation.transcript)


def test_an_unanswered_call_hangs_up_without_a_message(db, monkeypatch, calls):
    events, started, hung_up = dial(db, monkeypatch, answered=False)
    assert started == {} and len(hung_up) == 1 and events == [("TSK-1", "call_unanswered")]


def test_no_call_over_the_line_cap(db, monkeypatch, calls):
    events, started, _ = dial(db, monkeypatch, cap=0)
    assert started == {} and events == [("TSK-1", "call_not_placed")]


def test_the_agent_learns_why_we_called_only_after_verification(db):
    session, _, _ = make_session(db)
    conversation = session.session.conversation
    conversation.outbound_purpose, conversation.outbound_patient_id = PURPOSE, "PAT-1001"
    agent = session.agents["supervisor"]
    before = agent._context_note(session.session)
    assert PURPOSE not in before and "verify that you are speaking with them" in before
    verify_patient(session.session.identity, "David", "Thompson", "1965-11-02", db_path=db)  # someone else
    assert PURPOSE not in agent._context_note(session.session)
    verify_patient(session.session.identity, "Maria", "Gonzalez", "1978-03-14", db_path=db)
    assert PURPOSE in agent._context_note(session.session)


def test_our_callee_joining_is_not_taken_for_an_inbound_call():
    from livekit import api
    event = api.WebhookEvent(event="participant_joined", id="EV_out", room=api.Room(name="outbound-abc"),
                             participant=api.ParticipantInfo(identity=outbound.CALLEE, kind=api.ParticipantInfo.Kind.SIP))
    phone._seen.clear()

    class NoSessions:
        def create(self):
            raise AssertionError("an outbound room must not start an inbound session")
    asyncio.run(phone.handle(event, NoSessions()))


def test_outbound_settings_are_validated():
    assert any("PHONE_CALLS_ENABLED" in e for e in outbound_errors(Settings(phone_outbound_trunk_id="ST_abcdef12")))
    enabled = dict(phone_calls_enabled=True)
    assert any("ST_" in e for e in outbound_errors(Settings(**enabled, phone_outbound_trunk_id="trunk-1")))
    assert any("outbound-" in e for e in outbound_errors(Settings(**enabled, phone_outbound_trunk_id="ST_abcdef12",
                                                                  phone_room_prefix="out")))
    assert outbound_errors(Settings(**enabled, phone_outbound_trunk_id="ST_abcdef12")) == []


def test_slow_session_storage_does_not_block_the_loop_or_race_call_capacity(db, monkeypatch, calls):
    from threading import Event
    events, started, _ = prepare_dial(db, monkeypatch, cap=1)
    entered, release, created = Event(), Event(), Event()
    original = outbound._bound['sessions'].create
    def slow_create():
        entered.set()
        release.wait(timeout=2)
        result = original()
        created.set()
        return result
    monkeypatch.setattr(outbound._bound['sessions'], 'create', slow_create)
    async def exercise():
        first = asyncio.create_task(outbound._dial(NUMBER, PURPOSE, 'PAT-1001', 'TSK-1', 'a'*64))
        try:
            assert await asyncio.to_thread(entered.wait, 1)
            assert not created.is_set()  # the event loop runs while the database operation is still blocked
            await outbound._dial(NUMBER, PURPOSE, 'PAT-1001', 'TSK-2', 'b'*64)
        finally:
            release.set()
            await first
    asyncio.run(exercise())
    phone._calls.clear()
    assert sorted(action for _, action in events) == ['call_answered','call_not_placed'] and len(started) == 1


def test_shutdown_cancels_pending_dials_and_requests_hangup(db, monkeypatch, calls):
    events, started, hung_up = prepare_dial(db, monkeypatch)
    async def exercise():
        ringing = asyncio.Event()
        async def slow_dial(*args):
            ringing.set()
            await asyncio.Event().wait()
        monkeypatch.setattr(outbound.rooms, 'dial', slow_dial)
        pending = asyncio.create_task(outbound._dial(NUMBER, PURPOSE, 'PAT-1001', 'TSK-1', 'a'*64))
        await asyncio.wait_for(ringing.wait(), timeout=1)
        await outbound.stop_pending()
        assert pending.cancelled()
        assert phone.active_calls() == 0
        assert outbound._bound['closing'] is True
    asyncio.run(exercise())
    assert not started and hung_up and events == [('TSK-1','call_failed')]


def test_distinct_tasks_with_a_long_business_prefix_use_distinct_call_rooms(db, monkeypatch, calls):
    events, started, _ = prepare_dial(db, monkeypatch, cap=3)
    prefix = 'a-business-identifier-longer-than-the-original-room-prefix:'
    async def both():
        await asyncio.gather(outbound._dial(NUMBER, PURPOSE, 'PAT-1001', 'TSK-1', prefix+'task-a'),
                             outbound._dial(NUMBER, PURPOSE, 'PAT-1001', 'TSK-2', prefix+'task-b'))
    asyncio.run(both())
    phone._calls.clear()
    assert len({call['room'] for call in started.values()}) == 2
    assert all(action == 'call_answered' for _, action in events)
