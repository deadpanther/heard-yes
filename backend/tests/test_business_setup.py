"""Published business facts, domain isolation, deployment plans and fresh connection policy."""
import importlib.util
import io
import json
import zipfile
from pathlib import Path
from typing import Literal

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError
from voice_connector_sdk import CommunicationPayload, ConnectorManifest

from app.agent.business_setup import BusinessDetails, default_business, deployment_bundle, setup_choices
from app.agent.configuration import AgentConfigStore, AgentTuning
from app.agent.persistence import dump_state, load_state
from app.agent.runtime import ChatSession
from app.agent.tools.conversation import ClinicInfoInput, ConversationTools
from app.core.config import settings
from app.integrations.hub import ConnectorError, IntegrationHub
from app.main import app
from app.schemas.chat import StartChatResponse, business_fields
from app.workflows.auth import StaffIdentityStore
from app.workflows.models import WorkflowError
from app.workflows.service import WorkflowService
from tests.helpers import StubTriage


@pytest.fixture
def setup(db, monkeypatch):
    for name, value in {'database_path': str(db), 'clinic_id': 'setup-test', 'business_profile': 'clinic',
                        'agent_model': 'openai:gpt-5.4-mini', 'supervisor_model': None, 'scheduling_model': None,
                        'triage_model': None, 'agent_role_models': {}, 'workflow_enabled': True,
                        'openai_api_key': SecretStr('synthetic-setup-key'), 'staff_api_token': None,
                        'staff_oidc_issuer': None, 'integration_plugin_modules': []}.items():
        monkeypatch.setattr(settings, name, value)
    actor, token = StaffIdentityStore(db).create_user('setup-admin', 'admin', settings.clinic_id)
    return db, AgentConfigStore(db), actor, token


def configured_business():
    return default_business('clinic').model_copy(update={'name': 'Harbor Care', 'use_case': 'information',
        'website': 'https://harbor.example', 'hours': 'Monday to Friday, 09:00–17:00',
        'knowledge': 'The public help desk is reached through our published phone number.'})


def test_all_six_domains_have_valid_setup_defaults_and_case_choices():
    for domain in ('clinic', 'salon', 'restaurant', 'bar', 'school', 'university'):
        value = default_business(domain)
        assert BusinessDetails.model_validate_json(value.model_dump_json()) == value
        choices = setup_choices(domain, True)
        assert len(choices['domains']) == 6
        assert choices['business_defaults']['industry'] == domain
        assert value.phone == '' and value.services == () and value.description == ''
        assert '{business_name}' in choices['welcome_template']
        assert any(c['id'] == 'appointments' and c['available'] for c in choices['use_cases'])
    assert not next(c for c in setup_choices('school', False)['use_cases'] if c['id'] == 'intake')['available']


@pytest.mark.parametrize('change', [{'name': '  '}, {'website': 'javascript:alert(1)'},
    {'website': 'https://user:password@example.com'}, {'website': 'https://example.com/?token=private'},
    {'industry': 'unknown'}, {'use_case': 'prescribe'}, {'knowledge': '<script>bad</script>'},
    {'services': ['x'] * 13}, {'services': [1]}])
def test_unsafe_or_unsupported_public_details_are_refused(change):
    with pytest.raises(ValidationError):
        BusinessDetails.model_validate({**default_business('clinic').model_dump(mode='python'), **change})


def test_saved_business_reaches_greeting_facts_models_and_pinned_client_metadata(setup):
    db, store, actor, _ = setup
    baseline = store.capture()
    before = ChatSession(lambda _: StubTriage(), db_path=db, profile=baseline)
    assert business_fields(before) == {}
    assert set(StartChatResponse(session_id='synthetic', reply='Hello.').model_dump()) == {'session_id', 'reply'}
    edit = baseline.configuration.model_copy(update={'workspace': configured_business()})
    store.save(actor, base_revision=0, configuration=edit)
    after = ChatSession(lambda _: StubTriage(), db_path=db, profile=store.capture())
    assert 'Harbor Care' in after.greet()
    assert 'Harbor Care' in after.agents['supervisor'].system_prompt.splitlines()[0]
    assert 'public_business_facts' in after.agents['scheduling'].system_prompt
    assert 'Harbor Care' in after._agent('intake').system_prompt
    facts = ConversationTools(after.session, after.orchestrator).get_clinic_info(ClinicInfoInput())
    assert facts['organization']['website'] == 'https://harbor.example'
    assert 'sample booking data' in facts['record_information_note']
    assert 'not the configured organization' in after.agents['supervisor'].system_prompt
    assert 'locations' in facts and facts['organization']['name'] == 'Harbor Care'
    assert 'Harbor Care' not in before.greet()
    restored = load_state(dump_state(after.session), [])
    assert restored.agent_profile.configuration.workspace == configured_business()
    assert business_fields(after)['business_name'] == 'Harbor Care'


