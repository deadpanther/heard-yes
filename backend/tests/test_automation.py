"""Drive durable reminder and alert behavior with a real SQLite EHR and scripted delivery."""
import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.agent.escalation import HumanEscalationQueue
from app.agent.state import SessionState
from app.core.config import settings
from app.db.database import connect
from app.ehr.sqlite import SqliteEhr
from app.main import app
from app.workflows.auth import StaffIdentityStore
from app.workflows.automation import Automation
from app.workflows.models import Actor, WorkflowError
from app.ehr import EhrError
from app.workflows.service import WorkflowService


class Hub:
    def __init__(self):
        self.calls = []
        self.action = None

    def dispatch(self, connector, payload, key):
        self.calls.append((connector, payload, key))
        if self.action:
            return self.action()
        return {'provider': 'sandbox', 'external_id': 'test-receipt', 'status': 'sandboxed', 'summary': 'No message sent.'}


@pytest.fixture
def ops(db, monkeypatch):
    monkeypatch.setattr(settings, 'database_path', str(db))
    monkeypatch.setattr(settings, 'clinic_id', 'default')
    monkeypatch.setattr(settings, 'clinic_timezone', 'UTC')
    monkeypatch.setattr(settings, 'automation_enabled', True)
    monkeypatch.setattr(settings, 'workflow_enabled', True)
    monkeypatch.setattr(settings, 'staff_alerts_enabled', False)
    monkeypatch.setattr(settings, 'staff_api_token', None)
    store = StaffIdentityStore(db)
    actor, token = store.create_user('alice', 'operator')
    clock = [datetime(2026, 11, 10, 8, tzinfo=UTC)]
    with closing(connect(db)) as conn, conn:
        conn.execute("INSERT INTO appointments(app_id,patient_id,doc_id,start_time,end_time,location,status,created_at) "
                     "VALUES ('APT-80001','PAT-1001','DOC-001','2026-11-10T10:00:00','2026-11-10T10:30:00','Synthetic office','scheduled','2026-11-01')")
    hub = Hub()
    workflows = WorkflowService(db, hub=hub, clock=lambda: clock[0])
    automation = Automation(workflows, SqliteEhr(db))
    return automation, workflows, hub, actor, token, clock, store


def approved(ops, **fields):
    automation, workflows, hub, actor, token, clock, store = ops
    task = workflows.submit(actor, 'communication', {'connector_id': 'sandbox.message', 'recipient': 'synthetic-recipient',
        'body': 'The exact reviewed appointment reminder.', 'consent': True, 'appointment_id': 'APT-80001',
        'start_time': '2026-11-10T10:00:00Z', 'end_time': '2026-11-10T10:30:00Z', **fields}, patient_id='PAT-1001')
    return workflows.decide(actor, task.id, task.revision)


def schedule(ops, task):
    return ops[0].schedule(ops[3], task.id, task.revision, ops[5][0] + timedelta(minutes=10))


def test_scheduled_delivery_survives_restart_and_is_sent_only_once(ops, db):
    task = approved(ops)
    job = schedule(ops, task)
    assert schedule(ops, task)['id'] == job['id']
    assert ops[0].run_due() == 0 and not ops[2].calls
    with pytest.raises(WorkflowError, match='managed by automation'):
        ops[1].execute(ops[3], task.id, task.revision)
    ops[5][0] += timedelta(minutes=10)
    restored = Automation(WorkflowService(db, hub=ops[2], clock=lambda: ops[5][0]), SqliteEhr(db))
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(lambda _: restored.run_due(), range(2)))
    assert len(ops[2].calls) == 1
    assert restored.jobs(ops[3])[0]['status'] == 'completed'
    assert restored.run_due() == 0


