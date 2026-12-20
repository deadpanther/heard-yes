"""Admin configuration changes affect new conversations without changing saved profiles."""
import json
import asyncio
import threading
import sqlite3
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

from app.agent.configuration import AgentConfigStore, AgentTuning
from app.agent.persistence import dump_state, load_state
from app.agent.runtime import ChatSession
from app.agent.session_store import SessionStore
from app.agent.state import SessionState
from app.core.config import settings
from app.db.database import connect
from app.main import app
from app.services import tts
from app.voice.bridge import grace_seconds, partial_timeout_seconds
from app.workflows.auth import StaffIdentityStore
from app.workflows.models import Actor, WorkflowError
from tests.helpers import StubTriage


@pytest.fixture
def setup(db, monkeypatch):
    for name, value in {'database_path': str(db), 'clinic_id': 'config-test',
                        'agent_model': 'openai:gpt-5.4-mini', 'agent_role_models': {},
                        'supervisor_model': None, 'scheduling_model': None, 'triage_model': None,
                        'openai_api_key': SecretStr('synthetic-key'), 'staff_api_token': None,
                        'staff_oidc_issuer': None, 'business_profile': 'clinic'}.items():
        monkeypatch.setattr(settings, name, value)
    identities = StaffIdentityStore(db)
    admin, token = identities.create_user('config-admin', 'admin', settings.clinic_id)
    store = AgentConfigStore(db)
    return db, store, identities, admin, token


def test_save_is_revisioned_audited_and_does_not_mutate_settings(setup):
    db, store, _, admin, _ = setup
    original = settings.voice_filler
    first = store.view(admin)
    edited = AgentTuning.model_validate({**first['configuration'], 'voice_filler': not original})
    result = store.save(admin, base_revision=0, configuration=edited)
    assert result['revision'] == 1 and result['configuration']['voice_filler'] is not original
    assert settings.voice_filler is original
    with pytest.raises(WorkflowError) as error:
        store.save(admin, base_revision=0, configuration=edited)
    assert error.value.status_code == 409
    with connect(db) as conn:
        rows = conn.execute('SELECT revision, saved_by FROM agent_config_revisions').fetchall()
    assert [(r['revision'], r['saved_by']) for r in rows] == [(1, admin.id)]


def test_revoked_admin_and_forged_role_cannot_save(setup):
    _, store, identities, admin, _ = setup
    value = store.capture().configuration
    operator, _ = identities.create_user('operator', 'operator', settings.clinic_id)
    for actor in [operator, Actor(id=operator.id, role='admin', clinic_id=settings.clinic_id),
                  Actor(id=admin.id, role='admin', clinic_id='other')]:
        with pytest.raises(WorkflowError):
            store.save(actor, base_revision=0, configuration=value)
    identities.revoke(admin.id, settings.clinic_id)
    with pytest.raises(WorkflowError):
        store.save(admin, base_revision=0, configuration=value)


@pytest.mark.parametrize('change', [
    {'greeting': '<script>bad</script>'}, {'greeting': 'hello\x00there'},
    {'greeting': 'x' * 601}, {'voice_idle_timeout_seconds': 0},
    {'turn_end_grace_ms': -1}, {'deepgram_eot_threshold': 1.1},
    {'deepgram_eot_timeout_ms': 499}, {'cartesia_voice_id': 'https://example.test'},
])
def test_invalid_edit_is_refused_without_a_revision(setup, change):
    _, store, _, admin, _ = setup
    value = AgentTuning.model_validate({**store.view(admin)['configuration'], **change})
    with pytest.raises(WorkflowError) as error:
        store.save(admin, base_revision=0, configuration=value)
    assert error.value.status_code == 422
    assert store.view(admin)['revision'] == 0


def test_nonfinite_and_extra_fields_are_rejected(setup):
    _, store, _, admin, _ = setup
    baseline = store.view(admin)['configuration']
    for change in [{'voice_idle_timeout_seconds': float('nan')}, {'voice_filler': 'true'},
                   {'openai_api_key': 'must-not-be-accepted'}, {'clinical_authority': True}]:
        with pytest.raises(ValidationError):
            AgentTuning.model_validate({**baseline, **change})


def test_bare_env_model_and_fractional_timeout_are_preserved(setup, monkeypatch):
    _, store, _, admin, _ = setup
    monkeypatch.setattr(settings, 'agent_model', 'gpt-5.4-mini')
    monkeypatch.setattr(settings, 'voice_idle_timeout_seconds', 1800.5)
    view = store.view(admin)
    assert view['configuration']['agent_model'] == 'openai:gpt-5.4-mini'
    assert view['configuration']['voice_idle_timeout_seconds'] == 1800.5


