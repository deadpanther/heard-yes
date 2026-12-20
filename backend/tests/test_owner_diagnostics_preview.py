"""Synthetic owner evidence, real isolated conversation tools and immutable restores."""
import json
import traceback
from contextlib import closing
from dataclasses import asdict
from types import SimpleNamespace as NS

import anthropic
import httpx
import openai
import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel, SecretStr

from app.agent.configuration import AgentConfigStore, AgentTuning
from app.agent.llm.anthropic_model import AnthropicChatModel
from app.agent.llm.base import LLMError, UserMessage
from app.agent.llm.openai_model import OpenAIChatModel
from app.agent.provider_observations import Outcome, ProviderObservations
from app.core.config import settings
from app.db.database import connect
from app.main import app
from app.services.config_preview import preview_configuration
from app.services.diagnostics import diagnostics
from app.workflows.auth import StaffIdentityStore
from app.workflows.models import Actor, WorkflowError


@pytest.fixture
def owner(db, monkeypatch):
    for name, value in {'database_path': str(db), 'clinic_id': 'preview-test', 'business_profile': 'clinic',
        'agent_model': 'openai:gpt-5.4-mini', 'agent_role_models': {}, 'supervisor_model': None,
        'scheduling_model': None, 'triage_model': None, 'openai_api_key': None, 'anthropic_api_key': None,
        'staff_api_token': None, 'staff_oidc_issuer': None, 'integration_plugin_modules': [],
        'ehr_backend': 'fhir', 'fhir_base_url': 'https://never-contact.invalid', 'workflow_enabled': True}.items():
        monkeypatch.setattr(settings, name, value)
    identities = StaffIdentityStore(db)
    admin, token = identities.create_user('owner', 'admin', settings.clinic_id)
    store = AgentConfigStore(db)
    config = AgentTuning.model_validate({**store.view(admin)['configuration'], 'workspace': {
        'industry': 'clinic', 'name': 'Draft Harbor Care', 'hours': 'Monday 09:00–17:00', 'address': '10 Synthetic Lane'}})
    return db, store, identities, admin, token, config


@pytest.fixture
def observations(monkeypatch):
    from app.agent import provider_observations as module
    from app.services import diagnostics as service
    store = ProviderObservations()
    monkeypatch.setattr(module, 'provider_observations', store)
    monkeypatch.setattr(service, 'provider_observations', store)
    return store


def forbidden(*args, **kwargs):
    raise AssertionError('Real provider, external HTTP or configured EHR was invoked')


@pytest.fixture
def no_external(monkeypatch):
    from app.agent import runtime, orchestrator
    from app.ehr.fhir.adapter import FhirEhr
    from app.integrations.hub import IntegrationHub
    monkeypatch.setattr(openai, 'OpenAI', forbidden)
    monkeypatch.setattr(anthropic, 'Anthropic', forbidden)
    monkeypatch.setattr(httpx.Client, 'send', forbidden)
    monkeypatch.setattr(runtime, 'model_for_agent', forbidden)
    monkeypatch.setattr(runtime, 'ehr_from_settings', forbidden)
    monkeypatch.setattr(orchestrator, 'ehr_from_settings', forbidden)
    monkeypatch.setattr(FhirEhr, '__init__', forbidden)
    monkeypatch.setattr(IntegrationHub, 'dispatch', forbidden)


def database_dump(path):
    with closing(connect(path)) as conn:
        return list(conn.iterdump())


def test_draft_preview_runs_real_tools_without_live_providers_or_real_writes(owner, no_external, observations):
    db, store, _, admin, _, config = owner
    before, original_settings = database_dump(db), settings.model_dump()
    result = preview_configuration(admin, store, base_revision=0, configuration=config)
    assert result.mode == 'scripted_synthetic' and result.base_revision == 0
    assert [s.status for s in result.scenarios] == ['passed'] * 3
    assert 'get_clinic_info' in result.scenarios[0].tools
    assert 'find_next_available' in result.scenarios[1].tools
    assert 'Draft Harbor Care' in result.scenarios[0].transcript[-1].text
    assert '10 Synthetic Lane' in result.scenarios[0].transcript[-1].text
    assert '9 AM' in result.scenarios[0].transcript[-1].text
    assert 'Synthetic Preview Desk' in result.scenarios[1].transcript[-1].text
    assert 'ESC-' in result.scenarios[2].transcript[-1].text
    assert result.warnings and 'missing settings' in result.warnings[0]
    assert 'clinical safety' in result.limitations and 'vendor EHR' in result.limitations
    assert database_dump(db) == before and settings.model_dump() == original_settings
    assert observations.recent() == ()  # scripts must not masquerade as observed live success
    assert store.view(admin)['revision'] == 0