@pytest.mark.parametrize('problem', ['appointment_cancelled', 'appointment_changed', 'revoked', 'expired', 'edited', 'opted_out'])
def test_obsolete_or_unauthorized_reminders_stop_before_dispatch(ops, db, problem):
    task = approved(ops)
    schedule(ops, task)
    if problem.startswith('appointment_'):
        with closing(connect(db)) as conn, conn:
            if problem == 'appointment_cancelled':
                conn.execute("UPDATE appointments SET status='cancelled' WHERE app_id='APT-80001'")
            else:
                conn.execute("UPDATE appointments SET start_time='2026-11-10T11:00:00' WHERE app_id='APT-80001'")
    elif problem == 'revoked':
        ops[6].revoke('alice')
    elif problem == 'edited':
        ops[1].revise(ops[3], task.id, task.revision, {**task.payload, 'body': 'Changed wording'})
    elif problem == 'opted_out':
        ops[0].set_preference(ops[3], 'PAT-1001', 'sandbox.message', True, 'Patient requested no reminders')
    ops[5][0] += timedelta(hours=2) if problem == 'expired' else timedelta(minutes=10)
    ops[0].run_due()
    assert not ops[2].calls and ops[0].jobs(ops[3])[0]['status'] == 'cancelled'


def test_cancelled_job_does_not_run_and_channel_opt_out_also_blocks_manual_send(ops):
    task = approved(ops)
    job = schedule(ops, task)
    ops[0].cancel(ops[3], job['id'])
    ops[0].set_preference(ops[3], 'PAT-1001', 'sandbox.message', True, 'Patient request')
    with pytest.raises(WorkflowError, match='opted out'):
        ops[1].execute(ops[3], task.id, task.revision)
    ops[0].set_preference(ops[3], 'PAT-1001', 'sandbox.message', False, 'Patient explicitly renewed consent')
    assert ops[1].execute(ops[3], task.id, task.revision).status == 'completed'
    assert len(ops[2].calls) == 1


def test_worker_timeout_never_replays_an_uncertain_effect(ops):
    task = approved(ops)
    schedule(ops, task)
    ops[5][0] += timedelta(minutes=10)
    ops[2].action = lambda: (_ for _ in ()).throw(TimeoutError('synthetic provider timeout'))
    ops[0].run_due()
    assert ops[0].jobs(ops[3])[0]['status'] == 'uncertain'
    ops[5][0] += timedelta(hours=1)
    ops[0].run_due()
    assert len(ops[2].calls) == 1


def test_expired_job_claim_fences_a_worker_delayed_before_dispatch(ops, db, monkeypatch):
    task = approved(ops)
    schedule(ops, task)
    ops[5][0] += timedelta(minutes=10)
    original = ops[1].execute
    def delayed(*args, **kwargs):
        ops[5][0] += timedelta(minutes=4)
        return original(*args, **kwargs)
    monkeypatch.setattr(ops[1], 'execute', delayed)
    ops[0].run_due()
    assert not ops[2].calls


def test_opt_out_and_revocation_during_ehr_read_are_rechecked_at_the_execution_claim(ops, monkeypatch):
    task = approved(ops)
    schedule(ops, task)
    read = ops[0].ehr.appointment
    def read_and_revoke(reference):
        ops[6].revoke('alice')
        return read(reference)
    monkeypatch.setattr(ops[0].ehr, 'appointment', read_and_revoke)
    ops[5][0] += timedelta(minutes=10)
    ops[0].run_due()
    assert not ops[2].calls


def test_late_receipt_stays_uncertain_after_a_crash_lease(ops, db):
    task = approved(ops)
    schedule(ops, task)
    ops[5][0] += timedelta(minutes=10)
    def late():
        ops[5][0] += timedelta(minutes=4)
        ops[1].get(ops[3], task.id)  # recover the workflow execution lease
        return {'provider': 'sandbox', 'external_id': 'late-1', 'status': 'sandboxed', 'summary': 'Late response'}
    ops[2].action = late
    ops[0].run_due()
    assert ops[0].jobs(ops[3])[0]['status'] == 'uncertain'
    assert any(event.action == 'late_receipt' for event in ops[1].get(ops[3], task.id).events)