def test_outgoing_business_name_changes_without_replacing_the_identity_check():
    from app.voice.outbound import greeting
    assert greeting('Maria', 'Harbor Care') == 'Hello, this is Harbor Care calling for Maria. Is this Maria?'
    assert greeting(None, 'Harbor Care') == 'Hello, this is Harbor Care. Who am I speaking with?'


def test_another_industry_cannot_reinterpret_the_current_workspace(setup):
    _, store, actor, _ = setup
    value = store.capture().configuration.model_copy(update={'workspace': default_business('school')})
    with pytest.raises(WorkflowError) as error:
        store.save(actor, base_revision=0, configuration=value)
    assert error.value.status_code == 422 and store.view(actor)['revision'] == 0


def test_capture_refuses_a_mismatched_industry_even_for_a_corrupted_saved_row(setup):
    from app.db.database import connect
    db, store, actor, _ = setup
    store.save(actor, base_revision=0, configuration=store.capture().configuration.model_copy(update={'workspace': configured_business()}))
    with connect(db) as conn:
        row = conn.execute('SELECT config FROM agent_config_revisions').fetchone()
        value = json.loads(row['config'])
        value['workspace']['industry'] = 'school'
        conn.execute('UPDATE agent_config_revisions SET config=?', (json.dumps(value),))
        conn.commit()
    with pytest.raises(WorkflowError) as error:
        store.capture()
    assert error.value.status_code == 503


def test_save_result_is_unconfirmed_if_metadata_fails_after_commit(setup, monkeypatch):
    from app.api.routes import agent_config
    _, store, _, token = setup
    with TestClient(app) as client:
        def unavailable(*args):
            raise ConnectorError('private policy details')
        monkeypatch.setattr(agent_config, '_setup_view', unavailable)
        response = client.post('/staff/agent-config', headers={'Authorization': 'Bearer '+token},
            json={'base_revision': 0, 'configuration': store.capture().configuration.model_dump(mode='json')})
        assert response.status_code == 503
        assert 'could not be confirmed' in response.json()['detail']
        assert 'private policy' not in response.text
        assert store.capture().revision == 1


def test_application_wires_policy_and_platform_storage_failure_is_safe(setup, monkeypatch):
    _, store, actor, token = setup
    with TestClient(app) as client:
        hub = app.state.integrations
        store.save(actor, base_revision=0, configuration=store.capture().configuration.model_copy(update={'blocked_connectors': ('sandbox.message',)}))
        assert next(c for c in hub.catalog() if c['id'] == 'sandbox.message')['configured'] is False
        def unavailable():
            raise RuntimeError('private policy details')
        monkeypatch.setattr(hub, '_connector_policy', unavailable)
        response = client.get('/staff/platform', headers={'Authorization': 'Bearer '+token})
        assert response.status_code == 503 and 'private policy' not in response.text


def test_old_client_save_preserves_new_business_and_connection_fields(setup):
    _, store, actor, _ = setup
    value = store.capture().configuration.model_copy(update={'workspace': configured_business(), 'blocked_connectors': ('smtp.email',)})
    store.save(actor, base_revision=0, configuration=value)
    legacy = store.view(actor)['configuration']
    legacy.pop('workspace')
    legacy.pop('blocked_connectors')
    legacy['voice_filler'] = not legacy['voice_filler']
    saved = store.save(actor, base_revision=1, configuration=AgentTuning.model_validate(legacy))
    assert saved['configuration']['workspace']['name'] == 'Harbor Care'
    assert saved['configuration']['blocked_connectors'] == ['smtp.email']