def test_preview_missing_facts_are_actionable_and_no_sample_contacts_are_substituted(owner, no_external):
    _, store, _, admin, _, config = owner
    candidate = config.model_copy(update={'workspace': config.workspace.model_copy(update={'hours': '', 'address': ''})})
    result = preview_configuration(admin, store, base_revision=0, configuration=candidate)
    scenario = result.scenarios[0]
    assert scenario.status == 'needs_attention' and 'Business details' in scenario.action
    assert 'Not provided' in scenario.transcript[-1].text
    assert '1200 Market' not in scenario.transcript[-1].text


def test_preview_does_not_mark_a_tool_lookup_as_a_successful_public_answer(owner, no_external, monkeypatch):
    from app.agent.llm.base import AssistantMessage, Completion
    from app.services.config_preview import PreviewDemoModel
    original = PreviewDemoModel._info
    def lost_answer(self, turn):
        if turn.ok('get_clinic_info') is None:
            return original(self, turn)
        return Completion(AssistantMessage('I could not answer that.', provider='demo'), 'end_turn')
    monkeypatch.setattr(PreviewDemoModel, '_info', lost_answer)
    _, store, _, admin, _, config = owner
    result = preview_configuration(admin, store, base_revision=0, configuration=config)
    assert 'get_clinic_info' in result.scenarios[0].tools
    assert result.scenarios[0].status == 'needs_attention'
    assert 'public-information path' in result.scenarios[0].action


def test_preview_checks_draft_validation_scope_membership_and_stale_revision(owner, no_external):
    db, store, identities, admin, _, config = owner
    invalids = [config.model_copy(update={'voice_idle_timeout_seconds': -1}),
                config.model_copy(update={'workspace': config.workspace.model_copy(update={'industry': 'salon'})}),
                config.model_copy(update={'workspace': None})]
    for value in invalids:
        with pytest.raises(WorkflowError) as error:
            preview_configuration(admin, store, base_revision=0, configuration=value)
        assert error.value.status_code == 422
    operator, _ = identities.create_user('desk', 'operator', settings.clinic_id)
    for actor, code in [(operator, 403), (Actor(id=operator.id, role='admin', clinic_id=settings.clinic_id), 403),
                        (Actor(id=admin.id, role='admin', clinic_id='other'), 404),
                        (Actor(id='legacy-operator', role='admin', clinic_id=settings.clinic_id), 403)]:
        with pytest.raises(WorkflowError) as error:
            preview_configuration(actor, store, base_revision=0, configuration=config)
        assert error.value.status_code == code
    demo = config.model_copy(update={'agent_model': 'demo:demo'})
    store.save(admin, base_revision=0, configuration=demo)
    with pytest.raises(WorkflowError) as error:
        preview_configuration(admin, store, base_revision=0, configuration=config)
    assert error.value.status_code == 409
    identities.revoke(admin.id, settings.clinic_id)
    with pytest.raises(WorkflowError) as error:
        preview_configuration(admin, store, base_revision=1, configuration=config)
    assert error.value.status_code == 403


def test_restore_creates_new_revision_with_current_base_and_preserves_old_snapshots(owner):
    db, store, _, admin, _, config = owner
    config = config.model_copy(update={'agent_model': 'demo:demo'})
    store.save(admin, base_revision=0, configuration=config)
    captured = store.capture()
    first = store.snapshot(admin, 1)
    store.save(admin, base_revision=1, configuration=config.model_copy(update={'greeting': 'Welcome to revision two.'}))
    second = store.snapshot(admin, 2)
    restored = store.restore(admin, base_revision=2, source_revision=1)
    assert restored['revision'] == 3 and restored['configuration'] == first['configuration']
    assert store.snapshot(admin, 1) == first and store.snapshot(admin, 2) == second
    assert captured.revision == 1 and captured.configuration.greeting is None
    assert restored['updated_by'] == admin.id
    with pytest.raises(WorkflowError) as error:
        store.restore(admin, base_revision=2, source_revision=1)
    assert error.value.status_code == 409
    with pytest.raises(WorkflowError):
        store.restore(admin, base_revision=3, source_revision=99)
    page = store.history(admin, limit=2)
    assert [v['revision'] for v in page['revisions']] == [3, 2]
    assert page['next_before_revision'] == 2
    assert [v['revision'] for v in store.history(admin, before_revision=2)['revisions']] == [1]
    with closing(connect(db)) as conn:
        assert conn.execute('SELECT COUNT(*) FROM agent_config_revisions').fetchone()[0] == 3


