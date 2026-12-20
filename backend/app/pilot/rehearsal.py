"""One synthetic pilot journey through the real application, judged by named evidence gates.

A caller books through the chat API (read-back first, confirmation on a later turn, after a runtime
restart). Personal staff approve and schedule a consented sandbox reminder bound to that appointment;
a later runtime's automation worker delivers it once. The caller asks for a person; staff read and
acknowledge the callback through the authenticated queue. Unauthorized actions must change nothing.

Models are scripted ports, the connector is `sandbox.message` behind a transport that refuses any
network request, and storage is a fresh SQLite file. Evidence comes from the application's own
records: the verified transaction ledger, the EHR adapter, workflow events and receipts, automation
jobs, runtime claims and the staff queue audit. The report never carries session IDs, tokens,
utterances, message bodies or patient names, and a final gate scans for them.
"""
import json
import logging
import re
from collections.abc import Callable
from contextlib import closing, contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import httpx
from fastapi.testclient import TestClient

from app.agent.normalize import normalize_for_speech
from app.agent.runtime import ChatSession
from app.agent.session_store import SessionStore
from app.agent.triage import TriageResult
from app.api.routes import chat
from app.core.clock import clinic_now
from app.core.config import settings
from app.core.logging_config import JsonFormatter
from app.core.runtime_owner import RuntimeOwner, current
from app.db.database import connect
from app.ehr import ehr_from_settings
from app.integrations.hub import IntegrationHub
from app.main import app, check_startup
from app.pilot import isolation
from app.pilot.report import NOT_VALIDATED, PORTABILITY_LIMITS, Recorder, redact
from app.pilot.scripted import PROVIDER, PilotScript, call, say, tool_result
from app.workflows.auth import StaffIdentityStore
from app.workflows.automation import Automation, appointment_evidence, instant
from app.workflows.bootstrap import bind_clinic
from app.workflows.service import WorkflowService

PASS, FAILED, REFUSED, ERROR = 0, 1, 2, 3
# Fictional seed fixtures (app.db.seed): never a real person or practice.
PATIENT_ID, OTHER_PATIENT_ID, DOCTOR = 'PAT-1001', 'PAT-1002', 'DOC-002'
FIRST, LAST, DOB = 'Maria', 'Gonzalez', '1978-03-14'
BOOK_LINE = "Hi, this is Maria Gonzalez, born March 14 1978. I'd like a checkup with Doctor Okafor, tomorrow or later."
YES_LINE = 'Yes, please book it.'
PERSON_LINE = 'Could I speak to someone at the front desk, please?'
RECIPIENT = 'synthetic-pilot-recipient'
REMINDER_BODY = 'Synthetic rehearsal reminder: your clinic visit is coming up. Call the clinic with any questions.'
STAFF = {'operator': ('pilot-operator', 'operator', None), 'auditor': ('pilot-auditor', 'auditor', None),
         'revoked': ('pilot-revoked', 'operator', None), 'other_clinic': ('pilot-other', 'operator', 'pilot-other-clinic')}


def expect(condition, message: str) -> None:
    """Gate check. Messages are code-written and must never include synthetic content."""
    if not condition:
        raise AssertionError(message)


def _triage(**fields) -> TriageResult:
    base = dict(intents=['book_appointment'], urgency='routine', crisis_type=None, needs_human=False,
                topic_change=False, confirms_pending='not_applicable', first_name=None, last_name=None,
                summary='Scheduling request.')
    return TriageResult(**{**base, **fields})


class _Clock:
    """Workflow and automation clock: real time, moved forward only to reach a due reminder."""

    def __init__(self):
        self.offset = timedelta()

    def __call__(self) -> datetime:
        return datetime.now(UTC) + self.offset


