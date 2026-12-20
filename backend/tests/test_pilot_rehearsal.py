"""The synthetic pilot rehearsal: isolation, rerun independence, and gates that fail on real breakage."""
import json
import logging
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from app.core.config import settings
from app.pilot import isolation
from app.pilot.rehearsal import ERROR, FAILED, PASS, REFUSED, run

BACKEND = Path(__file__).resolve().parents[1]
LAUNCHER = BACKEND.parent / 'scripts' / 'rehearse_pilot.py'
DECOY = 'decoy-live-value'
HOSTILE = {'DATABASE_URL': f'postgresql://{DECOY}:{DECOY}@db.invalid/live', 'ANTHROPIC_API_KEY': 'sk-' + DECOY,
           'TWILIO_ACCOUNT_SID': 'AC' + DECOY, 'STAFF_API_TOKEN': DECOY * 3, 'DATABASE_PATH': '/tmp/live-ehr.db'}


def launch(cwd: Path, work_root: Path, env: dict) -> tuple[int, dict, str]:
    result = subprocess.run([sys.executable, str(LAUNCHER), '--work-root', str(work_root)], cwd=cwd, env=env,
                            capture_output=True, text=True, timeout=300)
    return result.returncode, json.loads(result.stdout), result.stdout + result.stderr


def statuses(report: dict) -> dict[str, str]:
    return {gate['name']: gate['status'] for gate in report['gates']}


def test_reruns_are_isolated_from_each_other_and_from_a_hostile_caller_environment(tmp_path):
    hostile = tmp_path / 'caller'
    hostile.mkdir()
    (hostile / '.env').write_text(''.join(f'{k}={v}\n' for k, v in HOSTILE.items()))
    work_root = tmp_path / 'work'
    work_root.mkdir()
    data_dir_existed = (BACKEND / 'data').exists()
    runs = [launch(hostile, work_root, {**os.environ, **HOSTILE}) for _ in range(2)]
    for code, report, output in runs:
        assert code == PASS and report['result'] == 'pass' and report['synthetic_only'] is True
        assert set(statuses(report).values()) == {'passed'} and len(report['gates']) == 11
        assert report['launcher'] == {'dedicated_process': True, 'inherited_environment': False,
                                      'work_directory_removed': True, 'exit_status': 0}
        assert DECOY not in output
        assert 'Maria' not in output and not re.search(r'staff_[A-Za-z0-9_-]{40}', output)  # names, tokens
        assert report['model']['provider'] == 'pilot-scripted' and report['not_validated']
        gates = {gate['name']: gate.get('evidence') for gate in report['gates']}
        assert gates['disposable_synthetic_setup']['seed_rows']['sessions'] == 0
        assert gates['escalation_ticket_created']['ticket'] == 'ESC-0001'  # each run starts from an empty store
    first, second = (report for _, report, _ in runs)
    assert first['run_id'] != second['run_id']
    assert list(work_root.iterdir()) == []  # both disposable directories and databases are gone
    assert (BACKEND / 'data').exists() == data_dir_existed


@pytest.mark.parametrize('setup', ['no_workdir_variable', 'non_empty_directory', 'live_connector_setting'])
def test_child_refuses_to_start_outside_a_fresh_isolated_directory(tmp_path, setup):
    env = {'PATH': os.defpath, 'PYTHONPATH': str(BACKEND), 'PILOT_REHEARSAL_WORKDIR': str(tmp_path)}
    if setup == 'no_workdir_variable':
        env.pop('PILOT_REHEARSAL_WORKDIR')
    elif setup == 'non_empty_directory':
        (tmp_path / '.env').write_text('DATABASE_URL=' + HOSTILE['DATABASE_URL'] + '\n')
    else:
        env['TWILIO_ACCOUNT_SID'] = HOSTILE['TWILIO_ACCOUNT_SID']
    result = subprocess.run([sys.executable, '-m', 'app.pilot'], cwd=tmp_path, env=env,
                            capture_output=True, text=True, timeout=120)
    assert result.returncode == REFUSED and json.loads(result.stdout)['result'] == 'refused'
    assert DECOY not in result.stdout + result.stderr
    assert not (tmp_path / isolation.DATABASE_NAME).exists()


@pytest.fixture
def rehearsal_settings(tmp_path, monkeypatch):
    """In-process equivalent of the child environment, so tests can break application behavior."""
    for name, value in isolation.SAFE_SETTINGS.items():
        monkeypatch.setattr(settings, name, value)
    for name in isolation.credential_fields(settings):
        monkeypatch.setattr(settings, name, None)
    monkeypatch.setattr(settings, 'database_path', str(tmp_path / isolation.DATABASE_NAME))
    return tmp_path


def test_in_process_rehearsal_restores_global_runtime_state(rehearsal_settings):
    from app.api.routes import chat
    from app.main import app
    sessions, had_state = chat._sessions, hasattr(app.state, 'workflows')
    report, code = run(rehearsal_settings)
    assert code == PASS and set(statuses(report).values()) == {'passed'}
    assert chat._sessions is sessions and hasattr(app.state, 'workflows') == had_state


def test_unsafe_settings_refuse_before_creating_any_data(rehearsal_settings, monkeypatch):
    from pydantic import SecretStr
    monkeypatch.setattr(settings, 'google_calendar_access_token', SecretStr(DECOY))
    report, code = run(rehearsal_settings)
    assert code == REFUSED and report['result'] == 'refused'
    assert 'GOOGLE_CALENDAR_ACCESS_TOKEN must be unset for a rehearsal.' in report['problems']
    assert DECOY not in json.dumps(report) and list(rehearsal_settings.iterdir()) == []