def test_restore_revalidates_provider_access_and_current_personal_admin(owner, monkeypatch):
    _, store, identities, admin, _, config = owner
    monkeypatch.setattr(settings, 'openai_api_key', SecretStr('synthetic-only'))
    store.save(admin, base_revision=0, configuration=config)
    monkeypatch.setattr(settings, 'openai_api_key', None)
    with pytest.raises(WorkflowError) as error:
        store.restore(admin, base_revision=1, source_revision=1)
    assert error.value.status_code == 422 and store.view(admin)['revision'] == 1
    operator, _ = identities.create_user('desk', 'operator', settings.clinic_id)
    for actor, code in [(operator, 403), (Actor(id=operator.id, role='admin', clinic_id=settings.clinic_id), 403),
                        (Actor(id=admin.id, role='admin', clinic_id='other'), 404)]:
        with pytest.raises(WorkflowError) as error:
            store.restore(actor, base_revision=1, source_revision=1)
        assert error.value.status_code == code
    identities.revoke(admin.id, settings.clinic_id)
    with pytest.raises(WorkflowError) as error:
        store.restore(admin, base_revision=1, source_revision=1)
    assert error.value.status_code == 403


def test_restore_does_not_change_an_existing_conversation(owner, no_external):
    from app.agent.escalation import HumanEscalationQueue
    from app.agent.llm.demo_model import DemoChatModel
    from app.agent.runtime import ChatSession
    from app.ehr.sqlite import SqliteEhr
    db, store, _, admin, _, config = owner
    demo = config.model_copy(update={'agent_model': 'demo:demo', 'greeting': 'Original welcome.'})
    store.save(admin, base_revision=0, configuration=demo)
    existing = ChatSession(model_factory=lambda _: DemoChatModel('demo'), db_path=db, ehr=SqliteEhr(db),
                           escalation_queue=HumanEscalationQueue(), profile=store.capture())
    original_profile = existing.profile
    store.save(admin, base_revision=1, configuration=demo.model_copy(update={'greeting': 'Second welcome.'}))
    store.restore(admin, base_revision=2, source_revision=1)
    assert existing.profile is original_profile and existing.profile.revision == 1
    assert existing.greet().startswith('Original welcome.')
    assert store.capture().revision == 3


@pytest.mark.parametrize('provider', ['openai', 'anthropic'])
@pytest.mark.parametrize('operation', ['complete', 'structured'])
@pytest.mark.parametrize('status,code,message,outcome', [
    (401, 'invalid_api_key', 'bad key', Outcome.CREDENTIALS),
    (403, 'permission_error', 'denied', Outcome.CREDENTIALS),
    (429, 'insufficient_quota', 'credit', Outcome.QUOTA),
    (429, 'unknown_code', 'You have no credits remaining. Add credits to continue.', Outcome.QUOTA),
    (400, 'invalid_request_error', 'Your credit balance is too low', Outcome.QUOTA),
    (429, 'rate_limit_error', 'slow down', Outcome.RATE),
    (404, 'model_not_found', 'no model', Outcome.MODEL),
    (503, 'api_error', 'unavailable', Outcome.UNKNOWN),
])
def test_provider_errors_are_fixed_safe_observations(owner, observations, provider, operation, status, code, message, outcome):
    _, store, _, admin, _, _ = owner
    secret = 'sk-synthetic-secret https://private.invalid/prompt?patient=private'
    sdk = openai if provider == 'openai' else anthropic
    response = httpx.Response(status, request=httpx.Request('POST', 'https://private.invalid'),
                              json={'secret': secret})
    error = sdk.APIStatusError(message + secret, response=response,
        body={'error': {'code': code, 'type': code, 'message': message + secret, 'private': secret}})
    def fail(**kwargs):
        raise error
    client = NS(chat=NS(completions=NS(create=fail, parse=fail)), beta=NS(messages=NS(create=fail)),
                messages=NS(parse=fail))
    client.with_options = lambda **kwargs: client
    model = (OpenAIChatModel if provider == 'openai' else AnthropicChatModel)('synthetic-model', client=client)
    with pytest.raises(LLMError) as failure:
        if operation == 'complete':
            model.complete(secret, [], [UserMessage(secret)])
        else:
            model.structured(secret, secret, BaseModel)
    assert secret not in str(failure.value)
    assert secret not in ''.join(traceback.format_exception(failure.value))
    assert observations.recent()[0].outcome == outcome
    assert observations.recent()[0].operation == operation
    view = diagnostics(admin, store, hub=NS(catalog=lambda: []))
    serialized = view.model_dump_json() + json.dumps([asdict(o) for o in observations.recent()])
    for forbidden_text in ['sk-synthetic', 'private.invalid', 'patient=private', 'bad key', 'Your credit balance']:
        assert forbidden_text not in serialized


