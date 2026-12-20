"""Application contracts on a real disposable Postgres schema; no provider or model calls."""
import os
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit
from uuid import uuid4

import psycopg
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict
from pydantic import SecretStr
import pytest

from app.agent.escalation import HumanEscalationQueue
from app.agent.persistence import load_session, persist_turn
from app.agent.state import SessionState, Turn
from app.core.config import settings
from app.db.backend import INTEGRITY_ERRORS, begin_write, is_postgres, table_columns
from app.db.database import bind_ehr_source, connect, init_db, write_error
from app.ehr.sqlite import SqliteEhr
from app.workflows.auth import StaffIdentityStore
from app.workflows.bootstrap import bind_clinic
from app.workflows.models import Actor, WorkflowError
from app.workflows.service import WorkflowService
from app.workflows.sms_consent import SmsConsent
from app.workflows.waitlist import WaitlistSweep

pytestmark = pytest.mark.skipif(not os.environ.get('TEST_POSTGRES_DSN'), reason='Run scripts/check_postgres.py for a disposable Postgres server')


@pytest.fixture
def pg(tmp_path, monkeypatch, request):
    dsn = os.environ['TEST_POSTGRES_DSN']
    admin_dsn = os.environ.get('TEST_POSTGRES_ADMIN_DSN', dsn)
    schema = 'test_' + uuid4().hex
    with psycopg.connect(admin_dsn, autocommit=True) as admin:
        admin.execute(sql.SQL('CREATE SCHEMA {} AUTHORIZATION {}').format(
            sql.Identifier(schema), sql.Identifier(conninfo_to_dict(dsn)['user'])))
    parts = urlsplit(dsn)
    scoped = urlunsplit(parts._replace(query=urlencode([*parse_qsl(parts.query), ('options', '-c search_path='+schema)], quote_via=quote)))
    monkeypatch.setattr(settings, 'database_url', SecretStr(scoped))
    monkeypatch.setattr(settings, 'database_path', str(tmp_path / 'ehr.db'))
    monkeypatch.setattr(settings, 'clinic_id', 'default')
    monkeypatch.setattr(settings, 'clinic_timezone', 'UTC')
    monkeypatch.setattr(settings, 'ehr_backend', 'sqlite')
    monkeypatch.setattr(settings, 'phone_calls_enabled', False)
    monkeypatch.setattr(settings, 'phone_outbound_trunk_id', None)
    monkeypatch.setattr(settings, 'phone_transfer_to', None)
    monkeypatch.setattr(settings, 'automation_enabled', False)
    profile = getattr(request, 'param', 'clinic')
    monkeypatch.setattr(settings, 'business_profile', profile)
    init_db(seed_mock=False)
    init_db(settings.database_path)
    bind_ehr_source('sqlite' if profile == 'clinic' else 'sqlite|'+profile)
    bind_clinic('default')
    try:
        yield scoped
    finally:
        with psycopg.connect(admin_dsn, autocommit=True) as admin:
            admin.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(schema)))


class Hub:
    def __init__(self):
        self.calls = []

    def dispatch(self, connector, payload, key, **kwargs):
        self.calls.append((connector, payload, key))
        return {'provider': 'sandbox', 'external_id': 'offline-1', 'status': 'sandboxed', 'summary': 'No message sent.'}


def test_postgres_agent_configuration_serializes_admin_saves_and_keeps_audit(pg, monkeypatch):
    from app.agent.configuration import AgentConfigStore
    from app.agent.business_setup import default_business
    monkeypatch.setattr(settings, 'agent_model', 'openai:gpt-5.4-mini')
    monkeypatch.setattr(settings, 'openai_api_key', SecretStr('synthetic-key'))
    actor, _ = StaffIdentityStore().create_user('config-admin', 'admin')
    store = AgentConfigStore()
    business = default_business(settings.business_profile).model_copy(update={'name': 'Synthetic business setup'})
    value = store.capture().configuration.model_copy(update={'workspace': business, 'blocked_connectors': ('smtp.email',)})
    def save(_):
        try:
            return store.save(actor, base_revision=0, configuration=value)['revision']
        except WorkflowError as error:
            return error.status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(save, range(2))) == [1, 409]
    view = store.view(actor)
    assert view['revision'] == 1 and len(view['history']) == 1
    assert view['history'][0]['saved_by'] == actor.id
    assert view['configuration']['workspace']['name'] == business.name
    assert store.capture().configuration.blocked_connectors == ('smtp.email',)
    with closing(connect()) as conn:
        assert conn.execute('SELECT COUNT(*) FROM agent_config_revisions').fetchone()[0] == 1


