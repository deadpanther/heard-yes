"""Signed inbound SMS consent with real storage/auth and scripted outbound effects."""
import json
from contextlib import closing
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from twilio.request_validator import RequestValidator

from app.core.config import Settings, settings
from app.core.checks import config_errors
from app.db.database import connect
from app.ehr.sqlite import SqliteEhr
from app.integrations.twilio_webhook import compute_signature
from app.main import app
from app.workflows.auth import StaffIdentityStore
from app.workflows.automation import Automation
from app.workflows.models import Actor, WorkflowError
from app.workflows.service import WorkflowService
from app.workflows.sms_consent import SmsConsent, action_for

URL = 'https://clinic.test/api/webhooks/twilio/inbound'
TOKEN = 'offline-twilio-webhook-test-token'
ACCOUNT = 'AC' + 'a' * 32
SENDER = '+15550100001'
CLINIC = '+15550100000'


class Hub:
    def __init__(self):
        self.calls = []

    def dispatch(self, connector, payload, key):
        self.calls.append((connector, payload, key))
        return {'provider': 'twilio', 'external_id': 'offline-receipt', 'status': 'accepted', 'summary': 'Scripted acceptance only'}


@pytest.fixture
def sms(db, monkeypatch):
    for name, value in {'database_path': str(db), 'clinic_id': 'default', 'clinic_timezone': 'UTC',
        'workflow_enabled': True, 'automation_enabled': True, 'twilio_inbound_callback_url': URL,
        'twilio_auth_token': SecretStr(TOKEN), 'twilio_account_sid': ACCOUNT, 'twilio_from': CLINIC,
        'staff_api_token': None}.items():
        monkeypatch.setattr(settings, name, value)
    staff = StaffIdentityStore(db)
    actor, token = staff.create_user('alice', 'operator')
    clock = [datetime(2026, 11, 10, 8, tzinfo=UTC)]
    service = WorkflowService(db, hub=Hub(), clock=lambda: clock[0])
    monkeypatch.setattr(app.state, 'workflows', service, raising=False)
    return TestClient(app), service, actor, token, clock


def message(sms, patient=None, recipient=SENDER):
    service, actor = sms[1:3]
    task = service.submit(actor, 'communication', {'connector_id': 'twilio.sms', 'recipient': recipient,
        'body': 'Exact approved reminder', 'consent': True, 'appointment_id': 'APT-90001',
        'start_time': '2026-11-10T10:00:00Z', 'end_time': '2026-11-10T10:30:00Z'}, patient_id=patient)
    return service.decide(actor, task.id, task.revision)


def sid(number):
    return 'SM' + f'{number:032x}'


def post(sms, number=1, body='STOP', *, token=TOKEN, signature_url=URL, **fields):
    params = {'MessageSid': sid(number), 'AccountSid': ACCOUNT, 'From': SENDER, 'To': CLINIC, 'Body': body, **fields}
    signature = compute_signature(token, signature_url, params.items())
    assert token != TOKEN or signature_url != URL or signature == RequestValidator(TOKEN).compute_signature(URL, params)
    return sms[0].post('/webhooks/twilio/inbound', content=urlencode(params), headers={
        'Content-Type': 'application/x-www-form-urlencoded', 'X-Twilio-Signature': signature})


def test_stop_blocks_shared_numbers_and_patientless_alerts_after_restart(sms, db):
    tasks = [message(sms, patient) for patient in [None, 'PAT-1001', 'PAT-1002']]
    response = post(sms)
    assert response.status_code == 200 and response.text == '<Response/>'
    restored = WorkflowService(db, hub=sms[1].hub)
    for task in tasks:
        with pytest.raises(WorkflowError, match='suppressed'):
            restored.execute(sms[2], task.id, task.revision)
    assert not sms[1].hub.calls


def test_signed_stop_is_private_idempotent_and_not_dependent_on_ehr_lookup(sms, db, caplog):
    secret_body = 'Private message that the provider classified as an opt-out'
    assert post(sms, body=secret_body, OptOutType='STOP', NumMedia='0').status_code == 200
    assert post(sms, body=secret_body, OptOutType='STOP', NumMedia='0').status_code == 200
    with closing(connect(db)) as conn:
        events = [dict(row) for row in conn.execute('SELECT * FROM sms_inbound_events')]
        preferences = [dict(row) for row in conn.execute('SELECT * FROM sms_recipient_preferences')]
    assert len(events) == len(preferences) == 1
    assert SENDER not in json.dumps(events + preferences) and secret_body not in json.dumps(events)
    assert SENDER not in caplog.text and secret_body not in caplog.text


@pytest.mark.parametrize('fields', [{'AccountSid': 'AC'+'b'*32}, {'To': '+15550109999'}, {'From': 'whatsapp:'+SENDER}, {'MessageSid': 'bad'}])
def test_authenticated_but_wrong_scope_or_invalid_identifiers_are_refused(sms, fields):
    assert post(sms, **fields).status_code in {403, 422}
    assert not SmsConsent(sms[1]).preference(SENDER)['recipient_suppressed']


def test_signature_url_content_type_and_duplicate_fields_are_checked(sms):
    assert post(sms, token='wrong').status_code == 403
    assert post(sms, signature_url='https://attacker.test/inbound').status_code == 403
    assert sms[0].post('/webhooks/twilio/inbound', json={'Body': 'STOP'}).status_code == 415
    params = [('MessageSid', sid(1)), ('AccountSid', ACCOUNT), ('From', SENDER), ('From', '+15550100009'), ('To', CLINIC), ('Body', 'STOP')]
    response = sms[0].post('/webhooks/twilio/inbound', content=urlencode(params), headers={
        'Content-Type': 'application/x-www-form-urlencoded', 'X-Twilio-Signature': compute_signature(TOKEN, URL, params)})
    assert response.status_code == 422