@pytest.mark.parametrize('provider', ['openai', 'anthropic'])
@pytest.mark.parametrize('operation', ['complete', 'structured'])
def test_network_failures_are_observed_without_provider_payloads(observations, provider, operation):
    sdk = openai if provider == 'openai' else anthropic
    error = sdk.APITimeoutError(request=httpx.Request('POST', 'https://secret.invalid'))
    def fail(**kwargs):
        raise error
    client = NS(chat=NS(completions=NS(create=fail, parse=fail)), beta=NS(messages=NS(create=fail)), messages=NS(parse=fail))
    client.with_options = lambda **kwargs: client
    model = (OpenAIChatModel if provider == 'openai' else AnthropicChatModel)('model', client=client)
    with pytest.raises(LLMError):
        model.complete('', [], []) if operation == 'complete' else model.structured('', '', BaseModel)
    assert observations.recent()[0].outcome == Outcome.NETWORK


@pytest.mark.parametrize('provider', ['openai', 'anthropic'])
@pytest.mark.parametrize('operation', ['complete', 'structured'])
def test_successful_provider_calls_are_observed_in_both_paths(observations, provider, operation):
    class Answer(BaseModel):
        message: str
    answer = Answer(message='synthetic answer')
    message = NS(content='synthetic answer', refusal=None, tool_calls=None, parsed=answer)
    reply = NS(choices=[NS(message=message, finish_reason='stop')], usage=None,
        content=[NS(type='text', text='synthetic answer')], stop_reason='end_turn', parsed_output=answer)
    client = NS(chat=NS(completions=NS(create=lambda **kw: reply, parse=lambda **kw: reply)),
                beta=NS(messages=NS(create=lambda **kw: reply)), messages=NS(parse=lambda **kw: reply))
    client.with_options = lambda **kwargs: client
    model = (OpenAIChatModel if provider == 'openai' else AnthropicChatModel)('synthetic', client=client)
    if operation == 'complete':
        assert model.complete('', [], []).message.text == 'synthetic answer'
    else:
        assert model.structured('', '', Answer) == answer
    assert observations.recent()[0].outcome == Outcome.SUCCESS
    assert observations.recent()[0].operation == operation


@pytest.mark.parametrize('provider', ['openai', 'anthropic'])
def test_missing_provider_credentials_and_refused_structured_output_are_safely_observed(observations, provider):
    error = openai.OpenAIError('The api_key client option must be set SECRET') if provider == 'openai' else TypeError('Could not resolve authentication. Expected either api_key or auth_token SECRET')
    def fail(**kwargs):
        raise error
    client = NS(chat=NS(completions=NS(create=fail)), beta=NS(messages=NS(create=fail)))
    model = (OpenAIChatModel if provider == 'openai' else AnthropicChatModel)('synthetic', client=client)
    with pytest.raises(LLMError):
        model.complete('', [], [])
    assert observations.recent()[0].outcome == Outcome.MISSING
    reply = NS(choices=[NS(message=NS(refusal='SECRET refusal body', parsed=None))],
               stop_reason='SECRET refusal body', parsed_output=None, usage=None)
    client = NS(chat=NS(completions=NS(parse=lambda **kw: reply)), messages=NS(parse=lambda **kw: reply))
    client.with_options = lambda **kwargs: client
    model = (OpenAIChatModel if provider == 'openai' else AnthropicChatModel)('synthetic', client=client)
    with pytest.raises(LLMError) as failure:
        model.structured('', '', BaseModel)
    assert 'SECRET' not in str(failure.value)
    assert observations.recent()[0].outcome == Outcome.UNKNOWN