def test_equal_server_override_is_still_labeled_as_an_override(setup, monkeypatch):
    _, store, _, admin, _ = setup
    monkeypatch.setattr(settings, 'supervisor_model', settings.agent_model)
    models = {m['role']: m for m in store.view(admin)['effective_models']}
    assert models['supervisor']['spec'] == settings.agent_model
    assert models['supervisor']['inherited'] is False
    assert models['intake']['inherited'] is True


def test_missing_provider_after_save_blocks_new_calls_but_not_admin_repair(setup, monkeypatch):
    _, store, _, admin, _ = setup
    store.save(admin, base_revision=0, configuration=store.capture().configuration)
    monkeypatch.setattr(settings, 'openai_api_key', None)
    with pytest.raises(WorkflowError) as error:
        store.capture()
    assert error.value.status_code == 503
    assert store.view(admin)['providers']['openai'] is False


def test_saved_demo_configuration_serves_keyless_chat(setup, monkeypatch):
    from app.api.routes import chat
    db, store, _, admin, _ = setup
    monkeypatch.setattr(settings, 'deployment_mode', 'development')
    for name in ('anthropic_api_key', 'openai_api_key'):
        monkeypatch.setattr(settings, name, None)
    monkeypatch.setattr(settings, 'agent_model', 'demo')
    value = store.capture().configuration
    store.save(admin, base_revision=0, configuration=value)
    monkeypatch.setattr(chat, '_sessions', SessionStore(db))
    client = TestClient(app)
    assert client.get('/ready').status_code == 200
    response = client.post('/chat/sessions')
    assert response.status_code == 200 and 'scripted' in response.json()['reply']
    session_id = response.json()['session_id']
    reply = client.post(f'/chat/sessions/{session_id}/messages', json={'message': 'Where are you located?'})
    assert reply.status_code == 200 and '1200 Market Street' in reply.json()['reply']


def test_demo_role_override_works_after_saving_configuration(setup, monkeypatch):
    _, store, _, admin, _ = setup
    store.save(admin, base_revision=0, configuration=store.capture().configuration)
    monkeypatch.setattr(settings, 'deployment_mode', 'development')
    monkeypatch.setattr(settings, 'supervisor_model', 'demo')
    assert next(m.spec for m in store.capture().models if m.role == 'supervisor') == 'demo:demo'


def test_production_refuses_saved_demo_and_demo_edits(setup, monkeypatch):
    _, store, _, admin, _ = setup
    monkeypatch.setattr(settings, 'deployment_mode', 'development')
    value = store.capture().configuration.model_copy(update={'agent_model': 'demo'})
    store.save(admin, base_revision=0, configuration=value)
    monkeypatch.setattr(settings, 'deployment_mode', 'production')
    assert store.view(admin)['providers']['demo'] is False
    with pytest.raises(WorkflowError) as error:
        store.capture()
    assert error.value.status_code == 503
    with pytest.raises(WorkflowError) as error:
        store.save(admin, base_revision=1, configuration=value)
    assert error.value.status_code == 422
    assert store.view(admin)['revision'] == 1


def test_admin_api_is_off_without_enrolled_staff_or_shared_auth(db, monkeypatch):
    for name, value in {'database_path': str(db), 'clinic_id': 'unprovisioned', 'staff_api_token': None,
                        'staff_oidc_issuer': None}.items():
        monkeypatch.setattr(settings, name, value)
    with TestClient(app) as client:
        assert client.get('/staff/agent-config').status_code == 404


def test_saved_profile_survives_eviction_and_new_calls_capture_latest(setup, monkeypatch):
    db, store, _, admin, _ = setup
    specs = []
    def model(spec):
        specs.append(spec)
        return StubTriage()
    monkeypatch.setattr('app.agent.llm.factory.create_chat_model', model)
    sessions = SessionStore(db)
    first = sessions.create()
    first.greet()
    old = first.profile
    new = old.configuration.model_copy(update={'greeting': 'Welcome to the configured front desk.',
        'voice_filler': False, 'turn_end_grace_ms': 1500, 'deepgram_eot_timeout_ms': 8000})
    store.save(admin, base_revision=0, configuration=new)
    second = sessions.create()
    assert second.greet() == new.greeting
    assert second.profile.revision == 1
    del sessions[first.session_id]
    restored = sessions[first.session_id]
    assert restored.profile == old
    assert grace_seconds('Hello.', restored.profile.configuration) != 1.5
    assert grace_seconds('Hello.', second.profile.configuration) == 1.5
    assert partial_timeout_seconds(second.profile.configuration) == 9
    restored._agent('intake')
    assert specs and set(specs) == {'openai:gpt-5.4-mini'}


