"""Clinic-scoped requests, immutable review approvals, and durable external execution."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from contextlib import closing, contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

from pydantic import ValidationError

from app.core.config import settings
from app.db.backend import Row, begin_write, table_columns, json_text, is_postgres
from app.db.database import connect
from app.workflows.models import (
    CLINICAL_KINDS, PAYLOAD_MODELS, Actor, Approval, Event, Task, TaskDetail, TaskKind,
    TaskStatus, WorkflowError,
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS workflow_tasks (
 id TEXT PRIMARY KEY, clinic_id TEXT NOT NULL, session_id TEXT, patient_id TEXT,
 kind TEXT NOT NULL, status TEXT NOT NULL, revision INTEGER NOT NULL,
 content_hash TEXT NOT NULL, created_by TEXT NOT NULL, created_at TEXT NOT NULL,
 updated_at TEXT NOT NULL, lease_until TEXT, body TEXT NOT NULL,
 public_payload TEXT NOT NULL DEFAULT '{}', public_title TEXT,
 idempotency_scope TEXT, idempotency_key TEXT,
 UNIQUE(clinic_id, idempotency_scope, idempotency_key)
);
CREATE INDEX IF NOT EXISTS workflow_tasks_clinic_status ON workflow_tasks(clinic_id, status, updated_at);
CREATE INDEX IF NOT EXISTS workflow_tasks_session ON workflow_tasks(clinic_id, session_id, patient_id);
CREATE TABLE IF NOT EXISTS workflow_events (
 id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL REFERENCES workflow_tasks(id),
 actor_id TEXT NOT NULL, action TEXT NOT NULL, revision INTEGER NOT NULL, created_at TEXT NOT NULL, note TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS workflow_events_task ON workflow_events(task_id, id);
CREATE TABLE IF NOT EXISTS workflow_delivery_events (
 provider TEXT NOT NULL, external_id TEXT NOT NULL, status TEXT NOT NULL, received_at TEXT NOT NULL,
 PRIMARY KEY (provider, external_id, status)
);
CREATE TABLE IF NOT EXISTS clinical_access_events (
 id INTEGER PRIMARY KEY AUTOINCREMENT, clinic_id TEXT NOT NULL, actor_id TEXT NOT NULL,
 patient_id TEXT NOT NULL, action TEXT NOT NULL, created_at TEXT NOT NULL
);
"""
EDITABLE = frozenset({'submitted', 'in_review', 'approved', 'failed'})
# Provider delivery statuses by how far along a message is. A callback never moves a receipt back
# (they can arrive out of order); terminal outcomes share the top rank, so the first one stands.
DELIVERY_RANK = {'accepted': 0, 'scheduled': 0, 'queued': 0, 'sending': 1, 'sent': 2,
                 'delivered': 3, 'read': 3, 'undelivered': 3, 'failed': 3, 'canceled': 3}
DELIVERY_FAILED = frozenset({'undelivered', 'failed', 'canceled'})
STAFF = frozenset({'operator', 'nurse', 'clinician', 'admin', 'auditor'})
CLINICAL_EDIT = frozenset({'nurse', 'clinician'})
AUTHOR_FIELDS = {
    'medication_review': {'draft', 'sources', 'missing_information', 'reconciliation'},
    'results': {'clinician_explanation'},
}


def _json(value) -> str:
    def check_text(item):
        if isinstance(item, str) and '\x00' in item:
            raise WorkflowError('Workflow text cannot contain a null character.', 422)
        if isinstance(item, dict):
            for key, content in item.items():
                check_text(key)
                check_text(content)
        elif isinstance(item, (list, tuple)):
            for content in item:
                check_text(content)
    check_text(value)
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False)


def _actor_id(actor: Actor) -> str:
    if actor.role == 'caller':
        return 'caller-' + hashlib.sha256((actor.session_id or '').encode()).hexdigest()[:20]
    return actor.id


def _content(kind: str, patient_id: str | None, payload: dict) -> str:
    return hashlib.sha256(_json({'kind': kind, 'patient_id': patient_id, 'payload': payload}).encode()).hexdigest()


def _payload(kind: str, payload: dict) -> dict:
    model = PAYLOAD_MODELS.get(kind)
    if model is None:
        raise WorkflowError('Unknown workflow kind.', 422)
    try:
        return model.model_validate(payload).model_dump(mode='json')
    except ValidationError:
        raise WorkflowError('The workflow payload does not match its required fields.', 422) from None


