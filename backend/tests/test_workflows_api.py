"""Drive the real staff authentication and workflow API against a temporary clinic database."""

from contextlib import closing
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.middleware import RequestContext
from app.api.routes import workflows
from app.core.config import settings
from app.db.database import connect
from app.workflows.auth import StaffIdentityStore
from app.workflows.service import WorkflowService


class Hub:
    def __init__(self):
        self.calls = []

    def catalog(self):
        return [{'id': 'sandbox.message', 'name': 'Sandbox', 'configured': True, 'sandbox': True,
                 'operations': ['message.preview'], 'description': 'No messages leave the test.',
                 'permissions': [], 'data_categories': []}]

    def dispatch(self, *args):
        self.calls.append(args)
        return {'provider': 'sandbox', 'external_id': 'local-1', 'status': 'sandboxed',
                'summary': 'No message sent externally.', 'unexpected_raw_response': 'must not persist'}


@pytest.fixture
def api(db, monkeypatch):
    monkeypatch.setattr(settings, 'database_path', str(db))
    monkeypatch.setattr(settings, 'clinic_id', 'clinic-a')
    monkeypatch.setattr(settings, 'staff_api_token', None)
    for field in ('staff_oidc_issuer', 'staff_oidc_audience', 'staff_oidc_jwks_url'):
        monkeypatch.setattr(settings, field, None)
    store = StaffIdentityStore(db)
    tokens = {role: store.create_user(role, role, 'clinic-a')[1] for role in ['operator', 'nurse', 'clinician', 'auditor', 'admin']}
    tokens['other-clinic'] = store.create_user('other', 'clinician', 'clinic-b')[1]
    app = FastAPI()
    app.add_middleware(RequestContext)
    app.include_router(workflows.router)
    hub = Hub()
    app.state.workflows = WorkflowService(db, 'clinic-a', hub=hub)
    app.state.ehr = None
    return TestClient(app), tokens, store, hub, app


def headers(tokens, role='operator'):
    return {'Authorization': 'Bearer ' + tokens[role]}


def test_workbench_api_requires_a_real_staff_identity(api):
    client, tokens, _, _, _ = api
    for path in ['/staff/workflows', '/staff/platform', '/staff/clinical/patient-a']:
        response = client.get(path)
        assert response.status_code == 401 and response.headers['Cache-Control'] == 'no-store'
    platform = client.get('/staff/platform', headers=headers(tokens)).json()
    assert platform['actor'] == {'id': 'operator', 'role': 'operator', 'clinic_id': 'clinic-a'}
    assert platform['agents'] and platform['connectors'][0]['configured'] is True
    assert all(token not in str(platform) for token in tokens.values())


def test_real_approved_dispatch_and_revisions_through_http(api):
    client, tokens, _, hub, _ = api
    h = headers(tokens)
    response = client.post('/staff/workflows', headers=h, json={'kind': 'communication', 'patient_id': 'p',
                           'payload': {'recipient': 'synthetic@example.test', 'body': 'Reminder', 'consent': True}})
    assert response.status_code == 201 and response.headers['Cache-Control'] == 'no-store'
    task = response.json()
    assert 'session_id' not in task
    path = '/staff/workflows/' + task['id']
    denied = client.post(path + '/execute', headers=h, json={'revision': task['revision']})
    assert denied.status_code == 409 and hub.calls == []
    approved = client.post(path + '/decision', headers=h, json={'revision': task['revision'], 'decision': 'approve'}).json()
    done = client.post(path + '/execute', headers=h, json={'revision': approved['revision']})
    assert done.status_code == 200 and done.json()['status'] == 'completed'
    assert done.json()['receipt']['status'] == 'sandboxed'
    assert 'unexpected_raw_response' not in done.text and 'must not persist' not in done.text
    assert len(hub.calls) == 1
    assert client.post(path + '/execute', headers=h, json={'revision': done.json()['revision']}).status_code == 409
    detail = client.get(path, headers=h).json()
    assert detail['events'][-1]['action'] == 'execution_completed'
    assert client.get(path, headers=headers(tokens, 'other-clinic')).status_code == 404