def test_legacy_missing_profile_uses_env_not_current_admin_config(setup):
    _, store, _, admin, _ = setup
    value = store.capture().configuration.model_copy(update={'greeting': 'A new welcome.'})
    store.save(admin, base_revision=0, configuration=value)
    legacy = json.loads(dump_state(SessionState.new('legacy')))
    legacy.pop('agent_profile', None)
    state = load_state(json.dumps(legacy), [])
    chat = ChatSession(lambda _: StubTriage(), state=state)
    assert chat.profile.revision == 0 and chat.profile.configuration.greeting is None
    saved = load_state(dump_state(chat.session), [])
    assert saved.agent_profile == chat.profile


def test_tts_uses_captured_voice_id(setup, monkeypatch):
    _, store, _, admin, _ = setup
    monkeypatch.setattr(settings, 'cartesia_api_key', SecretStr('synthetic-speech'))
    old = store.capture().configuration
    new = old.model_copy(update={'cartesia_voice_id': '00000000-0000-4000-8000-000000000001'})
    store.save(admin, base_revision=0, configuration=new)
    requests = []
    def post(url, **kwargs):
        requests.append(kwargs['json'])
        return httpx.Response(200, content=b'audio', headers={'Content-Type': 'audio/mpeg'})
    monkeypatch.setattr(tts.httpx, 'post', post)
    tts.synthesize('Synthetic welcome.', configuration=old)
    tts.synthesize('Synthetic welcome.', configuration=store.capture().configuration)
    assert [r['voice']['id'] for r in requests] == [old.cartesia_voice_id, new.cartesia_voice_id]


def test_admin_api_scoping_no_secrets_and_workflow_independence(setup, monkeypatch):
    _, store, identities, admin, token = setup
    monkeypatch.setattr(settings, 'workflow_enabled', False)
    _, op_token = identities.create_user('config-op', 'operator', settings.clinic_id)
    _, other = identities.create_user('other-admin', 'admin', 'other')
    with TestClient(app) as client:
        assert client.get('/staff/agent-config').status_code == 401
        assert client.get('/staff/agent-config', headers={'Authorization': 'Bearer ' + op_token}).status_code == 403
        assert client.get('/staff/agent-config', headers={'Authorization': 'Bearer ' + other}).status_code == 404
        headers = {'Authorization': 'Bearer ' + token}
        response = client.get('/staff/agent-config', headers=headers)
        assert response.status_code == 200 and response.headers['cache-control'] == 'no-store'
        assert 'synthetic-key' not in response.text and 'api_key' not in response.text
        assert 'token_hash' not in response.text
        body = {'base_revision': 0, 'configuration': response.json()['configuration']}
        assert client.post('/staff/agent-config', headers=headers, json=body).status_code == 200
        assert client.post('/staff/agent-config', headers=headers, json=body).status_code == 409
        body['configuration']['openai_api_key'] = 'do-not-echo-this'
        invalid = client.post('/staff/agent-config', headers=headers, json=body)
        assert invalid.status_code == 422 and 'do-not-echo-this' not in invalid.text


def test_configuration_write_does_not_block_the_voice_event_loop(setup, monkeypatch):
    _, store, _, _, token = setup
    value = store.capture().configuration.model_dump(mode='json')
    original = AgentConfigStore.save
    released = threading.Event()
    async def exercise():
        loop = asyncio.get_running_loop()
        def guarded_save(self, *args, **kwargs):
            loop.call_soon_threadsafe(released.set)
            assert released.wait(2), 'Configuration writes must run outside the voice event loop.'
            return original(self, *args, **kwargs)
        monkeypatch.setattr(AgentConfigStore, 'save', guarded_save)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
            response = await client.post('/staff/agent-config', headers={'Authorization': 'Bearer '+token},
                                         json={'base_revision': 0, 'configuration': value})
            assert response.status_code == 200
    asyncio.run(exercise())


