"""Durable single-clinic alert and reminder jobs; uncertain effects never replay automatically."""
import asyncio
import time
import hashlib
import json
import logging
from contextlib import closing
from datetime import UTC, datetime, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

from app.core.config import settings
from app.db.database import connect
from app.ehr import EhrError
from app.workflows.models import Actor, WorkflowError

logger = logging.getLogger(__name__)
ALERT_ACTOR = 'automation:staff-alert'
SCHEMA = '''
CREATE TABLE IF NOT EXISTS automation_jobs (
 id TEXT PRIMARY KEY, clinic_id TEXT NOT NULL, source_key TEXT NOT NULL, kind TEXT NOT NULL,
 task_id TEXT NOT NULL, task_revision INTEGER NOT NULL, actor_id TEXT NOT NULL,
 due_at TEXT NOT NULL, expires_at TEXT, status TEXT NOT NULL DEFAULT 'scheduled',
 evidence TEXT NOT NULL, claim TEXT, lease_until TEXT, outcome TEXT NOT NULL DEFAULT '',
 UNIQUE(clinic_id,source_key)
);
CREATE INDEX IF NOT EXISTS automation_due ON automation_jobs(clinic_id,status,due_at);
CREATE TABLE IF NOT EXISTS communication_preferences (
 clinic_id TEXT NOT NULL, patient_id TEXT NOT NULL, connector_id TEXT NOT NULL,
 opted_out INTEGER NOT NULL, actor_id TEXT NOT NULL, note TEXT NOT NULL, updated_at TEXT NOT NULL,
 PRIMARY KEY(clinic_id,patient_id,connector_id)
);
CREATE TABLE IF NOT EXISTS communication_preference_events (
 id INTEGER PRIMARY KEY AUTOINCREMENT, clinic_id TEXT NOT NULL, patient_id TEXT NOT NULL,
 connector_id TEXT NOT NULL, opted_out INTEGER NOT NULL, actor_id TEXT NOT NULL,
 note TEXT NOT NULL, created_at TEXT NOT NULL
);
'''