def task(service, actor, connector='sandbox.message'):
    return service.submit(actor, 'communication', {'connector_id': connector, 'recipient': '+15550100101',
                                                 'body': 'Synthetic approved communication', 'consent': True}, patient_id='PAT-1001')


def test_postgres_readiness_and_local_ehr_are_distinct_and_idempotent(pg):
    init_db(seed_mock=False)
    assert write_error() is None
    with closing(connect()) as conn:
        assert is_postgres(conn) and not table_columns(conn, 'doctors')
        assert conn.execute('SELECT rolsuper FROM pg_roles WHERE rolname=current_user').fetchone()[0] is False
        assert not table_columns(conn, '_write_probe')
        row = conn.execute("SELECT '?' AS literal, ? AS value, '50%' AS pct", ('bound value',)).fetchone()
        assert tuple(row) == ('?', 'bound value', '50%')
    with SqliteEhr()._db() as conn:
        assert isinstance(conn, sqlite3.Connection)
    assert len(SqliteEhr().practitioners()) > 0


def test_postgres_runtime_ownership_and_durable_rate_limits(pg):
    from app.api.shared_limits import SharedTokenBuckets
    from app.core.runtime_owner import RuntimeOwner, current, recover
    first, second = RuntimeOwner(), RuntimeOwner()
    first.acquire()
    with pytest.raises(RuntimeError, match='Another runtime'):
        second.acquire()
    assert not recover(second.owner)
    assert current()['owner'] == first.owner
    assert first.release()
    second.acquire()
    assert not first.release() and second.release()
    def take(_):
        return SharedTokenBuckets(namespace='default').take(['ip:a', 'session:opaque'], 1)
    with ThreadPoolExecutor(2) as pool:
        assert sum(wait == 0 for wait in pool.map(take, range(2))) == 1
    assert SharedTokenBuckets(namespace='default').take(['session:opaque'], 1) > 0
    assert SharedTokenBuckets(namespace='other').take(['session:opaque'], 1) == 0
    with closing(connect()) as conn, conn:
        conn.execute('UPDATE rate_limit_buckets SET updated_at=updated_at-61')
    assert SharedTokenBuckets(namespace='default').take(['ip:a'], 1) == 0


def test_postgres_voice_and_text_share_budget_and_storage_failure_refuses_voice_turn(pg, monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from app.api.rate_limit import buckets
    from app.voice.bridge import VoiceBridge
    from app.voice.timing import TurnTiming
    monkeypatch.setattr(settings, 'rate_limit_messages_per_minute', 2)
    state = SessionState.new('pg-voice-budget')
    calls, errors = [], []
    chat = SimpleNamespace(session=state, session_id=state.conversation.session_id,
        last_turn_timing={}, send=lambda text, **kwargs: (calls.append(text), 'Hello.')[1])
    async def publish(topic, payload):
        errors.append((topic, payload))
    async def exercise():
        bridge = VoiceBridge(lambda: chat, publish)
        assert await bridge._turn('first', TurnTiming(1, {})) == 'unavailable'  # no speaker configured
        assert buckets.take(['messages:session:pg-voice-budget'], 2) == 0
        assert await bridge._turn('limited', TurnTiming(2, {})) == 'rate_limited'
        with closing(connect()) as conn, conn:
            conn.execute('DROP TABLE rate_limit_buckets')  # isolated schema only: prove a real driver failure
        assert await bridge._turn('failed storage', TurnTiming(3, {})) == 'budget_unavailable'
        assert calls == ['first']
    asyncio.run(exercise())
    assert 'UndefinedTable' not in str(errors) and 'rate_limit_buckets' not in str(errors)


def test_postgres_transactions_commit_rollback_and_serialize_competing_dispatch(pg):
    hub = Hub()
    service = WorkflowService(hub=hub)
    actor = Actor(id='op', role='operator')
    current = task(service, actor)
    approved = service.decide(actor, current.id, current.revision)
    def execute(_):
        try:
            return service.execute(actor, current.id, approved.revision).status
        except WorkflowError:
            return 'refused'
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(execute, range(2)))
    assert sorted(results) == ['completed', 'refused'] and len(hub.calls) == 1
    with pytest.raises(RuntimeError):
        with closing(connect()) as conn, conn:
            begin_write(conn)
            conn.execute("UPDATE workflow_tasks SET status='cancelled' WHERE id=?", (current.id,))
            raise RuntimeError('rollback this change')
    assert service.get(actor, current.id).status == 'completed'