def test_workspace_plan_is_compatible_with_the_real_stack_generator_and_has_no_credentials(setup, tmp_path):
    _, store, actor, _ = setup
    payload = deployment_bundle('restaurant', 'Harbor Table', 'table.example.com', 'UTC', 'openai:gpt-5.4-mini')
    with zipfile.ZipFile(io.BytesIO(payload)) as bundle:
        assert len(bundle.namelist()) == 4
        assert b'synthetic-setup-key' not in b''.join(bundle.read(name) for name in bundle.namelist())
        for name in bundle.namelist():
            assert '/' not in name and '..' not in name
            (tmp_path / name).write_bytes(bundle.read(name))
    script = Path(__file__).parents[2] / 'scripts/business_stack.py'
    spec = importlib.util.spec_from_file_location('setup_stack_test', script)
    module = importlib.util.module_from_spec(spec)
    import sys
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    businesses = module.load_manifest(tmp_path/'businesses.json')
    assert len(businesses) == 1 and businesses[0].profile == 'restaurant'
    assert businesses[0].id != settings.clinic_id
    details = json.loads((tmp_path/'business.json').read_text())['business']
    assert BusinessDetails.model_validate(details).name == 'Harbor Table'
    assert store.view(actor)['revision'] == 0


@pytest.mark.parametrize('model', ['openai:${SMTP_PASSWORD}', 'openai:gpt;echo'])
def test_workspace_export_refuses_environment_interpolation_and_shell_syntax(model):
    with pytest.raises(ValueError):
        deployment_bundle('restaurant', 'Harbor Table', 'table.example.com', 'UTC', model)


def test_plan_download_is_admin_only_and_setup_catalog_has_real_states(setup):
    _, store, actor, token = setup
    with TestClient(app) as client:
        path = '/staff/agent-config/deployment?industry=school&name=Harbor&hostname=school.example.com&timezone=UTC'
        assert client.get(path).status_code == 401
        headers = {'Authorization': 'Bearer '+token}
        response = client.get(path, headers=headers)
        assert response.status_code == 200 and response.headers['content-type'] == 'application/zip'
        assert response.headers['cache-control'] == 'no-store'
        view = client.get('/staff/agent-config', headers=headers).json()
        assert len(view['setup']['domains']) == 6
        sandbox = next(c for c in view['setup']['connectors'] if c['id'] == 'sandbox.message')
        erx = next(c for c in view['setup']['connectors'] if c['id'] == 'clinical.erx')
        assert sandbox['server_configured'] and not erx['supported']
        assert store.view(actor)['revision'] == 0


def test_turning_off_a_connection_blocks_an_older_approved_task_before_dispatch(setup):
    db, store, actor, _ = setup
    hub = IntegrationHub(connector_policy=store.blocked_connectors)
    service = WorkflowService(db, clinic_id=settings.clinic_id, hub=hub)
    task = service.submit(actor, 'communication', {'connector_id': 'sandbox.message', 'recipient': 'local-preview', 'body': 'Synthetic preview.', 'consent': True})
    task = service.decide(actor, task.id, task.revision)
    store.save(actor, base_revision=0, configuration=store.capture().configuration.model_copy(update={'blocked_connectors': ('sandbox.message',)}))
    row = next(c for c in hub.catalog() if c['id'] == 'sandbox.message')
    assert row['server_configured'] and not row['configured']
    with pytest.raises(ConnectorError, match='turned off'):
        hub.dispatch('sandbox.message', task.payload, 'synthetic-disabled-dispatch')
    result = service.execute(actor, task.id, task.revision)
    assert result.status == 'failed' and 'refused' in result.receipt['summary']
    hub.close()


def test_plugin_handler_cannot_bypass_fresh_workspace_policy(setup):
    _, store, actor, _ = setup
    calls = []
    class Payload(CommunicationPayload):
        connector_id: Literal['sandbox.setup'] = 'sandbox.setup'
    def handler(payload, key):
        calls.append(key)
        return {'provider': 'preview', 'external_id': '1', 'status': 'sandboxed', 'summary': 'Local only.'}
    hub = IntegrationHub(connector_policy=store.blocked_connectors)
    hub.register(ConnectorManifest(api_version='1', id='sandbox.setup', name='Preview', description='Local preview', operations=('message.preview',), permissions=(), data_categories=(), license='MIT', sandbox=True), handler, Payload, configured=True)
    body = {'connector_id': 'sandbox.setup', 'recipient': 'local', 'body': 'Synthetic preview'}
    hub.dispatch('sandbox.setup', body, 'first')
    store.save(actor, base_revision=0, configuration=store.capture().configuration.model_copy(update={'blocked_connectors': ('sandbox.setup',)}))
    with pytest.raises(ConnectorError, match='turned off'):
        hub.dispatch('sandbox.setup', body, 'second')
    assert calls == ['first']
    hub.close()