def test_start_only_requests_review_and_replays_cannot_change_later_consent(sms):
    task = message(sms)
    consent = SmsConsent(sms[1])
    post(sms, 1)
    post(sms, 2, 'START')
    preference = consent.for_task(sms[2], task.id, task.revision)
    assert preference['recipient_suppressed'] and preference['sms_resume_requested']
    consent.resume(sms[2], task.id, task.revision, sid(1), 'Verified the latest provider stop and caller resumption request.')
    assert not consent.preference(SENDER)['recipient_suppressed']
    post(sms, 1)  # replay of a stop already covered by the staff verification
    assert not consent.preference(SENDER)['recipient_suppressed']
    post(sms, 3)  # a new stop always wins
    post(sms, 2, 'START')  # replay of an older, already-processed START cannot reset its flag
    assert consent.preference(SENDER)['recipient_suppressed']
    assert not consent.preference(SENDER)['sms_resume_requested']
    post(sms, 4, 'START')
    with pytest.raises(WorkflowError, match='latest SMS stop'):
        consent.resume(sms[2], task.id, task.revision, sid(1), 'Stale confirmation must fail')


def test_resumption_is_personal_revision_bound_and_does_not_clear_patient_opt_out(sms, monkeypatch):
    task = message(sms, 'PAT-1001')
    consent = SmsConsent(sms[1])
    post(sms, 1)
    post(sms, 2, 'START')
    for actor in [Actor(id='legacy-operator', role='operator'), Actor(id='auditor', role='auditor'), Actor(id='alice', role='operator', clinic_id='other')]:
        with pytest.raises(WorkflowError):
            consent.resume(actor, task.id, task.revision, sid(1), 'Cannot override scope')
    with pytest.raises(WorkflowError, match='changed'):
        consent.resume(sms[2], task.id, task.revision + 1, sid(1), 'Cannot override revision')
    automation = Automation(sms[1], None)
    automation.set_preference(sms[2], 'PAT-1001', 'twilio.sms', True, 'Separate patient opt-out')
    headers = {'Authorization': 'Bearer '+sms[3]}
    assert sms[0].get(f'/staff/workflows/{task.id}/sms-preference?revision={task.revision}', headers=headers).json()['recipient_suppressed']
    resumed = sms[0].post(f'/staff/workflows/{task.id}/sms-resume', headers=headers,
        json={'revision': task.revision, 'stop_event_id': sid(1), 'note': 'Verified recent request and provider history.'})
    assert resumed.status_code == 200 and not resumed.json()['recipient_suppressed']
    assert sms[1].get(sms[2], task.id).revision == task.revision
    with pytest.raises(WorkflowError, match='opted out'):
        sms[1].execute(sms[2], task.id, task.revision)
    assert not sms[1].hub.calls


def test_pending_reminder_cancelled_and_stop_during_validation_fences_dispatch(sms, db, monkeypatch):
    with closing(connect(db)) as conn, conn:
        conn.execute("INSERT INTO appointments(app_id,patient_id,doc_id,start_time,end_time,location,status,created_at) "
                     "VALUES ('APT-90001','PAT-1001','DOC-001','2026-11-10T10:00:00','2026-11-10T10:30:00','Synthetic office','scheduled','2026-11-01')")
    task = message(sms, 'PAT-1001')
    automation = Automation(sms[1], SqliteEhr(db))
    job = automation.schedule(sms[2], task.id, task.revision, sms[4][0]+timedelta(minutes=10))
    post(sms)
    assert automation.jobs(sms[2])[0]['id'] == job['id'] and automation.jobs(sms[2])[0]['status'] == 'cancelled'
    with pytest.raises(WorkflowError, match='suppressed'):
        automation.schedule(sms[2], task.id, task.revision, sms[4][0]+timedelta(minutes=10))
    # A new number exercises the race after job claim but before workflow execution claim.
    second = message(sms, 'PAT-1001', '+15550100002')
    automation.schedule(sms[2], second.id, second.revision, sms[4][0]+timedelta(minutes=10))
    read = automation.ehr.appointment
    def stop_during_read(reference):
        post(sms, 2, From='+15550100002')
        return read(reference)
    monkeypatch.setattr(automation.ehr, 'appointment', stop_during_read)
    sms[4][0] += timedelta(minutes=10)
    automation.run_due()
    assert not sms[1].hub.calls


def test_disabled_workflows_still_accept_configured_suppression_and_unconfigured_callback_is_off(sms, monkeypatch):
    monkeypatch.setattr(settings, 'workflow_enabled', False)
    assert post(sms).status_code == 200
    monkeypatch.setattr(settings, 'twilio_inbound_callback_url', None)
    assert post(sms).status_code == 404


def test_classification_is_exact_and_advanced_provider_type_is_authoritative():
    assert action_for(None, ' stop ') == 'STOP'
    assert action_for(None, 'please stop my medicine') is None
    assert action_for('STOP', 'localized provider keyword') == 'STOP'
    assert action_for('HELP', 'STOP') is None
    assert action_for(None, 'YES') is None


def test_inbound_callback_configuration_requires_secure_complete_scope():
    config = Settings(_env_file=None, twilio_inbound_callback_url=URL)
    assert any('TWILIO_ACCOUNT_SID' in error for error in config_errors(config))
    config = Settings(_env_file=None, twilio_inbound_callback_url='http://clinic.test/inbound',
                      twilio_auth_token='offline', twilio_account_sid=ACCOUNT, twilio_from=CLINIC)
    assert any('HTTPS' in error for error in config_errors(config))