def test_postgres_restart_revisions_sms_suppression_and_receipt_json(pg):
    hub = Hub()
    actor = Actor(id='op', role='operator')
    service = WorkflowService(hub=hub)
    current = task(service, actor, 'twilio.sms')
    approved = service.decide(actor, current.id, current.revision)
    SmsConsent(service).receive('SM'+'a'*32, '+15550100101', 'STOP')
    restored = WorkflowService(hub=hub)
    with pytest.raises(WorkflowError, match='suppressed'):
        restored.execute(actor, current.id, approved.revision)
    assert not hub.calls
    second = task(service, actor)
    approved = service.decide(actor, second.id, second.revision)
    revised = service.revise(actor, second.id, approved.revision, {**second.payload, 'body': 'Changed'})
    assert revised.approval is None
    revised = service.revise(actor, second.id, revised.revision, {**revised.payload, 'consent': True})
    approved = service.decide(actor, second.id, revised.revision)
    service.execute(actor, second.id, approved.revision)
    # JSON receipt lookups and replay deduplication must use the real Postgres dialect.
    assert service.record_delivery('sandbox', 'offline-1', 'delivered')
    assert service.record_delivery('sandbox', 'offline-1', 'delivered')
    assert sum(event.action == 'delivery_delivered' for event in service.get(actor, second.id).events) == 1


def test_postgres_personal_auth_revocation_and_callback_audit(pg, monkeypatch):
    from app.main import app
    store = StaffIdentityStore()
    actor, token = store.create_user('alice', 'operator')
    monkeypatch.setattr(settings, 'staff_api_token', None)
    ticket = HumanEscalationQueue(persist=True).create_ticket(SessionState.new('synthetic-session'), 'Synthetic concern', 'routine')
    client = TestClient(app)
    headers = {'Authorization': 'Bearer '+token}
    assert client.get('/staff/tickets', headers=headers).status_code == 200
    response = client.post(f"/staff/tickets/{ticket['ticket_id']}/acknowledge", headers=headers, json={"revision": 1})
    assert response.status_code == 200 and response.json()['acknowledged_by'] == actor.id
    assert 'synthetic-session' not in response.text
    store.revoke(actor.id)
    assert client.get('/staff/tickets', headers=headers).status_code in {401, 404}