def instant(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        if not settings.clinic_timezone:
            raise WorkflowError('CLINIC_TIMEZONE is required for appointment reminders.', 422)
        zone = ZoneInfo(settings.clinic_timezone)
        first, second = value.replace(tzinfo=zone, fold=0), value.replace(tzinfo=zone, fold=1)
        if first.utcoffset() != second.utcoffset():
            raise WorkflowError('The appointment time is ambiguous in the clinic time zone.', 422)
        value = first
    return value.astimezone(UTC)


def appointment_evidence(appointment) -> dict:
    if appointment is None or appointment.status != 'booked':
        raise WorkflowError('The appointment is not currently booked.')
    return {key: str(getattr(appointment, key)) for key in
            ('id', 'patient_id', 'practitioner_id', 'start', 'end', 'location', 'status')}


class Automation:
    def __init__(self, workflows, ehr, config=settings):
        self.workflows, self.ehr, self.config = workflows, ehr, config

    def _now(self):
        return self.workflows._now()

    def _stamp(self, value=None):
        return (value or self._now()).isoformat(timespec='microseconds')

    def _staff(self, actor, *, personal=False):
        self.workflows._scope(actor)
        if actor.role not in {'operator', 'nurse', 'clinician', 'admin'} or actor.id.startswith('automation:'):
            raise WorkflowError('Operational staff access is required.', 403)
        if personal and (actor.id == 'legacy-operator' or not self._member(actor.id)):
            raise WorkflowError('Scheduling and renewed consent require an active personal staff identity.', 403)

    def _member(self, user_id):
        if user_id == 'legacy-operator' or user_id.startswith('automation:'):
            return None
        with closing(connect(self.workflows.db_path)) as conn:
            row = conn.execute('SELECT role FROM workflow_staff WHERE clinic_id=? AND id=? AND active=1',
                               (self.workflows.clinic_id, user_id)).fetchone()
        return Actor(id=user_id, clinic_id=self.workflows.clinic_id, role=row['role']) if row else None

    @staticmethod
    def _public(row):
        return {key: row[key] for key in ('id', 'kind', 'task_id', 'task_revision', 'actor_id', 'due_at',
                                         'expires_at', 'status', 'outcome')}

    def jobs(self, actor, task_id=None):
        self._staff(actor)
        with closing(connect(self.workflows.db_path)) as conn:
            rows = conn.execute('SELECT * FROM automation_jobs WHERE clinic_id=? ' +
                                ('AND task_id=? ' if task_id else '') + 'ORDER BY due_at DESC LIMIT 200',
                                (actor.clinic_id, task_id) if task_id else (actor.clinic_id,)).fetchall()
        return [self._public(row) for row in rows]

    def preference(self, actor, patient_id, connector_id):
        self._staff(actor)
        with closing(connect(self.workflows.db_path)) as conn:
            row = conn.execute('SELECT opted_out FROM communication_preferences WHERE clinic_id=? AND patient_id=? AND connector_id=?',
                               (actor.clinic_id, patient_id, connector_id)).fetchone()
        return {'patient_id': patient_id, 'connector_id': connector_id, 'opted_out': bool(row and row['opted_out'])}

    def set_preference(self, actor, patient_id, connector_id, opted_out, note):
        self._staff(actor, personal=not opted_out)
        if connector_id not in {'twilio.sms', 'smtp.email', 'sandbox.message'} or not patient_id or len(patient_id) > 200 or not 1 <= len(note.strip()) <= 1000:
            raise WorkflowError('Patient, supported message channel, and an evidence note are required.', 422)
        with self.workflows._write() as conn:
            conn.execute('INSERT INTO communication_preferences VALUES (?,?,?,?,?,?,?) '
                         'ON CONFLICT(clinic_id,patient_id,connector_id) DO UPDATE SET opted_out=excluded.opted_out, '
                         'actor_id=excluded.actor_id,note=excluded.note,updated_at=excluded.updated_at',
                         (actor.clinic_id, patient_id, connector_id, int(opted_out), actor.id, note.strip(), self._stamp()))
            conn.execute('INSERT INTO communication_preference_events '
                         '(clinic_id,patient_id,connector_id,opted_out,actor_id,note,created_at) VALUES (?,?,?,?,?,?,?)',
                         (actor.clinic_id, patient_id, connector_id, int(opted_out), actor.id, note.strip(), self._stamp()))
        return self.preference(actor, patient_id, connector_id)

    def schedule(self, actor, task_id, revision, due_at):
        self._staff(actor, personal=True)
        if not self.config.automation_enabled:
            raise WorkflowError('Automatic delivery is disabled.', 404)
        if due_at.tzinfo is None or due_at.utcoffset() is None:
            raise WorkflowError('The delivery time requires a UTC offset.', 422)
        task = self.workflows.get(actor, task_id)
        self.workflows._revision(task, revision)
        if task.kind != 'communication' or task.status != 'approved' or not task.approval or not task.payload.get('consent'):
            raise WorkflowError('Approve the exact consented communication before scheduling it.')
        if not task.patient_id or not task.payload.get('appointment_id') or self.ehr is None:
            raise WorkflowError('A reminder must reference a patient and a booked appointment.', 422)
        if task.payload.get('connector_id') not in {'twilio.sms', 'smtp.email', 'sandbox.message'}:
            raise WorkflowError('Only message connectors support appointment reminders.', 422)
        appointment = self.ehr.appointment(task.payload['appointment_id'])
        evidence = appointment_evidence(appointment)
        if appointment.patient_id != task.patient_id:
            raise WorkflowError('The appointment does not belong to this request patient.', 422)
        try:
            for field, actual in (('start_time', appointment.start), ('end_time', appointment.end)):
                approved_time = datetime.fromisoformat(task.payload.get(field) or '')
                if approved_time.tzinfo is None or approved_time.utcoffset() is None or instant(approved_time) != instant(actual):
                    raise ValueError('Appointment times differ')
        except ValueError:
            raise WorkflowError('The approved message must include matching appointment start and end times with UTC offsets.', 422) from None
        due = due_at.astimezone(UTC)
        if not self._now() <= due < instant(appointment.start):
            raise WorkflowError('Delivery must be in the future and before the appointment.', 422)
        expiry = min(instant(appointment.start), due + timedelta(seconds=self.config.reminder_max_lateness_seconds))
        with self.workflows._write() as conn:
            current = self.workflows._get(conn, actor, task.id)
            self.workflows._revision(current, revision)
            if conn.execute('SELECT 1 FROM communication_preferences WHERE clinic_id=? AND patient_id=? AND connector_id=? AND opted_out=1',
                            (actor.clinic_id, task.patient_id, task.payload['connector_id'])).fetchone():
                raise WorkflowError('This patient has opted out of this message channel.', 422)
            if task.payload['connector_id'] == 'twilio.sms':
                from app.workflows.sms_consent import recipient_key
                if conn.execute('SELECT 1 FROM sms_recipient_preferences WHERE clinic_id=? AND recipient_key=? AND blocked=1',
                                (actor.clinic_id, recipient_key(task.payload['recipient']))).fetchone():
                    raise WorkflowError('This SMS recipient is suppressed after an inbound opt-out.', 422)
            existing = conn.execute('SELECT 1 FROM automation_jobs WHERE clinic_id=? AND source_key=?',
                                    (actor.clinic_id, f'{task.id}:{revision}')).fetchone()
            job = self._insert(conn, 'reminder', f'{task.id}:{revision}', task.id, revision, actor.id, due, expiry, evidence)
            if not existing:
                self.workflows._event(conn, current, actor, 'reminder_scheduled', job['id'])
        return job

    def _insert(self, conn, kind, source_key, task_id, revision, actor_id, due, expiry, evidence):
        conn.execute('INSERT INTO automation_jobs '
                     '(id,clinic_id,source_key,kind,task_id,task_revision,actor_id,due_at,expires_at,evidence) VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING',
                     ('JOB-' + uuid4().hex, self.workflows.clinic_id, source_key, kind, task_id, revision, actor_id,
                      self._stamp(due), self._stamp(expiry) if expiry else None, json.dumps(evidence, sort_keys=True)))
        row = conn.execute('SELECT * FROM automation_jobs WHERE clinic_id=? AND source_key=?',
                           (self.workflows.clinic_id, source_key)).fetchone()
        if kind == 'reminder' and (row['due_at'] != self._stamp(due) or row['status'] != 'scheduled'):
            raise WorkflowError('This revision already has a different or closed delivery job. Create a new approved revision.')
        return self._public(row)

    def cancel(self, actor, job_id):
        self._staff(actor)
        with self.workflows._write() as conn:
            row = conn.execute('SELECT * FROM automation_jobs WHERE id=? AND clinic_id=?', (job_id, actor.clinic_id)).fetchone()
            if row is None:
                raise WorkflowError('Job not found.', 404)
            if row['status'] != 'scheduled':
                raise WorkflowError('Only a waiting job can be cancelled. Check any running or uncertain workflow first.')
            conn.execute("UPDATE automation_jobs SET status='cancelled',outcome='Cancelled by staff' WHERE id=?", (job_id,))
            task = self.workflows._get(conn, actor, row['task_id'])
            self.workflows._event(conn, task, actor, 'job_cancelled', job_id)
            return {**self._public(row), 'status': 'cancelled', 'outcome': 'Cancelled by staff'}

    def close_uncertain(self, actor, job_id, note):
        self._staff(actor, personal=True)
        if not 1 <= len(note.strip()) <= 1000:
            raise WorkflowError('An external verification note is required.', 422)
        with self.workflows._write() as conn:
            row = conn.execute('SELECT * FROM automation_jobs WHERE id=? AND clinic_id=?', (job_id, actor.clinic_id)).fetchone()
            if row is None:
                raise WorkflowError('Job not found.', 404)
            if row['status'] != 'uncertain':
                raise WorkflowError('Only an uncertain job can be closed after verification.')
            task = self.workflows._get(conn, actor, row['task_id'])
            if task.status in {'running', 'uncertain'}:
                raise WorkflowError('Reconcile the linked workflow before closing its uncertain job.')
            outcome = 'Closed after staff verification: ' + note.strip()
            conn.execute("UPDATE automation_jobs SET status='closed',outcome=? WHERE id=?", (outcome, job_id))
            self.workflows._event(conn, task, actor, 'uncertain_job_closed', job_id + ': ' + note.strip())
            return {**self._public(row), 'status': 'closed', 'outcome': outcome}

    def _policy(self):
        return hashlib.sha256(json.dumps([self.config.staff_alert_connector, self.config.staff_alert_recipient]).encode()).hexdigest()

    def discover_alerts(self):
        if not self.config.staff_alerts_enabled:
            return
        with closing(connect(self.workflows.db_path)) as conn:
            tickets = conn.execute("SELECT id,urgency,created_at FROM escalation_tickets t WHERE status='open' "
                                   'AND acknowledged_at IS NULL AND NOT EXISTS (SELECT 1 FROM automation_jobs j '
                                   "WHERE j.clinic_id=? AND j.source_key='ticket:' || t.id || ':overdue') ORDER BY id",
                                   (self.workflows.clinic_id,)).fetchall()
        actor = Actor(id=ALERT_ACTOR, role='operator', clinic_id=self.workflows.clinic_id)
        created = 0
        for row in tickets:
            if created >= 200:
                break
            if row['urgency'] not in {'routine', 'urgent', 'emergency'}:
                continue
            try:
                age = self._now() - instant(datetime.fromisoformat(row['created_at']))
                threshold = {'emergency': 60, 'urgent': 3600, 'routine': 86400}[row['urgency']]
                stage = 'overdue' if age.total_seconds() >= threshold else 'new'
            except (WorkflowError, ValueError):
                stage = 'time-review'
                logger.warning('Callback timestamp needs staff review for ticket ESC-%04d', row['id'])
            key = f"ticket:{row['id']}:{stage}"
            with closing(connect(self.workflows.db_path)) as conn:
                if conn.execute('SELECT 1 FROM automation_jobs WHERE clinic_id=? AND source_key=?',
                                (actor.clinic_id, key)).fetchone():
                    continue
            connector, recipient = self.config.staff_alert_connector, self.config.staff_alert_recipient
            policy = hashlib.sha256(json.dumps([connector, recipient]).encode()).hexdigest()
            try:
                task = self.workflows.submit(actor, 'communication', {
                    'connector_id': connector, 'recipient': recipient,
                    'subject': 'Clinic callback queue alert', 'consent': True,
                    'body': f"Callback ticket ESC-{row['id']:04d} ({row['urgency']}) needs staff attention: {stage}. Open the authenticated staff queue."},
                    title='Staff callback queue alert', idempotency_key=key)
                if task.status == 'submitted':
                    task = self.workflows.decide(actor, task.id, task.revision, note='Operator-configured staff alert policy ' + policy)
                with self.workflows._write() as conn:
                    self._insert(conn, 'staff_alert', key, task.id, task.revision, ALERT_ACTOR, self._now(), None,
                                 {'ticket_id': row['id'], 'policy': policy})
            except WorkflowError:
                logger.warning('Staff alert requires review for ticket ESC-%04d', row['id'])
                continue
            created += 1

    def sweep_waitlist(self) -> int:
        """Waitlist offers for staff approval, at most every WAITLIST_SWEEP_SECONDS. Never sends anything."""
        now = time.monotonic()
        if now < getattr(self, '_waitlist_due', 0.0):
            return 0
        self._waitlist_due = now + self.config.waitlist_sweep_seconds
        from app.workflows.waitlist import WaitlistSweep
        try:
            return WaitlistSweep(self.workflows, self.ehr, self.config).sweep()
        except Exception as e:  # never stops reminders and alerts
            logger.warning('Waitlist sweep failed: %s', type(e).__name__)
            return 0

    def run_due(self, limit=20):
        if not self.config.automation_enabled or not self.config.workflow_enabled:
            return 0
        self.discover_alerts()
        self.sweep_waitlist()
        with self.workflows._write() as conn:
            conn.execute("UPDATE automation_jobs SET status='uncertain',outcome='Worker lease expired; inspect the linked workflow before retrying' "
                         "WHERE clinic_id=? AND status='running' AND lease_until<=?", (self.workflows.clinic_id, self._stamp()))
            rows = conn.execute("SELECT id FROM automation_jobs WHERE clinic_id=? AND status='scheduled' AND due_at<=? ORDER BY due_at LIMIT ?",
                                (self.workflows.clinic_id, self._stamp(), limit)).fetchall()
        for row in rows:
            self._run(row['id'])
        return len(rows)

    def _run(self, job_id):
        claim = uuid4().hex
        with self.workflows._write() as conn:
            lease_seconds = max(180, self.config.integration_timeout_seconds * 3 + 60)
            changed = conn.execute("UPDATE automation_jobs SET status='running',claim=?,lease_until=? WHERE id=? AND status='scheduled'",
                                   (claim, self._stamp(self._now() + timedelta(seconds=lease_seconds)), job_id)).rowcount
            if not changed:
                return
            job = conn.execute('SELECT * FROM automation_jobs WHERE id=?', (job_id,)).fetchone()
        status, outcome = 'cancelled', 'The reminder or alert is no longer eligible. Review the linked workflow.'
        executing = False
        try:
            evidence = json.loads(job['evidence'])
            if job['kind'] == 'reminder':
                actor = self._member(job['actor_id'])
                if actor is None or actor.role not in {'operator', 'nurse', 'clinician', 'admin'}:
                    raise WorkflowError('The scheduling staff identity is no longer active.')
                if job['expires_at'] <= self._stamp():
                    raise WorkflowError('The reminder delivery window expired.')
                task = self.workflows.get(actor, job['task_id'])
                appointment = self.ehr.appointment(task.payload.get('appointment_id', ''))
                if appointment_evidence(appointment) != evidence:
                    raise WorkflowError('The appointment changed; staff must review a new reminder.')
            else:
                actor = Actor(id=ALERT_ACTOR, role='operator', clinic_id=self.workflows.clinic_id)
                if not self.config.staff_alerts_enabled or evidence['policy'] != self._policy():
                    raise WorkflowError('The staff alert policy changed or is disabled.')
                with closing(connect(self.workflows.db_path)) as conn:
                    ticket = conn.execute('SELECT status,acknowledged_at FROM escalation_tickets WHERE id=?', (evidence['ticket_id'],)).fetchone()
                if not ticket or ticket['status'] != 'open' or ticket['acknowledged_at']:
                    raise WorkflowError('The ticket was acknowledged or resolved.')
            def fence(conn):
                current = conn.execute('SELECT status,claim,lease_until FROM automation_jobs WHERE id=?', (job_id,)).fetchone()
                if current['status'] != 'running' or current['claim'] != claim or current['lease_until'] <= self._stamp():
                    raise WorkflowError('The job claim expired. Reconcile it before further action.')
                if not self.config.automation_enabled or not self.config.workflow_enabled:
                    raise WorkflowError('Automatic delivery is disabled.')
                if job['kind'] == 'reminder':
                    member = conn.execute('SELECT role FROM workflow_staff WHERE clinic_id=? AND id=? AND active=1',
                                          (self.workflows.clinic_id, actor.id)).fetchone()
                    if not member or member['role'] != actor.role or job['expires_at'] <= self._stamp():
                        raise WorkflowError('Staff access changed or the reminder expired.')
                else:
                    ticket = conn.execute('SELECT status,acknowledged_at FROM escalation_tickets WHERE id=?', (evidence['ticket_id'],)).fetchone()
                    if not self.config.staff_alerts_enabled or self._policy() != evidence['policy'] or not ticket or ticket['status'] != 'open' or ticket['acknowledged_at']:
                        raise WorkflowError('The alert policy or callback ownership changed.')
            executing = True
            task = self.workflows.execute(actor, job['task_id'], job['task_revision'], execution_guard=fence)
            status, outcome = task.status, 'Check the workflow receipt for provider acceptance or delivery.'
        except WorkflowError as error:
            outcome = str(error)
            if executing:
                current = self.workflows.get(actor, job['task_id'])
                if current.status in {'running', 'uncertain', 'completed', 'failed'}:
                    status = 'uncertain' if current.status == 'running' else current.status
        except EhrError:
            status = 'uncertain' if executing else 'failed'
            outcome = ('The appointment source is unavailable. No execution was claimed.' if not executing else
                       'The result could not be confirmed. Inspect the linked workflow.')
        except Exception:
            status = 'uncertain' if executing else 'failed'
            outcome = ('The result could not be confirmed. Inspect the workflow before retrying.' if executing else
                       'Validation failed before an execution claim. Inspect the request before retrying.')
            logger.warning('Automation job requires reconciliation: %s', job_id)
        with self.workflows._write() as conn:
            conn.execute("UPDATE automation_jobs SET status=?,outcome=? WHERE id=? AND claim=? AND status='running'",
                         (status, outcome, job_id, claim))

    async def serve(self, stop: asyncio.Event):
        while not stop.is_set():
            try:
                await asyncio.to_thread(self.run_due)
            except Exception:
                logger.warning('Automation poll failed; waiting jobs remain durable.')
            try:
                await asyncio.wait_for(stop.wait(), timeout=self.config.automation_poll_seconds)
            except TimeoutError:
                pass