def test_staff_cannot_supply_an_actor_or_upgrade_their_role_in_json(api):
    client, tokens, _, _, _ = api
    response = client.post('/staff/workflows', headers=headers(tokens), json={'kind': 'intake',
                           'payload': {'reason': 'visit'}, 'actor': {'role': 'clinician'}})
    assert response.status_code == 422
    response = client.post('/staff/workflows', headers=headers(tokens), json={'kind': 'documentation',
                           'payload': {'encounter_reference': 'visit', 'draft': 'Clinical note'}})
    assert response.status_code == 403


def test_clinical_review_requires_clinician_and_never_transmits_a_prescription(api):
    client, tokens, _, hub, _ = api
    task = client.post('/staff/workflows', headers=headers(tokens), json={'kind': 'refill',
                       'payload': {'medication': 'Patient-reported medication', 'pharmacy': 'Reported pharmacy'}}).json()
    path = '/staff/workflows/' + task['id']
    for role in ['operator', 'nurse', 'admin', 'auditor']:
        assert client.post(path + '/decision', headers=headers(tokens, role),
                           json={'revision': task['revision'], 'decision': 'approve'}).status_code == 403
    approved = client.post(path + '/decision', headers=headers(tokens, 'clinician'),
                           json={'revision': task['revision'], 'decision': 'approve'}).json()
    done = client.post(path + '/execute', headers=headers(tokens, 'clinician'), json={'revision': approved['revision']}).json()
    assert done['status'] == 'completed' and done['receipt']['status'] == 'reviewed'
    assert 'No prescription' in done['receipt']['summary'] and hub.calls == []


def test_revoked_personal_token_stops_workbench_access_immediately(api):
    client, tokens, store, _, _ = api
    assert client.get('/staff/workflows', headers=headers(tokens)).status_code == 200
    store.revoke('operator', 'clinic-a')
    assert client.get('/staff/workflows', headers=headers(tokens)).status_code == 401


def test_clinical_chart_read_has_separate_authority_and_audit(api, db, monkeypatch):
    from app.clinical import chart

    client, tokens, _, _, app = api
    app.state.ehr = object()
    monkeypatch.setattr(chart, 'reader_from_ehr', lambda _: SimpleNamespace(read=lambda patient: {
        'patient_id': patient, 'source': 'synthetic', 'resources': [], 'unavailable': ['Observation']}))
    for role in ['operator', 'auditor']:
        assert client.get('/staff/clinical/patient-a', headers=headers(tokens, role)).status_code == 403
    response = client.get('/staff/clinical/patient-a', headers=headers(tokens, 'nurse'))
    assert response.status_code == 200 and response.json()['patient_id'] == 'patient-a'
    with closing(connect(db)) as conn:
        assert conn.execute('SELECT COUNT(*) FROM clinical_access_events WHERE patient_id=?', ('patient-a',)).fetchone()[0] == 1


def test_legacy_operator_http_views_do_not_bypass_chart_authority_through_tasks(api, monkeypatch):
    from pydantic import SecretStr

    client, tokens, _, _, _ = api
    legacy = 'legacy-unit-test-' + 'z' * 48
    monkeypatch.setattr(settings, 'staff_api_token', SecretStr(legacy))
    task = client.post('/staff/workflows', headers=headers(tokens), json={'kind': 'medication_review',
                       'payload': {'request': 'Patient requested review'}, 'patient_id': 'patient-a'}).json()
    path = '/staff/workflows/' + task['id']
    revised = client.post(path + '/revise', headers=headers(tokens, 'nurse'), json={'revision': task['revision'],
        'payload': {'request': 'Chart-derived private diagnosis', 'draft': 'Private clinician treatment draft',
                    'sources': ['Private source version']}, 'note': 'Private review note'}).json()
    client.post(path + '/decision', headers=headers(tokens, 'clinician'), json={
        'revision': revised['revision'], 'decision': 'approve', 'note': 'Private approval rationale'})
    h = {'Authorization': 'Bearer ' + legacy}
    for route in [path, '/staff/workflows', '/staff/platform']:
        result = client.get(route, headers=h)
        assert result.status_code == 200
        assert all(value not in result.text for value in ['Chart-derived private diagnosis', 'Private clinician',
                                                         'Private source', 'Private review note', 'Private approval'])
    assert client.get('/staff/clinical/patient-a', headers=h).status_code == 403
    assert client.get(path, headers=h).json()['payload']['request'] == 'Patient requested review'