def _no_network(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError('Rehearsal connectors never use the network.', request=request)


@contextmanager
def _runtime(ctx):
    """A fresh runtime over the same store: its own claim, EHR adapter, services and session cache.
    The FastAPI lifespan is not entered: it would start real models and a real-clock poller."""
    names = ('ehr', 'workflows', 'automation')
    saved_sessions, saved = chat._sessions, {name: getattr(app.state, name) for name in names if hasattr(app.state, name)}
    owner = RuntimeOwner(ctx.db)
    owner.acquire()
    http = httpx.Client(transport=httpx.MockTransport(_no_network))
    ehr = hub = None
    try:
        ehr = ehr_from_settings(db_path=ctx.db)
        hub = IntegrationHub(http=http)
        workflows = WorkflowService(ctx.db, clinic_id=settings.clinic_id, hub=hub, clock=ctx.clock)
        automation = Automation(workflows, ehr)
        store = SessionStore(ctx.db, make_session=lambda state: ChatSession(
            ctx.script.model, db_path=ctx.db, state=state, persist=True, ehr=ehr))
        chat._sessions = store
        app.state.ehr, app.state.workflows, app.state.automation = ehr, workflows, automation
        yield SimpleNamespace(client=TestClient(app), ehr=ehr, automation=automation, store=store, owner=owner)
    finally:
        chat._sessions = saved_sessions
        for name in names:
            if name in saved:
                setattr(app.state, name, saved[name])
            elif hasattr(app.state, name):
                delattr(app.state, name)
        if ehr is not None:
            ehr.close()
        if hub is not None:
            hub.close()
        http.close()
        owner.release()


class Journey:
    def __init__(self, db: Path):
        self.db, self.clock, self.script = db, _Clock(), PilotScript()
        self.tokens: dict[str, str] = {}
        self.sensitive: set[str] = {FIRST, LAST, DOB, BOOK_LINE, YES_LINE, PERSON_LINE, RECIPIENT, REMINDER_BODY}

    # ---- helpers ------------------------------------------------------------------------------

    def auth(self, who: str | None) -> dict:
        return {'Authorization': 'Bearer ' + self.tokens[who]} if who else {}

    def secret(self, value: str) -> str:
        self.sensitive.add(value)
        return value

    def appointments(self, rt) -> list:
        return rt.ehr.appointments(PATIENT_ID, clinic_now())

    def say(self, rt, line: str) -> dict:
        response = rt.client.post(f'/chat/sessions/{self.session_id}/messages', json={'message': line})
        expect(response.status_code == 200, f'Chat turn returned HTTP {response.status_code}.')
        body = response.json()
        for text in (body['reply'], body['speech'], body.get('pending_action') or ''):
            if text:
                self.secret(text)
        self.script.assert_consumed()
        return body

    def rows(self, sql: str, *args) -> list[dict]:
        with closing(connect(self.db)) as conn:
            return [dict(row) for row in conn.execute(sql, args)]

    def task(self, rt, task_id: str) -> dict:
        response = rt.client.get(f'/staff/workflows/{task_id}', headers=self.auth('operator'))
        expect(response.status_code == 200, 'Staff could not read the reminder workflow.')
        return response.json()

    # ---- gates --------------------------------------------------------------------------------

    def setup(self) -> dict:
        check_startup()  # real configuration checks, schema and fictional seed fixtures
        bind_clinic(settings.clinic_id)
        counts = {table: self.rows(f'SELECT COUNT(*) AS n FROM {table}')[0]['n'] for table in
                  ('doctors', 'patients', 'appointments', 'sessions', 'escalation_tickets', 'runtime_owner')}
        expect(counts['doctors'] and counts['patients'], 'Seed fixtures were not loaded.')
        expect(not any(counts[t] for t in ('sessions', 'escalation_tickets', 'runtime_owner')),
               'The store was not empty before the journey.')
        store = StaffIdentityStore(self.db)
        for key, (user, role, clinic) in STAFF.items():
            _, token = store.create_user(user, role, clinic or settings.clinic_id)
            self.tokens[key] = self.secret(token)
        store.revoke(STAFF['revoked'][0], settings.clinic_id)
        return {'storage': 'sqlite (new file in a disposable directory)', 'seed_rows': counts,
                'credential_settings_checked': len(isolation.credential_fields(settings)),
                'staff_identities': {key: role for key, (_, role, _) in STAFF.items()}, 'revoked_identities': 1}

    def read_back_before_commit(self, rt) -> dict:
        self.before = len(self.appointments(rt))
        response = rt.client.post('/chat/sessions')
        expect(response.status_code == 200, 'Could not start a chat session.')
        self.session_id = self.secret(response.json()['session_id'])
        tomorrow = (clinic_now().date() + timedelta(days=1)).isoformat()
        self.script.plan(
            triage=_triage(first_name=FIRST, last_name=LAST, dob=DOB, reason='checkup', summary='Wants a checkup.'),
            scheduling=[
                lambda m: call(('verify_patient', {'first_name': FIRST, 'last_name': LAST, 'dob': DOB}),
                               ('find_next_available', {'doc_id': DOCTOR, 'from_date': tomorrow, 'limit': 1})),
                lambda m: call(('prepare_booking', {'doc_id': DOCTOR, 'reason': 'checkup',
                                'start_time': tool_result(m, 'find_next_available')['slots'][0]['start_time']})),
                lambda m: say(tool_result(m, 'prepare_booking')['read_back']),
            ])
        body = self.say(rt, BOOK_LINE)
        read_back = body.get('pending_action')
        expect(read_back and normalize_for_speech(read_back) in body['reply'], 'The caller did not hear the code-written read-back.')
        expect(body['verified'], 'The patient was not verified before the read-back.')
        session = rt.store[self.session_id].session
        expect(session.scheduling.pending and session.scheduling.pending.kind == 'book', 'No booking awaits a yes.')
        expect(not session.scheduling.ledger, 'A transaction was recorded before the caller said yes.')
        expect(len(self.appointments(rt)) == self.before, 'The EHR changed before the caller said yes.')
        holds = self.rows('SELECT COUNT(*) AS n FROM slot_holds')[0]['n']
        expect(holds == 1, 'The prepared slot is not held.')
        return {'read_back_in_reply': True, 'patient_verified': True, 'slot_holds': holds,
                'ledger_entries': 0, 'patient_appointments_before_yes': self.before}

    def single_runtime(self, rt) -> dict:
        claim = current(self.db)
        expect(claim and claim['owner'] == rt.owner.owner, 'The active runtime does not own the store.')
        try:
            RuntimeOwner(self.db).acquire()
            refused = False
        except RuntimeError:
            refused = True
        expect(refused, 'A second runtime claimed the same store.')
        return {'active_claim_held': True, 'second_claim_refused': True}

    def confirmed_after_restart(self, rt) -> dict:
        expect(self.session_id not in list(rt.store), 'The new runtime already held the session in memory.')
        self.script.plan(triage=_triage(confirms_pending='yes', summary='Confirms the booking.'), scheduling=[
            lambda m: call(('confirm_pending_action', {})),
            lambda m: say(tool_result(m, 'confirm_pending_action')['confirmation'])])
        body = self.say(rt, YES_LINE)
        ledger = rt.store[self.session_id].session.scheduling.ledger
        expect(len(ledger) == 1 and ledger[0].kind == 'book', 'The yes did not record exactly one booking.')
        txn = ledger[0]
        expect(txn.verified is True, 'The verifier did not confirm the booking against the EHR.')
        expect(txn.app_id in body['reply'], 'The caller was not told the appointment ID.')
        appointment = rt.ehr.appointment(txn.app_id)
        expect(appointment and appointment.status == 'booked' and appointment.patient_id == PATIENT_ID
               and appointment.practitioner_id == DOCTOR and appointment.start.isoformat(timespec='minutes') == txn.start_time,
               'The EHR read-back does not match the confirmed booking.')
        expect(len(self.appointments(rt)) == self.before + 1, 'The patient does not have exactly one new appointment.')
        expect(self.rows('SELECT COUNT(*) AS n FROM slot_holds')[0]['n'] == 0, 'The slot hold was not released.')
        self.app_id, self.appointment = txn.app_id, appointment
        return {'previous_runtime_released_claim': True, 'session_restored_from_store': True,
                'ledger': {'kind': txn.kind, 'verified': txn.verified, 'appointment_id': txn.app_id},
                'ehr_read_back': {'status': appointment.status, 'practitioner_id': DOCTOR, 'matches_ledger': True},
                'patient_appointments_after_yes': self.before + 1}

    def reminder_bound(self, rt) -> dict:
        client, operator = rt.client, self.auth('operator')
        start, end = instant(self.appointment.start), instant(self.appointment.end)
        payload = {'connector_id': 'sandbox.message', 'recipient': RECIPIENT, 'body': REMINDER_BODY,
                   'consent': True, 'appointment_id': self.app_id,
                   'start_time': start.isoformat(), 'end_time': end.isoformat()}
        submitted = client.post('/staff/workflows', headers=operator, json={
            'kind': 'communication', 'payload': payload, 'title': 'Appointment reminder', 'patient_id': PATIENT_ID})
        expect(submitted.status_code == 201, 'Staff could not submit the reminder.')
        task = submitted.json()
        self.task_id = task['id']
        denied = client.post(f'/staff/workflows/{self.task_id}/decision', headers=self.auth('auditor'),
                             json={'revision': task['revision'], 'decision': 'approve'})
        unchanged = self.task(rt, self.task_id)
        expect(denied.status_code == 403 and unchanged['status'] == 'submitted' and unchanged['revision'] == task['revision']
               and not any(e['action'] == 'approved' for e in unchanged['events']), 'An auditor could approve the reminder.')
        decided = client.post(f'/staff/workflows/{self.task_id}/decision', headers=operator,
                              json={'revision': task['revision'], 'decision': 'approve'})
        expect(decided.status_code == 200, 'The personal operator could not approve the reminder.')
        approved = decided.json()
        approval = approved['approval']
        expect(approval['actor_id'] == STAFF['operator'][0] and approval['content_hash'] == approved['content_hash']
               and approval['revision'] == approved['revision'], 'The approval is not bound to the exact content revision.')
        self.due = self.clock() + timedelta(minutes=5)
        expect(self.due < start, 'The booked slot is too close to schedule a reminder.')
        schedule = {'revision': approved['revision'], 'due_at': self.due.isoformat()}
        path = f'/staff/workflows/{self.task_id}/schedule'
        other_clinic = client.post(path, headers=self.auth('other_clinic'), json=schedule)
        scheduled = client.post(path, headers=operator, json=schedule)
        expect(scheduled.status_code == 200 and scheduled.json()['status'] == 'scheduled', 'The reminder was not scheduled.')
        self.job_id = scheduled.json()['id']
        manual = client.post(f'/staff/workflows/{self.task_id}/execute', headers=operator, json={'revision': approved['revision']})
        foreign = self._foreign_patient_reminder(rt, payload)
        jobs = client.get('/staff/automation/jobs', headers=operator).json()['jobs']
        events = [e['action'] for e in self.task(rt, self.task_id)['events']]
        evidence = json.loads(self.rows('SELECT evidence FROM automation_jobs WHERE id=?', self.job_id)[0]['evidence'])
        expect(other_clinic.status_code == 404, 'Another clinic could schedule this reminder.')
        expect(manual.status_code == 409, 'A scheduled reminder could also be sent by hand.')
        expect(foreign == 422, "A reminder for another patient could be bound to this appointment.")
        expect([j['id'] for j in jobs] == [self.job_id] and jobs[0]['status'] == 'scheduled', 'Unexpected delivery jobs exist.')
        expect(not any(a.startswith('execution_') for a in events), 'The reminder was dispatched before it was due.')
        expect(evidence == appointment_evidence(rt.ehr.appointment(self.app_id)), 'The job is not bound to the booked appointment.')
        return {'task_id': self.task_id, 'job_id': self.job_id, 'connector': 'sandbox.message', 'consent_recorded': True,
                'approval': {'actor': approval['actor_id'], 'role': approval['role'], 'exact_revision': True},
                'job_bound_to_appointment': self.app_id, 'dispatched_before_due': False,
                'refused': {'auditor_approval': denied.status_code, 'other_clinic_schedule': other_clinic.status_code,
                            'manual_send_of_scheduled_job': manual.status_code, 'other_patient_binding': foreign}}

    def _foreign_patient_reminder(self, rt, payload: dict) -> int:
        operator = self.auth('operator')
        task = rt.client.post('/staff/workflows', headers=operator, json={
            'kind': 'communication', 'payload': payload, 'patient_id': OTHER_PATIENT_ID}).json()
        approved = rt.client.post(f"/staff/workflows/{task['id']}/decision", headers=operator,
                                  json={'revision': task['revision'], 'decision': 'approve'}).json()
        return rt.client.post(f"/staff/workflows/{task['id']}/schedule", headers=operator, json={
            'revision': approved['revision'], 'due_at': self.due.isoformat()}).status_code

    def escalation(self, rt) -> dict:
        calls = dict(self.script.calls)
        self.script.plan()
        body = self.say(rt, PERSON_LINE)
        self.ticket = body['escalation_ticket'] or ''
        expect(re.fullmatch(r'ESC-\d{4,}', self.ticket), 'The caller did not get a saved callback ticket.')
        expect(self.script.calls == calls, 'A model was called for an explicit request for a person.')
        row = self.rows('SELECT status, acknowledged_at, verified_patient_id FROM escalation_tickets WHERE id=?',
                        int(self.ticket[4:]))
        expect(row and row[0]['status'] == 'open' and row[0]['acknowledged_at'] is None
               and row[0]['verified_patient_id'] == PATIENT_ID, 'The ticket is not an open callback for this patient.')
        self.turns = len(rt.store[self.session_id].session.conversation.transcript)
        return {'ticket': self.ticket, 'status': 'open', 'model_calls_for_turn': 0, 'linked_to_verified_patient': True}

    def survives_restart(self, rt) -> dict:
        expect(self.session_id not in list(rt.store), 'The new runtime already held the session in memory.')
        state = rt.store[self.session_id].session
        ledger = state.scheduling.ledger
        expect(len(state.conversation.transcript) == self.turns, 'The restored transcript lost turns.')
        expect(len(ledger) == 1 and ledger[0].app_id == self.app_id and ledger[0].verified, 'The restored ledger changed.')
        expect(state.conversation.escalation_ticket == self.ticket, 'The restored session lost its callback ticket.')
        task = self.task(rt, self.task_id)
        jobs = rt.client.get('/staff/automation/jobs', headers=self.auth('operator')).json()['jobs']
        expect(task['status'] == 'approved' and [j['status'] for j in jobs] == ['scheduled'], 'Workflow state did not survive.')
        mine = rt.client.get(f'/chat/sessions/{self.session_id}/requests')
        expect(mine.status_code == 200 and mine.json()['requests'] == [], 'The caller can see staff-only workflows.')
        return {'transcript_turns': self.turns, 'ledger_entries': 1, 'ticket_kept': True,
                'task_status': task['status'], 'job_status': 'scheduled', 'caller_visible_staff_tasks': 0}

    def reminder_delivered(self, rt) -> dict:
        self.clock.offset = self.due - datetime.now(UTC) + timedelta(seconds=1)
        ran, again = rt.automation.run_due(), rt.automation.run_due()
        task = self.task(rt, self.task_id)
        jobs = rt.client.get('/staff/automation/jobs', headers=self.auth('operator')).json()['jobs']
        events = [e['action'] for e in task['events']]
        receipt = task['receipt'] or {}
        expect(ran == 1 and again == 0, 'The worker did not run the due reminder exactly once.')
        expect([j['status'] for j in jobs] == ['completed'], 'The delivery job did not complete.')
        expect(task['status'] == 'completed' and receipt.get('provider') == 'sandbox' and receipt.get('status') == 'sandboxed',
               'The workflow has no sandbox receipt.')
        expect(events.count('execution_started') == 1 and events.count('execution_completed') == 1,
               'The reminder was not executed exactly once.')
        return {'jobs_run': ran, 'jobs_run_on_repeat': again, 'job_status': 'completed', 'task_status': task['status'],
                'receipt': {'provider': receipt['provider'], 'status': receipt['status']},
                'execution_events': {'started': 1, 'completed': 1}, 'external_delivery': False}

    def queue_refusals(self, rt) -> dict:
        path = f'/staff/tickets/{self.ticket}/acknowledge'
        codes = {who or 'no_credentials': rt.client.post(path, headers=self.auth(who)).status_code
                 for who in (None, 'revoked', 'auditor', 'other_clinic')}
        expect(codes == {'no_credentials': 401, 'revoked': 401, 'auditor': 403, 'other_clinic': 404},
               'An unauthorized identity reached the callback queue.')
        row = self.rows('SELECT acknowledged_at FROM escalation_tickets WHERE id=?', int(self.ticket[4:]))[0]
        audits = self.rows("SELECT COUNT(*) AS n FROM staff_queue_events WHERE action='acknowledged'")[0]['n']
        expect(row['acknowledged_at'] is None and audits == 0, 'A refused request changed the ticket.')
        return {'refused': codes, 'ticket_unchanged': True}

    def acknowledged(self, rt) -> dict:
        operator, user = self.auth('operator'), STAFF['operator'][0]
        listed = rt.client.get('/staff/tickets', headers=operator)
        expect(listed.status_code == 200 and self.ticket in [t['ticket_id'] for t in listed.json()['tickets']],
               'Staff cannot see the callback ticket.')
        ticket = next(t for t in listed.json()['tickets'] if t['ticket_id'] == self.ticket)
        acknowledged = rt.client.post(f'/staff/tickets/{self.ticket}/acknowledge', headers=operator,
                                      json={'revision': ticket['revision']})
        expect(acknowledged.status_code == 200 and acknowledged.json()['acknowledged_by'] == user,
               'The acknowledgement is not attributed to the authenticated staff identity.')
        expect(self.session_id not in acknowledged.text + listed.text, 'The staff queue exposed a session credential.')
        events = [(e['actor_id'], e['action'], e['ticket_id']) for e in
                  self.rows('SELECT actor_id, action, ticket_id FROM staff_queue_events ORDER BY id')]
        expect((user, 'read', None) in events and events.count((user, 'acknowledged', self.ticket)) == 1
               and all(actor == user for actor, _, _ in events), 'The queue audit does not match the staff actions.')
        return {'acknowledged_by': user, 'audit_events': [{'actor': a, 'action': b, 'ticket': c} for a, b, c in events]}


def run(workdir: Path) -> tuple[dict, int]:
    """Run one rehearsal against `workdir` (which must be fresh). Returns the report and exit status."""
    recorder = Recorder()
    problems = isolation.check(settings, workdir)
    if problems:
        return recorder.report('refused', problems=problems), REFUSED
    journey = Journey(Path(settings.database_path).resolve())
    logs = _capture_logs()
    try:
        gate = recorder.gate
        gate('disposable_synthetic_setup', journey.setup)
        phases: list[list[tuple[str, Callable]]] = [
            [('booking_read_back_before_commit', journey.read_back_before_commit),
             ('single_active_runtime', journey.single_runtime)],
            [('booking_confirmed_after_restart', journey.confirmed_after_restart),
             ('reminder_approval_bound_to_appointment', journey.reminder_bound),
             ('escalation_ticket_created', journey.escalation)],
            [('session_and_task_state_survive_restart', journey.survives_restart),
             ('reminder_delivered_once_after_restart', journey.reminder_delivered),
             ('unauthorized_queue_actions_refused', journey.queue_refusals),
             ('staff_acknowledgement_audited', journey.acknowledged)]]
        for phase in phases:
            if recorder.failed:
                for name, _ in phase:
                    gate(name, None)
                continue
            with _runtime(journey) as rt:
                for name, check in phase:
                    gate(name, lambda check=check: check(rt))
        status = 'fail' if recorder.failed else 'pass'
    except Exception as error:  # outside any gate: setup of a runtime itself failed
        recorder.error = type(error).__name__
        status = 'error'
    finally:
        logs.logger.removeHandler(logs)
        logs.logger.setLevel(logs.previous_level)
    report = recorder.report(status, model={'provider': PROVIDER, 'calls': dict(journey.script.calls)},
                             not_validated=NOT_VALIDATED, portability_limits=PORTABILITY_LIMITS, run_id=uuid4().hex[:12])
    recorder.redaction_gate(report, journey.sensitive, logs.lines)
    report = {**report, 'result': 'error' if status == 'error' else 'fail' if recorder.failed else 'pass',
              'gates': recorder.gates}
    return redact(report, journey.sensitive), ERROR if status == 'error' else FAILED if recorder.failed else PASS


class _LogCapture(logging.Handler):
    def __init__(self):
        super().__init__(logging.INFO)
        self.setFormatter(JsonFormatter(exception_details=False))
        self.lines: list[str] = []
        self.logger = logging.getLogger('app')
        self.previous_level = self.logger.level

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(self.format(record))


def _capture_logs() -> _LogCapture:
    """Application logs stay in memory: scanned by the redaction gate, never printed."""
    handler = _LogCapture()
    handler.logger.setLevel(logging.INFO)
    handler.logger.addHandler(handler)
    return handler