def test_staff_alert_policy_uses_generic_messages_and_acknowledgement_stops_overdue_alerts(ops, db, monkeypatch):
    monkeypatch.setattr(settings, 'staff_alerts_enabled', True)
    monkeypatch.setattr(settings, 'staff_alert_recipient', 'synthetic-staff@example.test')
    queue = HumanEscalationQueue(db)
    ticket = queue.create_ticket(SessionState.new('private-caller-session'), 'Private medical reason', 'routine')
    # Ticket creation uses the clinic clock; pin the synthetic fixture to the worker clock.
    with closing(connect(db)) as conn, conn:
        conn.execute('UPDATE escalation_tickets SET created_at=?', (ops[5][0].replace(tzinfo=None).isoformat(),))
    ops[0].run_due()
    assert len(ops[2].calls) == 1
    assert 'private' not in str(ops[2].calls).lower()
    assert ticket['ticket_id'] in ops[2].calls[0][1]['body']
    ops[0].run_due()
    assert len(ops[2].calls) == 1
    queue.acknowledge(ticket['ticket_id'], ops[3].id, 'default')
    ops[5][0] += timedelta(days=2)
    ops[0].run_due()
    assert len(ops[2].calls) == 1


def test_new_and_overdue_staff_alerts_are_distinct_and_policy_change_stops_waiting_jobs(ops, db, monkeypatch):
    monkeypatch.setattr(settings, 'staff_alerts_enabled', True)
    monkeypatch.setattr(settings, 'staff_alert_recipient', 'synthetic-staff@example.test')
    HumanEscalationQueue(db).create_ticket(SessionState.new('s'), 'private', 'routine')
    with closing(connect(db)) as conn, conn:
        conn.execute('UPDATE escalation_tickets SET created_at=?', (ops[5][0].replace(tzinfo=None).isoformat(),))
    ops[0].run_due()
    ops[5][0] += timedelta(days=2)
    ops[0].discover_alerts()
    monkeypatch.setattr(settings, 'staff_alert_recipient', 'changed@example.test')
    ops[0].run_due()
    assert len(ops[2].calls) == 1
    assert {job['status'] for job in ops[0].jobs(ops[3])} == {'cancelled', 'completed'}


def test_staff_queue_personal_access_acknowledgement_revocation_and_audit(ops, db):
    client = TestClient(app)
    ticket = HumanEscalationQueue(db).create_ticket(SessionState.new('private-session'), 'Synthetic concern', 'routine')
    headers = {'Authorization': 'Bearer ' + ops[4]}
    assert client.get('/staff/tickets', headers=headers).status_code == 200
    acknowledged = client.post(f"/staff/tickets/{ticket['ticket_id']}/acknowledge", headers=headers, json={"revision": 1})
    assert acknowledged.status_code == 200 and acknowledged.json()['acknowledged_by'] == 'alice'
    assert 'private-session' not in acknowledged.text
    with closing(connect(db)) as conn:
        assert [row[0] for row in conn.execute('SELECT action FROM staff_queue_events')] == ['read', 'acknowledged']
    ops[6].revoke('alice')
    assert client.get('/staff/tickets', headers=headers).status_code == 404


def test_api_schedule_is_scoped_validated_and_personal(ops, monkeypatch):
    monkeypatch.setattr(app.state, 'workflows', ops[1], raising=False)
    monkeypatch.setattr(app.state, 'automation', ops[0], raising=False)
    client = TestClient(app)
    task = approved(ops)
    path = f'/staff/workflows/{task.id}/schedule'
    headers = {'Authorization': 'Bearer ' + ops[4]}
    assert client.post(path, headers=headers, json={'revision': task.revision, 'due_at': '2026-11-10T08:10:00'}).status_code == 422
    response = client.post(path, headers=headers, json={'revision': task.revision, 'due_at': '2026-11-10T08:10:00Z'})
    assert response.status_code == 200 and response.json()['status'] == 'scheduled'
    assert client.get('/staff/automation/jobs', headers=headers).json()['jobs'][0]['id'] == response.json()['id']
    other, token = ops[6].create_user('other', 'operator', 'other-clinic')
    assert client.post(path, headers={'Authorization': 'Bearer '+token}, json={'revision': task.revision, 'due_at': '2026-11-10T08:10:00Z'}).status_code == 404
    assert client.post(path, headers=headers, json={'revision': task.revision, 'due_at': '2026-11-10T08:10:00Z', 'actor': {'role': 'admin'}}).status_code == 422