def test_new_configuration_read_does_not_block_cached_conversation_lookup(setup, monkeypatch):
    db, _, _, _, _ = setup
    sessions = SessionStore(db)
    cached = ChatSession(lambda _: StubTriage(), db_path=db)
    sessions[cached.session_id] = cached
    entered, release = threading.Event(), threading.Event()
    original = AgentConfigStore.capture
    def slow_capture(self):
        entered.set()
        assert release.wait(3)
        return original(self)
    monkeypatch.setattr(AgentConfigStore, 'capture', slow_capture)
    monkeypatch.setattr('app.agent.llm.factory.create_chat_model', lambda _: StubTriage())
    with ThreadPoolExecutor(max_workers=2) as pool:
        creating = pool.submit(sessions.create)
        try:
            assert entered.wait(2)
            reading = pool.submit(lambda: sessions[cached.session_id])
            assert reading.result(timeout=1) is cached
        finally:
            release.set()
        assert creating.result().profile.revision == 0


def test_async_voice_session_checks_stay_off_the_event_loop(setup, monkeypatch):
    from app.api.routes import chat
    db, _, _, _, _ = setup
    cached = ChatSession(lambda _: StubTriage(), db_path=db)
    chat._sessions[cached.session_id] = cached
    original = chat._session
    async def exercise():
        loop = asyncio.get_running_loop()
        def lookup(session_id):
            released = threading.Event()
            loop.call_soon_threadsafe(released.set)
            assert released.wait(2), 'Voice session lookup must not block the event loop.'
            return original(session_id)
        async def ensure(room, **kwargs):
            assert kwargs['idle_timeout'] == cached.profile.configuration.voice_idle_timeout_seconds
        async def start(session_id, get_session, **kwargs):
            assert kwargs['configuration'] == cached.profile.configuration
        async def stop(session_id):
            pass
        monkeypatch.setattr(chat, '_session', lookup)
        monkeypatch.setattr(type(settings), 'missing_voice_settings', lambda _: [])
        monkeypatch.setattr(chat.rooms, 'ensure_room', ensure)
        monkeypatch.setattr(chat.rooms, 'caller_token', lambda _: 'synthetic-room-token')
        monkeypatch.setattr(chat.voice, 'start', start)
        monkeypatch.setattr(chat.voice, 'stop', stop)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
            assert (await client.post(f'/chat/sessions/{cached.session_id}/voice')).status_code == 200
            assert (await client.delete(f'/chat/sessions/{cached.session_id}/voice')).status_code == 204
    asyncio.run(exercise())


def test_whitespace_speech_key_is_not_shown_as_configured(setup, monkeypatch):
    _, store, _, admin, _ = setup
    monkeypatch.setattr(settings, 'cartesia_api_key', SecretStr('   '))
    assert store.view(admin)['services']['voice_output'] is False


def test_admin_and_new_conversation_db_failures_return_safe_503(setup, monkeypatch):
    _, _, _, _, token = setup
    def unavailable(*args, **kwargs):
        raise sqlite3.OperationalError('private-storage-details')
    monkeypatch.setattr(AgentConfigStore, 'capture', unavailable)
    with TestClient(app) as client:
        response = client.post('/chat/sessions')
        assert response.status_code == 503 and 'private-storage-details' not in response.text
        monkeypatch.setattr(StaffIdentityStore, 'members', unavailable)
        response = client.get('/staff/agent-config', headers={'Authorization': 'Bearer '+token})
        assert response.status_code == 503 and 'private-storage-details' not in response.text


def test_enrolled_oidc_admin_keeps_the_local_membership_identity(setup):
    _, store, identities, _, _ = setup
    actor, token = identities.create_user('enrolled-admin', 'admin', settings.clinic_id,
                                         issuer='https://identity.example.test', subject='synthetic-subject')
    assert token is None
    enrolled = identities.enrolled('https://identity.example.test', 'synthetic-subject')
    assert enrolled == actor
    assert store.view(enrolled)['revision'] == 0
    identities.revoke(actor.id, actor.clinic_id)
    assert identities.enrolled('https://identity.example.test', 'synthetic-subject') is None
    with pytest.raises(WorkflowError):
        store.view(enrolled)


def test_fractional_idle_timeout_does_not_select_livekit_default(setup, monkeypatch):
    from app.voice import rooms
    captured = []
    class Server:
        def __init__(self):
            self.room = self
        async def __aenter__(self):
            return self
        async def __aexit__(self, *args):
            pass
        async def create_room(self, request):
            captured.append(request.empty_timeout)
    monkeypatch.setattr(rooms, '_server', Server)
    asyncio.run(rooms.ensure_room('synthetic-idle-room', idle_timeout=0.1))
    assert captured == [1]
