"""Provider-free owner release journey. Run through the isolated rehearsal launcher only."""
import json
import os
import sys
from datetime import datetime
from pathlib import Path


def main() -> int:
    from app.pilot.isolation import child_environment, check
    workdir = Path.cwd().resolve()
    if os.environ.get('PILOT_REHEARSAL_WORKDIR') != str(workdir) or any(workdir.iterdir()):
        print(json.dumps({'report': 'owner-release-rehearsal', 'result': 'refused', 'synthetic_only': True}))
        return 2
    os.environ.update(child_environment(workdir))
    os.environ.update(AGENT_MODEL='demo', SUPERVISOR_MODEL='demo', SCHEDULING_MODEL='demo', TRIAGE_MODEL='demo')
    from app.core.config import settings
    if check(settings, workdir):
        print(json.dumps({'report': 'owner-release-rehearsal', 'result': 'refused', 'synthetic_only': True}))
        return 2
    from contextlib import closing
    from fastapi.testclient import TestClient
    from app.agent.escalation import human_queue
    from app.agent.state import SessionState
    from app.db.database import connect, init_db
    from app.ehr.port import SlotUnavailable
    from app.main import app
    from app.workflows.auth import StaffIdentityStore

    report = {'report': 'owner-release-rehearsal', 'version': 1, 'result': 'pass', 'synthetic_only': True,
              'gates': [], 'not_validated': ['live model/speech providers', 'vendor FHIR/calendar behavior',
                                          'real external delivery', 'clinical use', 'browser layout']}
    current = 'isolated_setup'
    def passed(name):
        report['gates'].append({'name': name, 'status': 'passed'})
    try:
        init_db()
        identities = StaffIdentityStore()
        _, owner = identities.create_user('synthetic-owner', 'admin', settings.clinic_id)
        with TestClient(app) as client:
            def get(path, token=None, status=200):
                response = client.get(path, headers={'Authorization': 'Bearer ' + token} if token else {})
                assert response.status_code == status
                return response.json()
            def post(path, token, body, status=200):
                response = client.post(path, headers={'Authorization': 'Bearer ' + token}, json=body)
                assert response.status_code == status
                return response.json()
            current = 'staff_enrollment_and_scope'
            get('/staff/overview', status=401)
            added = post('/staff/team/members', owner, {'staff_id': 'synthetic-desk', 'role': 'operator'}, 201)
            desk = added['issued_token']
            get('/staff/team', desk, 403)
            get('/staff/overview', desk)
            passed(current)

            current = 'scripted_preview_and_immutable_restore'
            configuration = get('/staff/agent-config', owner)['configuration']
            configuration['workspace'] = {'industry': 'clinic', 'name': 'Synthetic Harbor',
                                          'hours': 'Monday 9 AM to 5 PM', 'address': '10 Synthetic Lane'}
            configuration['greeting'] = 'Welcome to Synthetic Harbor.'
            with closing(connect()) as conn:
                before = [conn.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]
                          for table in ('appointments', 'escalation_tickets', 'agent_config_revisions')]
            preview = post('/staff/agent-config/preview', owner, {'base_revision': 0, 'configuration': configuration})
            assert preview['mode'] == 'scripted_synthetic' and all(s['status'] == 'passed' for s in preview['scenarios'])
            with closing(connect()) as conn:
                after = [conn.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]
                         for table in ('appointments', 'escalation_tickets', 'agent_config_revisions')]
            assert before == after
            first = post('/staff/agent-config', owner, {'base_revision': 0, 'configuration': configuration})
            changed = {**configuration, 'greeting': 'Revised synthetic greeting.'}
            second = post('/staff/agent-config', owner, {'base_revision': first['revision'], 'configuration': changed})
            restored = post('/staff/agent-config/restore', owner, {'base_revision': second['revision'], 'source_revision': first['revision']})
            assert restored['revision'] == 3 and restored['configuration']['greeting'] == configuration['greeting']
            original = get('/staff/agent-config/revisions/1', owner)
            assert original['configuration']['greeting'] == configuration['greeting']
            passed(current)

            current = 'diagnostics_preserve_unknown_live_availability'
            diagnostic = get('/staff/diagnostics', owner)
            assert diagnostic['observations'] == [] and 'unknown' in diagnostic['limitations'].lower()
            passed(current)

            current = 'handover_requires_separate_acceptance'
            ticket = human_queue.create_ticket(SessionState.new('synthetic-owner-session'), 'Synthetic callback', 'urgent')
            found = post('/staff/tickets/search', owner, {'query': ticket['ticket_id']})['tickets'][0]
            path = '/staff/tickets/' + ticket['ticket_id']
            handover = post(path + '/handover', owner, {'revision': found['revision'], 'assignee_id': 'synthetic-desk',
                                                       'reason': 'Synthetic shift handover'})
            assert handover['acknowledged_by'] is None
            post(path + '/acknowledge', owner, {'revision': handover['revision']}, 403)
            accepted = post(path + '/acknowledge', desk, {'revision': handover['revision']})
            assert accepted['acknowledged_by'] == 'synthetic-desk'
            post(path + '/resolve', desk, {'revision': found['revision']}, 409)
            post(path + '/resolve', desk, {'revision': accepted['revision']})
            passed(current)

            current = 'credential_rotation_revocation_and_last_admin'
            rotated = post('/staff/team/rotate-token', owner, {'staff_id': 'synthetic-desk', 'revision': added['member']['revision']})
            get('/staff/overview', desk, 401)
            get('/staff/overview', rotated['issued_token'])
            post('/staff/team/revoke', owner, {'staff_id': 'synthetic-desk', 'revision': rotated['member']['revision']})
            get('/staff/overview', rotated['issued_token'], 401)
            post('/staff/team/revoke', owner, {'staff_id': 'synthetic-owner', 'revision': 1}, 409)
            passed(current)

            current = 'policy_controls_real_source_and_stale_offers'
            provider = get('/staff/booking-settings', owner)['providers'][0]
            policy = {'timezone': 'UTC', 'duration_minutes': 30, 'buffer_before_minutes': 10, 'buffer_after_minutes': 5,
                      'weekly_windows': [{'day': 'mon', 'start': '09:00', 'end': '13:00', 'location': provider['locations'][0]}],
                      'exceptions': []}
            path = '/staff/booking-settings/' + provider['id']
            saved = post(path, owner, {'base_revision': 0, 'policy': policy})
            slots = app.state.ehr.free_slots(provider['id'], datetime(2030, 1, 7), datetime(2030, 1, 8))
            assert slots and slots[0].start.hour == 9 and slots[0].start.minute == 10
            assert (slots[0].end - slots[0].start).total_seconds() == 1800
            post(path, owner, {'base_revision': 0, 'policy': policy}, 409)
            policy['exceptions'] = [{'kind': 'closed', 'date': '2030-01-07'}]
            post(path, owner, {'base_revision': saved['revision'], 'policy': policy})
            assert not app.state.ehr.free_slots(provider['id'], datetime(2030, 1, 7), datetime(2030, 1, 8))
            try:
                app.state.ehr.book('PAT-1001', slots[0], 'Synthetic stale offer')
                raise AssertionError('A closed-day stale offer was accepted')
            except SlotUnavailable:
                pass
            passed(current)

            current = 'injected_uncertain_execution_never_replays'
            task = post('/staff/workflows', owner, {'kind': 'communication', 'payload': {
                'connector_id': 'sandbox.message', 'recipient': 'synthetic@example.test',
                'body': 'Synthetic message', 'consent': True}}, 201)
            with closing(connect()) as conn, conn:
                row = conn.execute('SELECT body FROM workflow_tasks WHERE id=?', (task['id'],)).fetchone()
                body = json.loads(row['body'])
                body['status'] = 'running'
                conn.execute("UPDATE workflow_tasks SET status='running',lease_until='2000-01-01',body=? WHERE id=?",
                             (json.dumps(body), task['id']))
            overview = get('/staff/overview', owner)
            counts = {m['label']: m['value'] for m in overview['workflows']['metrics']}
            assert counts['Needs verification'] == 1
            recovered = get('/staff/workflows/' + task['id'], owner)
            assert recovered['status'] == 'uncertain'
            post('/staff/workflows/' + task['id'] + '/execute', owner, {'revision': recovered['revision']}, 409)
            reconciled = post('/staff/workflows/' + task['id'] + '/reconcile', owner, {
                'revision': recovered['revision'], 'outcome': 'failed', 'external_reference': 'synthetic-verification',
                'note': 'Injected crash fixture; no external connector was called.'})
            assert reconciled['status'] == 'failed' and reconciled['receipt']['status'] == 'manually_reconciled'
            passed(current)
    except Exception:
        report['result'] = 'fail'
        report['gates'].append({'name': current, 'status': 'failed'})
    print(json.dumps(report, indent=2))
    return 0 if report['result'] == 'pass' else 1


if __name__ == '__main__':
    sys.exit(main())