def test_appointment_change_before_scheduling_requires_new_approved_times(ops, db):
    task = approved(ops)
    with closing(connect(db)) as conn, conn:
        conn.execute("UPDATE appointments SET start_time='2026-11-10T11:00:00' WHERE app_id='APT-80001'")
    with pytest.raises(WorkflowError, match='matching appointment'):
        schedule(ops, task)


def test_alert_discovery_does_not_starve_tickets_beyond_the_first_batch(ops, db, monkeypatch):
    monkeypatch.setattr(settings, 'staff_alerts_enabled', True)
    monkeypatch.setattr(settings, 'staff_alert_recipient', 'synthetic-staff@example.test')
    queue = HumanEscalationQueue(db)
    for n in range(201):
        queue.create_ticket(SessionState.new(f's-{n}'), 'private', 'routine')
    with closing(connect(db)) as conn, conn:
        conn.execute('UPDATE escalation_tickets SET created_at=?', (ops[5][0].replace(tzinfo=None).isoformat(),))
    ops[0].discover_alerts()
    ops[0].discover_alerts()
    assert len(ops[0].jobs(ops[3])) == 200  # API page cap; the database still contains all 201 jobs.
    with closing(connect(db)) as conn:
        assert conn.execute('SELECT COUNT(*) FROM automation_jobs').fetchone()[0] == 201


def test_alert_policy_change_after_crash_before_job_creation_does_not_block_reminders(ops, db, monkeypatch):
    monkeypatch.setattr(settings, 'staff_alerts_enabled', True)
    monkeypatch.setattr(settings, 'staff_alert_recipient', 'original@example.test')
    HumanEscalationQueue(db).create_ticket(SessionState.new('s'), 'private', 'routine')
    with closing(connect(db)) as conn, conn:
        conn.execute('UPDATE escalation_tickets SET created_at=?', (ops[5][0].replace(tzinfo=None).isoformat(),))
    insert = ops[0]._insert
    monkeypatch.setattr(ops[0], '_insert', lambda *a, **kw: (_ for _ in ()).throw(WorkflowError('Crash before job insertion')))
    ops[0].discover_alerts()
    monkeypatch.setattr(ops[0], '_insert', insert)
    monkeypatch.setattr(settings, 'staff_alert_recipient', 'changed@example.test')
    task = approved(ops)
    schedule(ops, task)
    ops[5][0] += timedelta(minutes=10)
    ops[0].run_due()
    assert len(ops[2].calls) == 1
    assert ops[2].calls[0][1]['body'] == 'The exact reviewed appointment reminder.'


def test_dst_ticket_produces_review_alert_without_stalling_due_reminders(ops, db, monkeypatch):
    monkeypatch.setattr(settings, 'clinic_timezone', 'America/New_York')
    monkeypatch.setattr(settings, 'staff_alerts_enabled', True)
    monkeypatch.setattr(settings, 'staff_alert_recipient', 'synthetic-staff-inbox')
    task = approved(ops, start_time='2026-11-10T15:00:00Z', end_time='2026-11-10T15:30:00Z')
    schedule(ops, task)
    HumanEscalationQueue(db).create_ticket(SessionState.new('s'), 'private', 'routine')
    with closing(connect(db)) as conn, conn:
        conn.execute("UPDATE escalation_tickets SET created_at='2026-11-01T01:30:00'")
    ops[5][0] += timedelta(minutes=10)
    ops[0].run_due()
    assert ops[1].get(ops[3], task.id).status == 'completed'
    assert any('time-review' in payload['body'] for _, payload, _ in ops[2].calls)


def test_preclaim_ehr_failure_is_failed_and_does_not_block_manual_recovery(ops, monkeypatch):
    task = approved(ops)
    schedule(ops, task)
    monkeypatch.setattr(ops[0].ehr, 'appointment', lambda _: (_ for _ in ()).throw(EhrError('Source unavailable')))
    ops[5][0] += timedelta(minutes=10)
    ops[0].run_due()
    assert ops[0].jobs(ops[3])[0]['status'] == 'failed' and not ops[2].calls
    assert ops[1].execute(ops[3], task.id, task.revision).status == 'completed'