def test_diagnostics_empty_worker_and_current_model_evidence(owner, observations, no_external):
    _, store, _, admin, _, _ = owner
    hub = NS(catalog=lambda: [{'id': 'smtp.email', 'configured': True, 'destinations': ['https://secret.invalid']},
                              {'id': 'custom.secret', 'name': 'never echo', 'configured': True}])
    empty = diagnostics(admin, store, hub=hub)
    assert empty.observations == [] and empty.scope == 'process_local'
    assert 'No observations means unknown' in empty.limitations
    observations.note('openai', 'gpt-5.4-mini', 'complete', Outcome.SUCCESS)
    observations.note('openai', 'old-model-with-secret', 'structured', Outcome.RATE)
    view = diagnostics(admin, store, hub=hub)
    assert [o.matches_current_model for o in view.observations] == [False, True]
    assert all(c.evidence == 'configuration_only' for c in view.checks)
    assert all(c.id != 'custom.secret' for c in view.checks)
    assert 'secret' not in view.model_dump_json()


def test_preview_history_restore_and_diagnostics_routes_enforce_personal_admin(owner, no_external, observations):
    _, store, identities, admin, token, config = owner
    client = TestClient(app)
    headers = {'Authorization': f'Bearer {token}'}
    body = {'base_revision': 0, 'configuration': config.model_dump(mode='json')}
    response = client.post('/staff/agent-config/preview', headers=headers, json=body)
    assert response.status_code == 200, response.text
    assert response.json()['scenarios'][0]['status'] == 'passed'
    assert response.headers['Cache-Control'] == 'no-store'
    assert client.get('/staff/diagnostics', headers=headers).status_code == 200
    assert client.get('/staff/agent-config/history', headers=headers).json()['revisions'] == []
    assert client.post('/staff/agent-config/preview', headers=headers, json={**body, 'configuration': {**body['configuration'], 'api_key': 'private'}}).status_code == 422
    operator, operator_token = identities.create_user('desk', 'operator', settings.clinic_id)
    for path in ['/staff/diagnostics', '/staff/agent-config/history', '/staff/agent-config/revisions/1']:
        assert client.get(path).status_code in (401, 404)
        assert client.get(path, headers={'Authorization': f'Bearer {operator_token}'}).status_code == 403
    demo = config.model_copy(update={'agent_model': 'demo:demo'})
    store.save(admin, base_revision=0, configuration=demo)
    assert client.get('/staff/agent-config/revisions/1', headers=headers).json()['revision'] == 1
    restored = client.post('/staff/agent-config/restore', headers=headers, json={'base_revision': 1, 'source_revision': 1})
    assert restored.status_code == 200 and restored.json()['revision'] == 2
    assert client.post('/staff/agent-config/restore', headers=headers, json={'base_revision': 1, 'source_revision': 1}).status_code == 409
    identities.revoke(admin.id, settings.clinic_id)
    for path in ['/staff/diagnostics', '/staff/agent-config/history']:
        assert client.get(path, headers=headers).status_code in (401, 403)
    assert client.post('/staff/agent-config/preview', headers=headers, json=body).status_code in (401, 403)


def test_observations_are_bounded_and_restart_has_no_evidence():
    store = ProviderObservations(limit=2)
    for _ in range(3):
        store.note('openai', 'synthetic-model', 'complete', Outcome.SUCCESS)
    assert len(store.recent()) == 2
    assert ProviderObservations().recent() == ()


def test_saved_diagnostics_survive_a_fresh_worker_and_are_bounded(owner, observations):
    db, _, _, admin, _, _ = owner
    observations.persist = True
    for _ in range(100):
        observations.note('openai', 'older-model', 'complete', Outcome.SUCCESS)
    observations.note('openai', 'current-model', 'structured', Outcome.QUOTA)

    fresh = ProviderObservations()
    saved = fresh.saved(admin.clinic_id, db)
    assert len(saved) == 100
    assert saved[0].outcome == Outcome.QUOTA
    assert fresh.saved('different-business', db) == ()