class WorkflowService:
    def __init__(self, db_path: str | Path | None = None, clinic_id: str = 'default', hub=None,
                 clock: Callable[[], datetime] | None = None, *, chart_reader=None):
        self.db_path, self.clinic_id, self.hub = db_path, clinic_id, hub
        self.chart_reader = chart_reader
        from app.profiles import active
        self.allowed_kinds = active().workflow_kinds
        self.clock = clock or (lambda: datetime.now(UTC))
        from app.clinical.medications import SCHEMA as MEDICATION_SCHEMA
        from app.clinical.medications import snapshot_trigger
        from app.workflows.automation import SCHEMA as AUTOMATION_SCHEMA
        from app.workflows.sms_consent import SCHEMA as SMS_SCHEMA
        with closing(connect(db_path)) as conn:
            conn.executescript(SCHEMA + MEDICATION_SCHEMA + AUTOMATION_SCHEMA + SMS_SCHEMA)
            conn.executescript(snapshot_trigger(is_postgres(conn)))
            columns = table_columns(conn, 'workflow_tasks')
            if 'public_payload' not in columns:
                conn.execute("ALTER TABLE workflow_tasks ADD COLUMN public_payload TEXT NOT NULL DEFAULT '{}'")
            if 'public_title' not in columns:
                conn.execute('ALTER TABLE workflow_tasks ADD COLUMN public_title TEXT')
            conn.commit()

    def _now(self) -> datetime:
        now = self.clock()
        return now.replace(tzinfo=UTC) if now.tzinfo is None else now.astimezone(UTC)

    def _stamp(self) -> str:
        return self._now().isoformat(timespec='microseconds')

    def _scope(self, actor: Actor) -> None:
        if actor.clinic_id != self.clinic_id:
            raise WorkflowError('Workflow not found.', 404)
        if actor.role == 'caller' and not actor.session_id:
            raise WorkflowError('A caller session is required.', 403)

    @contextmanager
    def _write(self):
        with closing(connect(self.db_path)) as conn, conn:
            begin_write(conn)
            yield conn

    @staticmethod
    def _decode(row: Row) -> Task:
        return Task.model_validate({**json.loads(row['body']), 'session_id': row['session_id']})

    def _event(self, conn, task: Task, actor: Actor | None, action: str, note: str = '') -> None:
        conn.execute('INSERT INTO workflow_events (task_id,actor_id,action,revision,created_at,note) VALUES (?,?,?,?,?,?)',
                     (task.id, _actor_id(actor) if actor else 'system', action, task.revision, self._stamp(), note[:4000]))

    def _save(self, conn, task: Task, *, lease_until: str | None = None) -> None:
        conn.execute('UPDATE workflow_tasks SET status=?, revision=?, content_hash=?, updated_at=?, lease_until=?, body=? '
                     'WHERE id=? AND clinic_id=?', (task.status, task.revision, task.content_hash, task.updated_at,
                     lease_until, _json(task.model_dump(mode='json')), task.id, self.clinic_id))

    def _recover(self, conn, task: Task) -> Task:
        row = conn.execute('SELECT lease_until FROM workflow_tasks WHERE id=?', (task.id,)).fetchone()
        if task.status == 'running' and row['lease_until'] and row['lease_until'] <= self._stamp():
            task = task.model_copy(update={'status': 'uncertain', 'revision': task.revision + 1,
                                           'updated_at': self._stamp(), 'receipt': {
                'provider': 'execution-recovery', 'status': 'uncertain',
                'summary': 'Execution did not finish before its lease expired. Verify the external result before retrying.'}})
            self._save(conn, task)
            self._event(conn, task, None, 'execution_uncertain')
        return task

    def _get(self, conn, actor: Actor, task_id: str) -> Task:
        self._scope(actor)
        row = conn.execute('SELECT * FROM workflow_tasks WHERE id=? AND clinic_id=?', (task_id, self.clinic_id)).fetchone()
        if row is None:
            raise WorkflowError('Workflow not found.', 404)
        task = self._decode(row)
        if task.kind not in self.allowed_kinds:
            raise WorkflowError('Workflow not found.', 404)
        if actor.role == 'caller' and (task.session_id != actor.session_id or task.patient_id != actor.patient_id):
            raise WorkflowError('Workflow not found.', 404)
        return self._recover(conn, task)

    @staticmethod
    def _revision(task: Task, revision: int) -> None:
        if task.revision != revision:
            raise WorkflowError('This workflow changed. Refresh it before taking another action.')

    @staticmethod
    def _writer(actor: Actor) -> None:
        if actor.role == 'auditor':
            raise WorkflowError('This identity has read-only access.', 403)

    @staticmethod
    def _author(actor: Actor, kind: str, payload: dict) -> None:
        if kind == 'documentation' and actor.role not in CLINICAL_EDIT:
            raise WorkflowError('Clinical draft authoring requires a nurse or clinician.', 403)
        if actor.role not in CLINICAL_EDIT and any(payload.get(f) for f in AUTHOR_FIELDS.get(kind, set())):
            raise WorkflowError('Clinical author fields require a nurse or clinician.', 403)
        if kind == 'knowledge' and actor.role == 'caller' and payload.get('source_references'):
            raise WorkflowError('Source references are staff-only; staff attach the approved sources.', 403)
        if kind == 'quality' and actor.role == 'caller':
            raise WorkflowError('Operational review requires staff access.', 403)

    def _view(self, actor: Actor, task: Task) -> Task:
        limited_clinical = task.kind in CLINICAL_KINDS and actor.role in {'operator', 'auditor'}
        if actor.role != 'caller' and not limited_clinical:
            return task
        with closing(connect(self.db_path)) as conn:
            row = conn.execute('SELECT public_payload,public_title FROM workflow_tasks WHERE id=? AND clinic_id=?',
                               (task.id, self.clinic_id)).fetchone()
        payload = json.loads(row['public_payload']) if row else {}
        title = (row['public_title'] if row else None) or task.kind.replace('_', ' ').capitalize() + ' request'
        if actor.role == 'caller':
            return task.model_copy(update={'title': title, 'payload': payload, 'approval': None,
                                           'assigned_to': None, 'receipt': None})
        approval = task.approval.model_copy(update={'note': ''}) if task.approval else None
        receipt = ({'provider': 'clinical-review', 'status': task.receipt.get('status', 'unknown'),
                    'summary': 'Clinical review details are available only to authorized clinical staff.'}
                   if task.receipt else None)
        return task.model_copy(update={'title': title, 'payload': payload, 'approval': approval, 'receipt': receipt})

    def submit(self, actor: Actor, kind: TaskKind, payload: dict, *, title: str | None = None,
               session_id: str | None = None, patient_id: str | None = None,
               idempotency_key: str | None = None) -> Task:
        self._scope(actor)
        self._writer(actor)
        if kind not in self.allowed_kinds:
            raise WorkflowError('This workflow kind is unavailable for this business.', 403)
        payload = _payload(kind, payload)
        self._author(actor, kind, payload)
        if actor.role == 'caller':
            if session_id not in (None, actor.session_id) or patient_id not in (None, actor.patient_id):
                raise WorkflowError('A caller cannot submit a request for another session or patient.', 403)
            session_id, patient_id = actor.session_id, actor.patient_id
        if idempotency_key is not None and not 1 <= len(idempotency_key) <= 200:
            raise WorkflowError('Invalid idempotency key.', 422)
        if title is not None and not 1 <= len(title.strip()) <= 200:
            raise WorkflowError('Title must be between 1 and 200 characters.', 422)
        title = title.strip() if title else kind.replace('_', ' ').capitalize() + ' request'
        content_hash = _content(kind, patient_id, payload)
        scope = _actor_id(actor) + ':' + (session_id or '')
        with self._write() as conn:
            if idempotency_key:
                row = conn.execute('SELECT * FROM workflow_tasks WHERE clinic_id=? AND idempotency_scope=? '
                                   'AND idempotency_key=?', (self.clinic_id, scope, idempotency_key)).fetchone()
                if row:
                    old = self._decode(row)
                    if old.content_hash != content_hash or old.title != title:
                        raise WorkflowError('This idempotency key was already used for different content.')
                    return self._view(actor, old)
            stamp = self._stamp()
            task = Task(id='TSK-' + uuid4().hex, clinic_id=self.clinic_id, session_id=session_id,
                        patient_id=patient_id, kind=kind, title=title, payload=payload, status='submitted',
                        revision=1, content_hash=content_hash, created_by=_actor_id(actor),
                        created_at=stamp, updated_at=stamp)
            conn.execute('INSERT INTO workflow_tasks (id,clinic_id,session_id,patient_id,kind,status,revision,'
                         'content_hash,created_by,created_at,updated_at,body,idempotency_scope,idempotency_key,public_payload,public_title) '
                         'VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)', (task.id, task.clinic_id, session_id, patient_id,
                         kind, task.status, 1, content_hash, task.created_by, stamp, stamp,
                         _json(task.model_dump(mode='json')), scope, idempotency_key,
                         _json({k: v for k, v in payload.items() if k not in AUTHOR_FIELDS.get(kind, set())}
                               if actor.role in {'caller', 'operator'} else {}),
                         title if actor.role in {'caller', 'operator'} else None))
            self._event(conn, task, actor, 'submitted')
        return self._view(actor, task)

    def list(self, actor: Actor, status: TaskStatus | None = None, kind: TaskKind | None = None) -> list[Task]:
        self._scope(actor)
        allowed = sorted(self.allowed_kinds)
        if not allowed:
            return []
        clauses, values = ['clinic_id=?', 'kind IN (' + ','.join('?' for _ in allowed) + ')'], [self.clinic_id, *allowed]
        if actor.role == 'caller':
            clauses += ['session_id=?', 'patient_id IS NOT DISTINCT FROM ?']
            values += [actor.session_id, actor.patient_id]
        if status:
            clauses.append('status=?')
            values.append(status)
        if kind:
            clauses.append('kind=?')
            values.append(kind)
        with self._write() as conn:
            rows = conn.execute('SELECT * FROM workflow_tasks WHERE ' + ' AND '.join(clauses) +
                                ' ORDER BY created_at DESC LIMIT 200', values).fetchall()
            return [self._view(actor, self._recover(conn, self._decode(r))) for r in rows]

    def get(self, actor: Actor, task_id: str) -> TaskDetail:
        with self._write() as conn:
            task = self._get(conn, actor, task_id)
            events = [] if actor.role == 'caller' else [Event(**dict(r)) for r in conn.execute(
                'SELECT * FROM workflow_events WHERE task_id=? ORDER BY id', (task.id,))]
            if task.kind in CLINICAL_KINDS and actor.role in {'operator', 'auditor'}:
                events = [event.model_copy(update={'note': ''}) for event in events]
            shown = self._view(actor, task)
            return TaskDetail(**shown.model_dump(mode='python'), session_id=shown.session_id, events=events)

    def revise(self, actor: Actor, task_id: str, revision: int, payload: dict, note: str = '') -> Task:
        self._writer(actor)
        with self._write() as conn:
            task = self._get(conn, actor, task_id)
            self._revision(task, revision)
            if task.status not in EDITABLE:
                raise WorkflowError('This workflow cannot be edited in its current state.')
            if task.kind in CLINICAL_KINDS and actor.role not in CLINICAL_EDIT:
                raise WorkflowError('Clinical payload changes require a nurse or clinician.', 403)
            payload = _payload(task.kind, payload)
            self._author(actor, task.kind, payload)
            if task.kind == 'communication' and any(payload.get(k) != task.payload.get(k)
                                                    for k in (payload.keys() | task.payload.keys()) - {'consent'}):
                # Consent covers the exact recipient, channel and text; staff re-record it in its own revision.
                payload = {**payload, 'consent': False}
            task = task.model_copy(update={'payload': payload, 'content_hash': _content(task.kind, task.patient_id, payload),
                'status': 'in_review', 'revision': task.revision + 1, 'approval': None, 'receipt': None,
                'updated_at': self._stamp()})
            self._save(conn, task)
            self._event(conn, task, actor, 'revised', note)
            return self._view(actor, task)

    def assign(self, actor: Actor, task_id: str, revision: int, assignee: str) -> Task:
        if actor.role not in STAFF - {'auditor'}:
            raise WorkflowError('Assigning a workflow requires staff access.', 403)
        if not 1 <= len(assignee.strip()) <= 200:
            raise WorkflowError('A staff assignee is required.', 422)
        with self._write() as conn:
            task = self._get(conn, actor, task_id)
            self._revision(task, revision)
            if task.status not in EDITABLE:
                raise WorkflowError('This workflow cannot be assigned in its current state.')
            self._keeps_clinical_decision(actor, task)
            task = task.model_copy(update={'assigned_to': assignee.strip(), 'status': 'in_review',
                'revision': task.revision + 1, 'approval': None, 'updated_at': self._stamp()})
            self._save(conn, task)
            self._event(conn, task, actor, 'assigned', assignee.strip())
            return self._view(actor, task)

    @staticmethod
    def _keeps_clinical_decision(actor: Actor, task: Task) -> None:
        if task.kind in CLINICAL_KINDS and task.approval is not None and actor.role != 'clinician':
            raise WorkflowError('Only a clinician can reopen or cancel a clinician-approved review.', 403)

    @staticmethod
    def _reviewer(actor: Actor, task: Task) -> None:
        if actor.role not in STAFF - {'auditor'}:
            raise WorkflowError('Workflow review requires staff access.', 403)
        if task.kind in CLINICAL_KINDS and actor.role != 'clinician':
            raise WorkflowError('This review requires an authenticated clinician.', 403)

    def decide(self, actor: Actor, task_id: str, revision: int, decision: str = 'approve', note: str = '') -> Task:
        if decision not in ('approve', 'reject'):
            raise WorkflowError('Decision must be approve or reject.', 422)
        if decision == 'approve':
            self._medication_preflight(actor, task_id, revision, execution=False)
        with self._write() as conn:
            task = self._get(conn, actor, task_id)
            self._reviewer(actor, task)
            self._revision(task, revision)
            if task.status not in {'submitted', 'in_review', 'failed'}:
                raise WorkflowError('This workflow is not awaiting a decision.')
            if decision == 'approve' and task.kind == 'communication' and not task.payload.get('consent'):
                raise WorkflowError('Recorded consent is required before approving a communication.', 422)
            if decision == 'approve' and task.kind == 'medication_review' and task.payload.get('missing_information'):
                raise WorkflowError('Resolve the listed missing information before approving this review.', 422)
            new_revision = task.revision + 1
            approval = Approval(actor_id=actor.id, role=actor.role, revision=new_revision,
                                content_hash=task.content_hash, decided_at=self._stamp(), note=note[:4000])
            task = task.model_copy(update={'status': 'approved' if decision == 'approve' else 'rejected',
                'revision': new_revision, 'approval': approval if decision == 'approve' else None, 'updated_at': self._stamp()})
            self._save(conn, task)
            self._event(conn, task, actor, 'approved' if decision == 'approve' else 'rejected', note)
            return task

    def execute(self, actor: Actor, task_id: str, revision: int, *, execution_guard=None) -> Task:
        self._medication_preflight(actor, task_id, revision, execution=True)
        with self._write() as conn:
            task = self._get(conn, actor, task_id)
            self._reviewer(actor, task)
            self._revision(task, revision)
            if task.status != 'approved' or task.approval is None or task.approval.content_hash != task.content_hash \
                    or task.approval.revision != task.revision:
                raise WorkflowError('Execution requires approval of this exact revision.')
            if task.kind == 'communication' and not task.payload.get('consent'):
                raise WorkflowError('Recorded consent is required before sending.', 422)
            if execution_guard is not None:
                execution_guard(conn)
            elif task.created_by == 'automation:staff-alert' or conn.execute(
                    "SELECT 1 FROM automation_jobs WHERE task_id=? AND clinic_id=? AND task_revision=? AND status IN ('scheduled','running','uncertain')",
                    (task.id, task.clinic_id, task.revision)).fetchone():
                raise WorkflowError('This communication is managed by automation. Check or cancel its waiting job first.')
            if task.kind == 'communication' and task.patient_id and conn.execute(
                    'SELECT 1 FROM communication_preferences WHERE clinic_id=? AND patient_id=? AND connector_id=? AND opted_out=1',
                    (task.clinic_id, task.patient_id, task.payload['connector_id'])).fetchone():
                raise WorkflowError('This patient has opted out of this message channel.', 422)
            if task.kind == 'communication' and task.payload.get('connector_id') == 'twilio.sms':
                from app.workflows.sms_consent import recipient_key
                if conn.execute('SELECT 1 FROM sms_recipient_preferences WHERE clinic_id=? AND recipient_key=? AND blocked=1',
                                (task.clinic_id, recipient_key(task.payload['recipient']))).fetchone():
                    raise WorkflowError('This SMS recipient is suppressed after an inbound opt-out.', 422)
            task = task.model_copy(update={'status': 'running', 'revision': task.revision + 1, 'updated_at': self._stamp()})
            timeout = max(180, float(getattr(settings, 'integration_timeout_seconds', 10)) * 3 + 60)
            self._save(conn, task, lease_until=(self._now() + timedelta(seconds=timeout)).isoformat(timespec='microseconds'))
            self._event(conn, task, actor, 'execution_started')
        # The durable claim is committed before any external I/O, so concurrent requests cannot send twice.
        try:
            if task.kind == 'communication':
                if self.hub is None:
                    from app.integrations.hub import IntegrationHub
                    self.hub = IntegrationHub()
                call = ({'patient_id': task.patient_id, 'task_id': task.id}
                        if task.payload['connector_id'] == 'phone.call' else {})
                receipt = self.hub.dispatch(task.payload['connector_id'], task.payload,
                                            f'{self.clinic_id}:{task.id}:{task.content_hash}', **call)
                if not isinstance(receipt, dict) or receipt.get('status') not in {'sandboxed', 'accepted', 'delivered'}:
                    raise RuntimeError('Invalid connector receipt')
                if any(not isinstance(receipt.get(k), str) or not 1 <= len(receipt[k]) <= 4000
                       for k in ('provider', 'external_id', 'status', 'summary')):
                    raise RuntimeError('Invalid connector receipt')
                receipt = {k: receipt[k] for k in ('provider', 'external_id', 'status', 'summary')}
            else:
                receipt = {'provider': 'staff-review', 'external_id': task.id, 'status': 'reviewed',
                           'summary': ('Clinical review recorded. No prescription was signed or transmitted.'
                                       if task.kind in CLINICAL_KINDS else
                                       'Staff review recorded. No external action was taken.')}
            status = 'completed'
        except Exception as error:
            # Unknown failures after dispatch may hide a successful external effect; never retry them blindly.
            uncertain = bool(getattr(error, 'uncertain', True))
            status = 'uncertain' if uncertain else 'failed'
            receipt = {'provider': 'integration', 'status': status,
                       'summary': ('The external result is uncertain. Staff must verify it before retrying.' if uncertain else
                                   'The connector refused the action. Review its configuration and request before retrying.')}
        with self._write() as conn:
            current = self._get(conn, actor, task.id)
            late = current.status != 'running' or current.revision != task.revision
            if late:
                # The lease expired (or staff moved on) before the provider answered. Keep its answer as
                # evidence for reconciliation, without the recipient, and leave the status to staff.
                self._event(conn, current, actor, 'late_receipt',
                            ' '.join(str(receipt[k]) for k in ('provider', 'external_id', 'status') if receipt.get(k)))
            else:
                task = current.model_copy(update={'status': status, 'revision': current.revision + 1,
                                                  'updated_at': self._stamp(), 'receipt': receipt})
                self._save(conn, task)
                self._event(conn, task, actor, 'execution_' + status)
        if late:
            raise WorkflowError('The execution result requires reconciliation; the workflow state changed.')
        return task

    def _medication_preflight(self, actor: Actor, task_id: str, revision: int, *, execution: bool) -> None:
        # Read the source outside the write transaction. The mutation rechecks the task revision.
        task = self.get(actor, task_id)
        self._reviewer(actor, task)
        self._revision(task, revision)
        if execution and (task.status != 'approved' or task.approval is None
                          or task.approval.content_hash != task.content_hash or task.approval.revision != task.revision):
            raise WorkflowError('Execution requires approval of this exact revision.')
        if not execution and task.status not in {'submitted', 'in_review', 'failed'}:
            raise WorkflowError('This workflow is not awaiting a decision.')
        if task.kind == 'medication_review' and task.payload.get('reconciliation') is not None:
            from app.clinical.medications import MedicationWorkbench
            MedicationWorkbench(self, self.chart_reader).validate(actor, task)

    def record_delivery(self, provider: str, external_id: str, status: str, error_code: str | None = None) -> bool:
        """Apply a provider's VERIFIED delivery callback to the task whose receipt names this message.
        False for an unknown message. A replayed callback changes nothing; an older status than the
        one recorded is kept as an event only. Delivery failure moves the task to `failed` so staff see it.
        ponytail: finds the task by scanning receipts with json_extract; index it if volume grows."""
        if status not in DELIVERY_RANK:
            return False
        with self._write() as conn:
            row = conn.execute(
                f"SELECT * FROM workflow_tasks WHERE clinic_id=? AND {json_text(conn, 'body', 'receipt', 'provider')}=? "
                f"AND {json_text(conn, 'body', 'receipt', 'external_id')}=?", (self.clinic_id, provider, external_id)).fetchone()
            if row is None:
                return False
            if not conn.execute('INSERT INTO workflow_delivery_events VALUES (?,?,?,?) ON CONFLICT DO NOTHING',
                                (provider, external_id, status, self._stamp())).rowcount:
                return True  # replay: already applied
            task = self._decode(row)
            receipt = dict(task.receipt or {})
            current = receipt.get('delivery_status') or receipt.get('status', 'accepted')
            note = f'Provider status {status}' + (f', error code {error_code}' if error_code else '') + '.'
            if DELIVERY_RANK[status] <= DELIVERY_RANK.get(current, 0):
                self._event(conn, task, None, 'delivery_status_ignored', note + ' Older than the recorded status.')
                return True
            failed = status in DELIVERY_FAILED
            receipt.update(delivery_status=status, status='failed' if failed else (
                'delivered' if status in ('delivered', 'read') else receipt.get('status', 'accepted')),
                summary=('The provider reports the message was not delivered. Staff should contact the patient '
                         'another way or resend.' if failed else
                         'The provider reports delivery.' if status in ('delivered', 'read') else
                         'The provider accepted the message; delivery is not confirmed yet.'))
            task = task.model_copy(update={
                'receipt': receipt, 'revision': task.revision + 1, 'updated_at': self._stamp(),
                'status': 'failed' if failed and task.status == 'completed' else task.status})
            self._save(conn, task)
            self._event(conn, task, None, 'delivery_' + status, note)
        return True

    def cancel(self, actor: Actor, task_id: str, revision: int, note: str = '') -> Task:
        self._writer(actor)
        with self._write() as conn:
            task = self._get(conn, actor, task_id)
            self._revision(task, revision)
            if task.status not in EDITABLE:
                raise WorkflowError('This workflow cannot be cancelled in its current state.')
            self._keeps_clinical_decision(actor, task)
            task = task.model_copy(update={'status': 'cancelled', 'revision': task.revision + 1,
                                           'approval': None, 'updated_at': self._stamp()})
            self._save(conn, task)
            self._event(conn, task, actor, 'cancelled', note)
            return self._view(actor, task)

    def reconcile(self, actor: Actor, task_id: str, revision: int, outcome: str,
                  external_reference: str, note: str) -> Task:
        """Record a reviewer's external verification; never attempt or repeat a provider write."""
        if outcome not in {'completed', 'failed'}:
            raise WorkflowError('Reconciliation outcome must be completed or failed.', 422)
        if not 1 <= len(external_reference.strip()) <= 500 or not 1 <= len(note.strip()) <= 4000:
            raise WorkflowError('External reference and verification evidence note are required.', 422)
        with self._write() as conn:
            task = self._get(conn, actor, task_id)
            self._reviewer(actor, task)
            self._revision(task, revision)
            if task.status != 'uncertain':
                raise WorkflowError('Only an uncertain execution can be reconciled.')
            receipt = {'provider': 'staff-reconciliation', 'external_id': external_reference.strip(),
                       'status': 'manually_reconciled', 'outcome': outcome,
                       'summary': 'A staff reviewer recorded external verification. This is not an automatic provider delivery confirmation.',
                       'evidence_note': note.strip(), 'reviewer': actor.id}
            task = task.model_copy(update={'status': outcome, 'revision': task.revision + 1,
                                           'updated_at': self._stamp(), 'receipt': receipt, 'approval': None})
            self._save(conn, task)
            self._event(conn, task, actor, 'manually_reconciled_' + outcome, note)
            return task

    def audit(self, actor: Actor, task_id: str) -> list[Event]:
        return self.get(actor, task_id).events

    def record_chart_access(self, actor: Actor, patient_id: str, action: str = 'chart_read') -> None:
        self._scope(actor)
        if actor.role not in {'nurse', 'clinician', 'admin'}:
            raise WorkflowError('Clinical chart access requires an authorized clinical staff identity.', 403)
        with self._write() as conn:
            conn.execute('INSERT INTO clinical_access_events (clinic_id,actor_id,patient_id,action,created_at) VALUES (?,?,?,?,?)',
                         (self.clinic_id, actor.id, patient_id, action, self._stamp()))