def _drop_turn_persistence(monkeypatch):
    import app.agent.runtime as runtime
    monkeypatch.setattr(runtime, 'persist_turn', lambda db, state, saved, *a, **kw: saved)


def _uncertain_provider(monkeypatch):
    from app.integrations.hub import IntegrationHub
    def timeout(*args, **kwargs):
        raise TimeoutError('synthetic provider timeout')
    monkeypatch.setattr(IntegrationHub, 'dispatch', timeout)


def _revoked_staff_still_authenticate(monkeypatch):
    import hashlib
    from contextlib import closing
    from app.db.database import connect
    from app.workflows.auth import StaffIdentityStore
    from app.workflows.models import Actor
    def authenticate(self, token):
        with closing(connect(self.db_path)) as conn:
            row = conn.execute('SELECT id,clinic_id,role FROM workflow_staff WHERE token_hash=?',
                               (hashlib.sha256(token.encode()).hexdigest(),)).fetchone()
        return Actor(**dict(row)) if row else None
    monkeypatch.setattr(StaffIdentityStore, 'authenticate', authenticate)


def _unaudited_queue(monkeypatch):
    from app.agent.escalation import HumanEscalationQueue
    monkeypatch.setattr(HumanEscalationQueue, '_audit', staticmethod(lambda *args: None))


def _auditor_can_approve(monkeypatch):
    from app.workflows.service import WorkflowService
    monkeypatch.setattr(WorkflowService, '_reviewer', staticmethod(lambda actor, task: None))


@pytest.mark.parametrize('breakage, gate', [
    (_drop_turn_persistence, 'booking_confirmed_after_restart'),
    (_auditor_can_approve, 'reminder_approval_bound_to_appointment'),
    (_uncertain_provider, 'reminder_delivered_once_after_restart'),
    (_revoked_staff_still_authenticate, 'unauthorized_queue_actions_refused'),
    (_unaudited_queue, 'staff_acknowledgement_audited'),
])
def test_deliberate_behavior_breakage_fails_its_gate(rehearsal_settings, monkeypatch, breakage, gate):
    breakage(monkeypatch)
    report, code = run(rehearsal_settings)
    names = [g['name'] for g in report['gates']]
    found = statuses(report)
    assert code == FAILED and report['result'] == 'fail'
    assert found[gate] == 'failed' and not report['gates'][names.index(gate)]['reason'].startswith('Unexpected')
    assert all(found[name] == 'passed' for name in names[:names.index(gate)])
    assert all(found[name] == 'not_run' for name in names[names.index(gate) + 1:-1])
    assert found['report_redaction'] == 'passed'


def test_uncertain_reminder_outcome_is_never_replayed(rehearsal_settings, monkeypatch):
    from contextlib import closing
    from app.db.database import connect
    _uncertain_provider(monkeypatch)
    report, code = run(rehearsal_settings)
    assert code == FAILED and statuses(report)['reminder_delivered_once_after_restart'] == 'failed'
    with closing(connect(rehearsal_settings / isolation.DATABASE_NAME)) as conn:
        assert [row[0] for row in conn.execute('SELECT status FROM automation_jobs')] == ['uncertain']
        actions = [row[0] for row in conn.execute('SELECT action FROM workflow_events')]
    assert actions.count('execution_started') == 1 and 'execution_completed' not in actions


@pytest.mark.parametrize('level', [logging.INFO, logging.WARNING])
@pytest.mark.parametrize('structured', [False, True])
def test_report_redaction_fails_when_the_application_logs_a_session_credential(rehearsal_settings, monkeypatch, level, structured):
    from app.agent.escalation import HumanEscalationQueue
    leaked = []
    original = HumanEscalationQueue.create_ticket
    def create_ticket(self, state, reason, urgency):
        leaked.append(state.conversation.session_id)
        logger = logging.getLogger('app.agent.escalation')
        if structured:
            logger.log(level, 'Ticket created', extra={'private_session': state.conversation.session_id})
        else:
            logger.log(level, 'Ticket for session %s', state.conversation.session_id)
        return original(self, state, reason, urgency)
    monkeypatch.setattr(HumanEscalationQueue, 'create_ticket', create_ticket)
    report, code = run(rehearsal_settings)
    found = statuses(report)
    redaction = report['gates'][-1]
    assert code == FAILED and report['result'] == 'fail' and leaked
    assert all(status == 'passed' for name, status in found.items() if name != 'report_redaction')
    assert redaction['status'] == 'failed' and redaction['evidence']['log_matches'] >= 1
    assert leaked[0] not in json.dumps(report)


@pytest.mark.parametrize('quoted', [False, True])
def test_failed_gate_is_reported_without_leaking_sensitive_assertion_text(rehearsal_settings, monkeypatch, quoted):
    from app.pilot.rehearsal import Journey
    private = 'synthetic "quoted"\nvalue' if quoted else 'synthetic-private-assertion'
    def fail_gate(self, rt):
        self.secret(private)
        raise AssertionError(private)
    monkeypatch.setattr(Journey, 'single_runtime', fail_gate)
    report, code = run(rehearsal_settings)
    assert code == FAILED and statuses(report)['single_active_runtime'] == 'failed'
    assert statuses(report)['report_redaction'] == 'failed'
    assert report['gates'][-1]['evidence']['report_matches'] > 0
    assert private not in str(report) and json.dumps(private)[1:-1] not in json.dumps(report)


def test_exit_statuses_are_distinct():
    assert len({PASS, FAILED, REFUSED, ERROR}) == 4 and PASS == 0
