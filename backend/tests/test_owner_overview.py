"""Owner projections use real disposable stores; unavailable data is never a zero count."""
import sqlite3
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from app.api.routes import owner_overview
from app.agent.escalation import HumanEscalationQueue
from app.agent.state import SessionState
from app.core.config import settings
from app.db.database import connect
from app.main import app
from app.workflows.auth import StaffIdentityStore
from app.workflows.service import WorkflowService


@pytest.fixture
def overview(db, monkeypatch):
    for key, value in {'database_path': str(db), 'clinic_id': 'owner-test', 'staff_api_token': None,
                       'staff_oidc_issuer': None, 'business_profile': 'clinic', 'workflow_enabled': True,
                       'automation_enabled': False}.items():
        monkeypatch.setattr(settings, key, value)
    identities = StaffIdentityStore(db)
    actor, token = identities.create_user('owner', 'admin', 'owner-test')
    workflows = WorkflowService(db, clinic_id='owner-test')
    monkeypatch.setattr(app.state, 'workflows', workflows, raising=False)
    queue = HumanEscalationQueue(db)
    monkeypatch.setattr(owner_overview, 'human_queue', queue)
    return TestClient(app), {'Authorization': 'Bearer ' + token}, actor, identities, workflows, queue


def metrics(panel):
    return {metric['label']: metric['value'] for metric in panel['metrics']}


def test_full_callback_counts_include_late_priority_and_memory_fallback(overview, db, monkeypatch):
    client, auth, actor, _, _, queue = overview
    with closing(connect(db)) as conn, conn:
        conn.executemany("INSERT INTO escalation_tickets (session_id,reason,urgency,callback_eta,caller,created_at) "
                         "VALUES (?, 'PRIVATE-DETAIL', 'routine', 'soon', '{}', '2026-11-01T09:00:00')",
                         [(f'private-session-{i}',) for i in range(205)])
    ticket = queue.create_ticket(SessionState.new('private-priority-session'), 'PRIVATE-DETAIL', 'urgent')
    monkeypatch.setattr(queue, '_insert', lambda value: None)
    queue.create_ticket(SessionState.new('private-unsaved-session'), 'PRIVATE-DETAIL', 'emergency')
    response = client.get('/staff/overview', headers=auth)
    assert response.status_code == 200 and response.headers['cache-control'] == 'no-store'
    panel = response.json()['callbacks']
    assert metrics(panel) == {'Open callbacks': 207, 'Awaiting acceptance': 207, 'Urgent or emergency': 2}
    assert len(panel['items']) == 5 and panel['items'][0]['id'].startswith('ESC-M')
    assert panel['items'][1]['id'] == ticket['ticket_id']
    assert 'PRIVATE-DETAIL' not in response.text and 'private-' not in response.text
    with closing(connect(db)) as conn:
        assert conn.execute("SELECT actor_id FROM staff_queue_events WHERE action='read'").fetchone()[0] == actor.id


def test_workflow_and_delivery_counts_are_business_scoped_and_do_not_execute(overview, db):
    client, auth, actor, _, service, _ = overview
    request = service.submit(actor, 'billing', {'question': 'PRIVATE-DETAIL'})
    other = WorkflowService(db, clinic_id='other-business')
    other.submit(actor.model_copy(update={'clinic_id': 'other-business'}), 'billing', {'question': 'PRIVATE-DETAIL'})
    with closing(connect(db)) as conn, conn:
        conn.execute("UPDATE workflow_tasks SET status='uncertain' WHERE id=?", (request.id,))
        conn.execute("INSERT INTO automation_jobs (id,clinic_id,source_key,kind,task_id,task_revision,actor_id,due_at,status,evidence) "
                     "VALUES ('JOB-test','owner-test','test-source','reminder',?,1,'owner','2026-11-01','failed','{}')", (request.id,))
        before = conn.execute('SELECT COUNT(*) FROM workflow_events').fetchone()[0]
    response = client.get('/staff/overview', headers=auth)
    data = response.json()
    assert metrics(data['workflows']) == {'Awaiting review': 0, 'Needs verification': 1, 'Failed requests': 0}
    assert metrics(data['delivery'])['Failed deliveries'] == 1
    assert data['delivery']['items'][0]['href'] == '/workbench#request=' + request.id
    assert data['automation_enabled'] is False
    assert 'PRIVATE-DETAIL' not in response.text and 'other-business' not in response.text
    with closing(connect(db)) as conn:
        assert conn.execute('SELECT COUNT(*) FROM workflow_events').fetchone()[0] == before
        assert conn.execute("SELECT status FROM automation_jobs WHERE id='JOB-test'").fetchone()[0] == 'failed'


def test_expired_execution_is_flagged_for_verification_without_claiming_completion(overview, db):
    client, auth, actor, _, service, _ = overview
    request = service.submit(actor, 'billing', {'question': 'Synthetic request'})
    with closing(connect(db)) as conn, conn:
        conn.execute("UPDATE workflow_tasks SET status='running',lease_until='2020-01-01' WHERE id=?", (request.id,))
    data = client.get('/staff/overview', headers=auth).json()
    assert metrics(data['workflows'])['Needs verification'] == 1
    assert data['workflows']['items'][0]['status'] == 'uncertain'
    with closing(connect(db)) as conn:
        assert conn.execute('SELECT status FROM workflow_tasks WHERE id=?', (request.id,)).fetchone()[0] == 'running'


def test_failed_section_remains_unavailable_and_other_sections_survive(overview, monkeypatch):
    client, auth, *_ = overview
    def failed(*args):
        raise sqlite3.OperationalError('PRIVATE driver details')
    monkeypatch.setattr(owner_overview, 'workflows', failed)
    data = client.get('/staff/overview', headers=auth).json()
    assert data['callbacks']['status'] == 'ready' and data['delivery']['status'] == 'ready'
    assert data['workflows']['status'] == 'unavailable' and 'metrics' not in data['workflows']
    assert 'PRIVATE' not in str(data)


def test_workflow_disable_is_explicit(overview, monkeypatch):
    client, auth, *_ = overview
    monkeypatch.setattr(settings, 'workflow_enabled', False)
    data = client.get('/staff/overview', headers=auth).json()
    assert data['callbacks']['status'] == 'ready'
    assert data['workflows']['status'] == data['delivery']['status'] == 'disabled'
    assert 'metrics' not in data['workflows']


def test_no_anonymous_auditor_revoked_or_cross_business_access(overview):
    client, _, _, identities, *_ = overview
    assert client.get('/staff/overview').status_code == 401
    for identity, role, business, expected in [('audit', 'auditor', 'owner-test', 403),
                                                ('foreign', 'admin', 'other-business', 404),
                                                ('revoked', 'operator', 'owner-test', 401)]:
        actor, token = identities.create_user(identity, role, business)
        if identity == 'revoked':
            identities.revoke(actor.id, business)
        response = client.get('/staff/overview', headers={'Authorization': 'Bearer ' + token})
        assert response.status_code == expected
        assert 'callbacks' not in response.json()
