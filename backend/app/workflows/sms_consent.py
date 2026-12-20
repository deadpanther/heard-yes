"""Phone-level SMS suppression independent of patient identity and webhook delivery order."""
import hashlib
import re
from contextlib import closing

from app.db.database import connect
from app.db.backend import json_text
from app.workflows.models import WorkflowError

PHONE = re.compile(r'\+[1-9][0-9]{1,14}\Z')
SCHEMA = '''
CREATE TABLE IF NOT EXISTS sms_recipient_preferences (
 clinic_id TEXT NOT NULL, recipient_key TEXT NOT NULL, blocked INTEGER NOT NULL,
 last_stop_sid TEXT NOT NULL, resume_requested INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL,
 PRIMARY KEY(clinic_id,recipient_key)
);
CREATE TABLE IF NOT EXISTS sms_inbound_events (
 clinic_id TEXT NOT NULL, message_sid TEXT NOT NULL, recipient_key TEXT NOT NULL,
 action TEXT NOT NULL, received_at TEXT NOT NULL, PRIMARY KEY(clinic_id,message_sid)
);
CREATE TABLE IF NOT EXISTS sms_resume_events (
 id INTEGER PRIMARY KEY AUTOINCREMENT, clinic_id TEXT NOT NULL, recipient_key TEXT NOT NULL,
 stop_sid TEXT NOT NULL, task_id TEXT NOT NULL, actor_id TEXT NOT NULL, note TEXT NOT NULL, created_at TEXT NOT NULL
);
'''
STOP_WORDS = frozenset({'STOP', 'STOPALL', 'UNSUBSCRIBE', 'CANCEL', 'END', 'QUIT', 'REVOKE', 'OPTOUT'})
START_WORDS = frozenset({'START', 'UNSTOP'})


def recipient_key(recipient: str) -> str:
    return hashlib.sha256(recipient.encode()).hexdigest()


def action_for(opt_out_type: str | None, body: str) -> str | None:
    if opt_out_type is not None:
        return opt_out_type if opt_out_type in {'STOP', 'START'} else None
    word = body.strip().upper()
    return 'STOP' if word in STOP_WORDS else 'START' if word in START_WORDS else None


class SmsConsent:
    def __init__(self, workflows):
        self.workflows = workflows

    def receive(self, message_sid: str, sender: str, action: str) -> None:
        key, clinic, stamp = recipient_key(sender), self.workflows.clinic_id, self.workflows._stamp()
        with self.workflows._write() as conn:
            if not conn.execute('INSERT INTO sms_inbound_events VALUES (?,?,?,?,?) ON CONFLICT DO NOTHING',
                                (clinic, message_sid, key, action, stamp)).rowcount:
                return
            if action == 'STOP':
                conn.execute('INSERT INTO sms_recipient_preferences VALUES (?,?,1,?,0,?) '
                             'ON CONFLICT(clinic_id,recipient_key) DO UPDATE SET blocked=1,last_stop_sid=excluded.last_stop_sid, '
                             'resume_requested=0,updated_at=excluded.updated_at', (clinic, key, message_sid, stamp))
                conn.execute("UPDATE automation_jobs SET status='cancelled',outcome='Cancelled by recipient SMS opt-out' "
                             "WHERE clinic_id=? AND status='scheduled' AND task_id IN (SELECT id FROM workflow_tasks WHERE clinic_id=? "
                             f"AND kind='communication' AND {json_text(conn, 'body', 'payload', 'connector_id')}='twilio.sms' "
                             f"AND {json_text(conn, 'body', 'payload', 'recipient')}=?)", (clinic, clinic, sender))
            elif action == 'START':
                conn.execute('UPDATE sms_recipient_preferences SET resume_requested=1,updated_at=? '
                             'WHERE clinic_id=? AND recipient_key=? AND blocked=1', (stamp, clinic, key))

    def preference(self, recipient: str) -> dict:
        with closing(connect(self.workflows.db_path)) as conn:
            row = conn.execute('SELECT blocked,last_stop_sid,resume_requested FROM sms_recipient_preferences '
                               'WHERE clinic_id=? AND recipient_key=?', (self.workflows.clinic_id, recipient_key(recipient))).fetchone()
        return {'recipient_suppressed': bool(row and row['blocked']),
                'sms_stop_event_id': row['last_stop_sid'] if row and row['blocked'] else None,
                'sms_resume_requested': bool(row and row['blocked'] and row['resume_requested'])}

    def for_task(self, actor, task_id: str, revision: int) -> dict:
        self.workflows._scope(actor)
        if actor.role not in {'operator', 'nurse', 'clinician', 'admin'}:
            raise WorkflowError('Operational staff access is required.', 403)
        task = self.workflows.get(actor, task_id)
        self.workflows._revision(task, revision)
        if task.kind != 'communication' or task.payload.get('connector_id') != 'twilio.sms':
            raise WorkflowError('An SMS communication is required.', 422)
        return {**self.preference(task.payload['recipient']), 'task_id': task.id, 'revision': task.revision}

    def resume(self, actor, task_id: str, revision: int, stop_sid: str, note: str):
        self.workflows._scope(actor)
        if not 1 <= len(note.strip()) <= 1000:
            raise WorkflowError('A verification evidence note is required.', 422)
        note = note.strip()
        if actor.role not in {'operator', 'nurse', 'clinician', 'admin'} or actor.id == 'legacy-operator' or actor.id.startswith('automation:'):
            raise WorkflowError('An active personal staff identity is required.', 403)
        with self.workflows._write() as conn:
            member = conn.execute('SELECT role FROM workflow_staff WHERE clinic_id=? AND id=? AND active=1',
                                  (actor.clinic_id, actor.id)).fetchone()
            if not member or member['role'] != actor.role:
                raise WorkflowError('An active personal staff identity is required.', 403)
            task = self.workflows._get(conn, actor, task_id)
            self.workflows._revision(task, revision)
            if task.kind != 'communication' or task.payload.get('connector_id') != 'twilio.sms':
                raise WorkflowError('A matching SMS communication is required.', 422)
            key = recipient_key(task.payload['recipient'])
            changed = conn.execute('UPDATE sms_recipient_preferences SET blocked=0,resume_requested=0,updated_at=? '
                                   'WHERE clinic_id=? AND recipient_key=? AND blocked=1 AND resume_requested=1 AND last_stop_sid=?',
                                   (self.workflows._stamp(), actor.clinic_id, key, stop_sid)).rowcount
            if not changed:
                raise WorkflowError('The latest SMS stop or resumption request changed. Refresh and verify it again.')
            conn.execute('INSERT INTO sms_resume_events (clinic_id,recipient_key,stop_sid,task_id,actor_id,note,created_at) '
                         'VALUES (?,?,?,?,?,?,?)', (actor.clinic_id, key, stop_sid, task.id, actor.id, note, self.workflows._stamp()))
            self.workflows._event(conn, task, actor, 'sms_recipient_resumed', 'Staff verified latest stop event ' + stop_sid)
        return {**self.preference(task.payload['recipient']), 'task_id': task.id, 'revision': task.revision}