def test_uncertain_job_without_execution_claim_can_be_closed_and_recovered(ops, db):
    task = approved(ops)
    job = schedule(ops, task)
    with closing(connect(db)) as conn, conn:
        conn.execute("UPDATE automation_jobs SET status='running',claim='old',lease_until=? WHERE id=?",
                     ((ops[5][0] - timedelta(seconds=1)).isoformat(), job['id']))
    ops[0].run_due()
    assert ops[0].jobs(ops[3])[0]['status'] == 'uncertain'
    with pytest.raises(WorkflowError, match='managed by automation'):
        ops[1].execute(ops[3], task.id, task.revision)
    closed = ops[0].close_uncertain(ops[3], job['id'], 'Verified no workflow execution was claimed and no provider request exists.')
    assert closed['status'] == 'closed'
    assert ops[1].execute(ops[3], task.id, task.revision).status == 'completed'


def test_uncertain_send_requires_workflow_reconciliation_and_old_job_does_not_block_new_revision(ops):
    task = approved(ops)
    job = schedule(ops, task)
    ops[2].action = lambda: (_ for _ in ()).throw(TimeoutError('Synthetic uncertainty'))
    ops[5][0] += timedelta(minutes=10)
    ops[0].run_due()
    with pytest.raises(WorkflowError, match='Reconcile the linked workflow'):
        ops[0].close_uncertain(ops[3], job['id'], 'Incomplete check')
    current = ops[1].get(ops[3], task.id)
    checked = ops[1].reconcile(ops[3], task.id, current.revision, 'failed', 'provider-check-1', 'Verified no message was accepted.')
    again = ops[1].decide(ops[3], task.id, checked.revision)
    ops[2].action = None
    assert ops[1].execute(ops[3], task.id, again.revision).status == 'completed'
    assert ops[0].close_uncertain(ops[3], job['id'], 'Provider check and explicit recovery complete.')['status'] == 'closed'


def test_legacy_shared_actor_is_never_personal_even_if_an_old_enrollment_exists(ops, db):
    with pytest.raises(WorkflowError):
        ops[6].create_user('legacy-operator', 'operator')
    with closing(connect(db)) as conn, conn:
        conn.execute("INSERT INTO workflow_staff(id,clinic_id,role,created_at) VALUES ('legacy-operator','default','operator','2026-11-01')")
    legacy = Actor(id='legacy-operator', role='operator')
    task = approved(ops)
    with pytest.raises(WorkflowError, match='personal staff identity'):
        ops[0].schedule(legacy, task.id, task.revision, ops[5][0] + timedelta(minutes=10))
    with pytest.raises(WorkflowError, match='personal staff identity'):
        ops[0].set_preference(legacy, 'PAT-1001', 'sandbox.message', False, 'Cannot attest with shared identity')


def test_audit_records_only_real_ownership_and_resolution_changes(ops, db):
    queue = HumanEscalationQueue(db)
    ticket = queue.create_ticket(SessionState.new('s'), 'private', 'routine')['ticket_id']
    queue.acknowledge(ticket, 'alice', 'default')
    assert queue.acknowledge(ticket, 'bob', 'default')['acknowledged_by'] == 'alice'
    queue.resolve(ticket, actor_id='alice')
    queue.acknowledge(ticket, 'carol', 'default')
    queue.resolve(ticket, actor_id='carol')
    with closing(connect(db)) as conn:
        events = [tuple(row) for row in conn.execute('SELECT actor_id,action FROM staff_queue_events')]
    assert events == [('alice', 'acknowledged'), ('alice', 'resolved')]


def test_memory_fallback_ticket_changes_are_audited_when_storage_recovers(ops, db, monkeypatch):
    queue = HumanEscalationQueue(db)
    monkeypatch.setattr(queue, '_insert', lambda _: None)
    ticket = queue.create_ticket(SessionState.new('s'), 'private', 'routine')['ticket_id']
    assert ticket.startswith('ESC-M')
    assert queue.acknowledge(ticket, 'alice', 'default')['acknowledged_by'] == 'alice'
    queue.acknowledge(ticket, 'bob', 'default')
    assert queue.resolve(ticket, actor_id='alice')['status'] == 'resolved'
    queue.resolve(ticket, actor_id='bob')
    with closing(connect(db)) as conn:
        assert conn.execute('SELECT COUNT(*) FROM staff_queue_events').fetchone()[0] == 2