def test_postgres_sessions_append_once_and_holds_persist(pg):
    from app.core.clock import clinic_now
    state = SessionState.new('session-pg')
    state.conversation.transcript = [Turn('caller', 'Synthetic request')]
    now = clinic_now()
    assert persist_turn(None, state, 0, None, now) == 1
    assert persist_turn(None, state, 0, None, now) == 1
    assert len(load_session(None, 'session-pg').conversation.transcript) == 1
    from app.agent.orchestrator import SchedulingOrchestrator
    ehr = SqliteEhr()
    slots = ehr.free_slots('DOC-001', now, now+timedelta(days=14))
    busy = ehr.appointments('PAT-1001', now)
    slots = [slot for slot in slots if slot.start > now and
             not any(visit.start < slot.end and slot.start < visit.end for visit in busy)]
    assert slots
    state.identity.verified_patient_id = 'PAT-1001'
    scheduler = SchedulingOrchestrator(state.scheduling, state.identity, state.conversation, ehr=ehr)
    prepared = scheduler.prepare_booking('DOC-001', slots[0].start)
    assert prepared['read_back']
    with closing(connect()) as conn:
        assert conn.execute('SELECT COUNT(*) FROM slot_holds').fetchone()[0] == 1
    from tests.helpers import caller_says
    caller_says(state, 'yes', confirmation='yes')
    result = scheduler.confirm()
    assert result['app_id'] and ehr.appointment(result['app_id']).patient_id == 'PAT-1001'
    with closing(connect()) as conn:
        assert conn.execute('SELECT COUNT(*) FROM slot_holds').fetchone()[0] == 0


def test_postgres_clinic_binding_and_snapshot_immutability(pg):
    service = WorkflowService()
    with pytest.raises(RuntimeError, match='another clinic'):
        bind_clinic('other')
    with closing(connect()) as conn, conn:
        conn.execute("INSERT INTO medication_snapshots VALUES ('fixture','default','p','t','h','now','{}')")
    with pytest.raises(INTEGRITY_ERRORS):
        with closing(connect()) as conn, conn:
            conn.execute("UPDATE medication_snapshots SET source_hash='forged' WHERE id='fixture'")
    assert service.list(Actor(id='op', role='operator')) == []


def test_postgres_waitlist_schema_and_expired_execution_recovery(pg):
    now = [datetime.now(UTC)]
    service = WorkflowService(clock=lambda: now[0])
    WaitlistSweep(service, SqliteEhr())
    with closing(connect()) as conn:
        assert table_columns(conn, 'waitlist_offers')
    actor = Actor(id='op', role='operator')
    current = task(service, actor)
    current = service.decide(actor, current.id, current.revision)
    with service._write() as conn:
        running = current.model_copy(update={'status':'running','revision':current.revision+1})
        service._save(conn, running, lease_until=(now[0]-timedelta(seconds=1)).isoformat())
    assert service.get(actor, current.id).status == 'uncertain'


def test_postgres_application_lifespan_creates_a_durable_chat_session(pg, monkeypatch):
    from app.api.routes import chat
    from app.main import app
    monkeypatch.setattr(settings, 'automation_enabled', False)
    monkeypatch.setattr(settings, 'phone_calls_enabled', False)
    monkeypatch.setattr(settings, 'anthropic_api_key', SecretStr('offline-contract-only'))
    monkeypatch.setattr(settings, 'openai_api_key', SecretStr('offline-contract-only'))
    # Restore global route state after the actual application lifecycle runs.
    for attribute in ('workflows', 'ehr', 'automation'):
        monkeypatch.setattr(app.state, attribute, getattr(app.state, attribute, None), raising=False)
    monkeypatch.setattr(chat, '_sessions', chat._sessions)
    with TestClient(app) as client:
        assert client.get('/ready').status_code == 200
        response = client.post('/chat/sessions')
        assert response.status_code == 200
        session_id = response.json()['session_id']
        with closing(connect()) as conn:
            assert conn.execute('SELECT 1 FROM sessions WHERE session_id=?', (session_id,)).fetchone()
    assert load_session(None, session_id) is not None


@pytest.mark.parametrize('pg', ['salon'], indirect=True)
def test_postgres_salon_profile_uses_its_own_source_and_workflows(pg):
    ehr = SqliteEhr()
    assert ehr.practitioners()
    service = WorkflowService()
    actor = Actor(id='salon-operator', role='operator')
    request = service.submit(actor, 'intake', {'reason':'Hair appointment request'})
    assert service.get(actor, request.id).payload['reason'] == 'Hair appointment request'
    with pytest.raises(RuntimeError, match='another EHR source'):
        bind_ehr_source('sqlite')