def test_cancelled_schedule_is_not_reported_as_scheduled_again(ops):
    task = approved(ops)
    job = schedule(ops, task)
    schedule(ops, task)
    assert sum(event.action == 'reminder_scheduled' for event in ops[1].get(ops[3], task.id).events) == 1
    ops[0].cancel(ops[3], job['id'])
    with pytest.raises(WorkflowError, match='closed delivery job'):
        schedule(ops, task)


def test_uncertain_job_close_endpoint_is_personal_and_never_resends(ops, db, monkeypatch):
    monkeypatch.setattr(app.state, 'workflows', ops[1], raising=False)
    monkeypatch.setattr(app.state, 'automation', ops[0], raising=False)
    task = approved(ops)
    job = schedule(ops, task)
    with closing(connect(db)) as conn, conn:
        conn.execute("UPDATE automation_jobs SET status='uncertain' WHERE id=?", (job['id'],))
    client = TestClient(app)
    headers = {'Authorization': 'Bearer ' + ops[4]}
    path = f"/staff/automation/jobs/{job['id']}/close"
    assert client.post(path, headers=headers, json={'note': ''}).status_code == 422
    response = client.post(path, headers=headers, json={'note': 'Verified the execution was never claimed.'})
    assert response.status_code == 200 and response.json()['status'] == 'closed'
    assert not ops[2].calls


def test_staff_alerts_can_use_a_reviewed_plugin_connector_and_startup_refuses_a_bad_pairing(ops, db, monkeypatch):
    from types import SimpleNamespace

    import httpx
    import webhook_connectors

    from app.integrations import IntegrationHub

    posts = []

    def slack(request):
        posts.append(request)
        return httpx.Response(200, text='ok')

    hub = IntegrationHub(SimpleNamespace(integration_timeout_seconds=2, integration_plugin_modules=[]))
    url = 'https://hooks.slack.com/services/T00000000/B00000000/' + 'x' * 24
    webhook_connectors.register_integrations(hub, environ={'SLACK_WEBHOOK_URL': url}, transport=httpx.MockTransport(slack))
    assert hub.staff_alert_problem('slack.webhook', 'configured-webhook') is None
    assert 'STAFF_ALERT_RECIPIENT' in hub.staff_alert_problem('slack.webhook', '#front-desk')
    assert 'settings are missing' in hub.staff_alert_problem('webhook.signed', 'configured-webhook')
    for other in ('google.calendar', 'phone.call', 'clinical.erx', 'vendor.unknown'):
        assert 'STAFF_ALERT_CONNECTOR' in hub.staff_alert_problem(other, 'configured-webhook')
    assert hub.staff_alert_problem('smtp.email', 'staff@example.test') is None

    monkeypatch.setattr(settings, 'staff_alerts_enabled', True)
    monkeypatch.setattr(settings, 'staff_alert_connector', 'slack.webhook')
    monkeypatch.setattr(settings, 'staff_alert_recipient', 'configured-webhook')
    workflows = WorkflowService(db, hub=hub, clock=lambda: ops[5][0])
    automation = Automation(workflows, SqliteEhr(db))
    ticket = HumanEscalationQueue(db).create_ticket(SessionState.new('private-caller-session'), 'Private medical reason', 'urgent')
    with closing(connect(db)) as conn, conn:
        conn.execute('UPDATE escalation_tickets SET created_at=?', (ops[5][0].replace(tzinfo=None).isoformat(),))
    automation.run_due()
    assert len(posts) == 1 and str(posts[0].url) == url
    text = json.loads(posts[0].content)['text']
    assert ticket['ticket_id'] in text and 'private' not in text.lower()
    automation.run_due()
    assert len(posts) == 1  # one alert per ticket stage, never resent