def test_postgres_fhir_appointment_numbers_are_unique_and_not_allocated_in_the_local_ehr(pg):
    from app.ehr.fhir.adapter import allocate_app_id
    with ThreadPoolExecutor(4) as pool:
        numbers = list(pool.map(lambda _: allocate_app_id(), range(12)))
    assert len(set(numbers)) == 12 and sorted(numbers)[0] == 'APT-00001'
    with closing(connect()) as conn:
        assert conn.execute('SELECT COUNT(*) FROM ehr_appointment_numbers').fetchone()[0] == 12
    with SqliteEhr()._db() as conn:
        assert not table_columns(conn, 'ehr_appointment_numbers')


def test_postgres_draft_audit_is_metadata_only_and_keeps_the_task_unsigned(pg):
    from app.workflows.drafts import ReviewPacket, StaffDraftService
    service = WorkflowService()
    actor = Actor(id='operator', role='operator')
    request = service.submit(actor, 'intake', {'reason':'Synthetic intake'})
    class Model:
        def structured(self, system, prompt, schema):
            return ReviewPacket(summary='Synthetic intake needs staff review.',
                source_references=[f'workflow:{request.id}@{request.revision}'], suggested_next_step='Review the request.')
    packet = StaffDraftService(service, None, lambda _: Model()).prepare(actor, request.id, request.revision)
    assert packet['persisted'] is False
    assert service.get(actor, request.id).approval is None
    with closing(connect()) as conn:
        assert conn.execute('SELECT outcome FROM workflow_agent_runs').fetchone()[0] == 'draft_prepared'


def test_postgres_waitlist_drafts_one_offer_and_never_dispatches_it(pg):
    from app.core.clock import clinic_now
    with closing(connect(settings.database_path)) as conn, conn:
        conn.execute("UPDATE appointments SET status='cancelled' WHERE patient_id='PAT-1001'")
        conn.execute("UPDATE patients SET phone='(555) 010-0101' WHERE patient_id='PAT-1001'")
    ehr = SqliteEhr()
    service = WorkflowService(hub=Hub())
    actor = Actor(id='operator', role='operator')
    now = clinic_now()
    service.submit(actor, 'waitlist', {'provider_id':'DOC-002', 'provider_name':ehr.practitioner('DOC-002').name,
        'earliest_date':now.date().isoformat(), 'latest_date':(now.date()+timedelta(days=14)).isoformat(), 'consent':True},
        patient_id='PAT-1001')
    sweep = WaitlistSweep(service, ehr, clock=lambda:now)
    assert sweep.sweep() == 1
    assert sweep.sweep() == 0
    offers = service.list(actor, kind='communication')
    assert len(offers) == 1 and offers[0].status == 'submitted' and offers[0].approval is None
    assert not service.hub.calls
    with closing(connect()) as conn:
        assert conn.execute('SELECT COUNT(*) FROM waitlist_offers').fetchone()[0] == 1


def test_postgres_rejects_null_input_and_keeps_later_turns_durable(pg, monkeypatch):
    from app.api.routes import chat
    from app.main import app
    from tests.helpers import make_store, response, text, triaged
    store, model, _ = make_store(None, [response(text('How can I help?'))], [triaged(intents=['greeting'])])
    monkeypatch.setattr(chat, '_sessions', store)
    session = store.create()
    session.greet()
    client = TestClient(app)
    path = f'/chat/sessions/{session.session_id}/messages'
    assert client.post(path, json={'message':'hello\x00there'}).status_code == 422
    with pytest.raises(ValueError, match='null character'):
        session.send('hello\x00there')  # voice and direct callers use the same validation
    assert client.post(path, json={'message':'hello'}).status_code == 200
    restored = load_session(None, session.session_id)
    assert restored and any(turn.speaker == 'caller' and turn.text == 'hello' for turn in restored.conversation.transcript)
    assert all('\x00' not in turn.text for turn in restored.conversation.transcript)
    assert len(model.calls) == 1  # rejected input never reaches a model
