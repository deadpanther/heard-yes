"""Persistent human callback queue. Optional operational alerts are handled by the durable worker."""

import json
import logging
import re
import unicodedata
from contextlib import closing
from datetime import datetime
from pathlib import Path
from threading import Lock

from app.agent.state import SessionState
from app.core.clock import clinic_now
from app.db.backend import Row, DB_ERRORS, begin_write, is_postgres, table_columns
from app.db.database import connect
from app.core.config import settings
from app.schemas.staff import TicketSearch
from app.workflows.models import Actor, WorkflowError

logger = logging.getLogger(__name__)

CALLBACK_ETA = {"emergency": "immediately", "urgent": "within 1 hour", "routine": "within 1 business day"}
URGENCY_RANK = {"routine": 0, "urgent": 1, "emergency": 2}
_COLUMNS = ("session_id", "reason", "urgency", "callback_eta", "caller", "verified_patient_id",
            "requested_action", "created_at")
_ORDER = ("CASE status WHEN 'open' THEN 0 ELSE 1 END, "
          "CASE urgency WHEN 'emergency' THEN 0 WHEN 'urgent' THEN 1 ELSE 2 END, created_at, id")
OPERATIONAL_ROLES = frozenset({'operator', 'nurse', 'clinician', 'admin'})
_CALLER_FIELDS = frozenset({'first_name', 'last_name', 'dob', 'phone', 'callback_number', 'intents',
                            'specialty', 'doc_id', 'preferred_date', 'preferred_time', 'location', 'reason', 'app_id',
                            'language', 'preferred_days', 'time_of_day', 'earliest_time', 'latest_time',
                            'earliest_date', 'latest_date'})


class HumanEscalationQueue:
    """persist=False (default): in-memory, numbered from ESC-0001 per queue (tests, evals, CLI).
    persist=True: the escalation_tickets table in db_path (default: settings.database_path, read
    when a ticket is created), numbered by its AUTOINCREMENT id."""

    def __init__(self, db_path: str | Path | None = None, persist: bool = False):
        self.db_path = db_path
        self.persist = persist or db_path is not None
        self._tickets: list[dict] = []
        self._lock = Lock()

    def escalate(self, state: SessionState, reason: str, urgency: str) -> dict:
        """The session's ticket for this escalation, recorded on the conversation. Every escalation
        goes through here: a call keeps one ticket, and gets a new one only when it becomes more
        urgent (a new ticket permits a new operational alert; the old ticket keeps its own reason)."""
        conversation = state.conversation
        current = conversation.escalation_urgency
        if conversation.escalation_ticket and URGENCY_RANK[urgency] <= URGENCY_RANK[current]:
            return {"ticket_id": conversation.escalation_ticket, "urgency": current,
                    "callback_eta": CALLBACK_ETA[current]}
        ticket = self.create_ticket(state, reason, urgency)
        conversation.escalation_ticket, conversation.escalation_urgency = ticket["ticket_id"], urgency
        return ticket

    def create_ticket(self, state: SessionState, reason: str, urgency: str) -> dict:
        ticket = {
            "session_id": state.conversation.session_id,
            "reason": reason,
            "urgency": urgency,
            "callback_eta": CALLBACK_ETA[urgency],
            "caller": {**state.caller_details(),
                       **({"callback_number": state.conversation.caller_id} if state.conversation.caller_id else {})},
            "verified_patient_id": state.identity.verified_patient_id,
            # What the caller was trying to do, so staff can finish it in one call.
            "requested_action": ((state.scheduling.pending or state.workflows.pending).read_back
                                 if state.scheduling.pending or state.workflows.pending else None),
            "created_at": clinic_now().isoformat(timespec="seconds"),  # clinic wall clock, as staff read it
        }
        with self._lock:
            number = self._insert(ticket) if self.persist else None
            if number is None:  # in-memory queue, or the DB write failed: the caller still gets a ticket
                prefix = "ESC-M" if self.persist else "ESC-"  # ESC-M: never collides with a saved id
                ticket = {"ticket_id": f"{prefix}{len(self._tickets) + 1:04d}", **ticket}
                self._tickets = [*self._tickets, ticket]
            else:
                ticket = {"ticket_id": f"ESC-{number:04d}", **ticket}
        logger.warning("Escalated to human: %s (%s)", ticket["ticket_id"], urgency)
        return {k: ticket[k] for k in ("ticket_id", "urgency", "callback_eta")}

    def _insert(self, ticket: dict) -> int | None:
        """The new ticket's id, or None if it couldn't be saved. Never raises: an emergency reply
        must reach the caller even with a locked or full DB."""
        row = {**ticket, "caller": json.dumps(ticket["caller"])}
        try:
            with closing(connect(self._path())) as conn, conn:
                cursor = conn.execute(
                    f"INSERT INTO escalation_tickets ({', '.join(_COLUMNS)}) VALUES ({', '.join('?' * len(_COLUMNS))}) RETURNING id",
                    [row[c] for c in _COLUMNS])
                return cursor.fetchone()[0]
        except (*DB_ERRORS, OSError):
            logger.exception("Escalation ticket (%s) NOT SAVED; kept in memory only", ticket["urgency"])
            return None

    def _path(self) -> str | Path | None:
        return self.db_path

    @property
    def tickets(self) -> list[dict]:
        """Saved tickets (persisted queue), then those kept in memory."""
        if not self.persist:
            return list(self._tickets)
        with closing(connect(self._path())) as conn:
            rows = conn.execute(f"SELECT id, {', '.join(_COLUMNS)} FROM escalation_tickets ORDER BY id").fetchall()
        return [{"ticket_id": f"ESC-{r['id']:04d}", **{c: r[c] for c in _COLUMNS},
                 "caller": json.loads(r["caller"])} for r in rows] + list(self._tickets)

    # ---- staff queue --------------------------------------------------------------------------
    # Saved tickets, plus ESC-M tickets this process couldn't save (one worker only, so they are all
    # here). A local ticket is not proof that a notification was delivered or acknowledged.

    def queue(self, status: str = "open", limit: int = 200) -> list[dict]:
        """Tickets with this status ('open', 'resolved' or 'all'): open before resolved, then
        emergency, urgent, routine, then oldest first. Compatibility bounded list."""
        where = "" if status == "all" else "WHERE status = ?"
        with closing(connect(self._path())) as conn:
            rows = conn.execute(f"SELECT * FROM escalation_tickets {where} ORDER BY "
                                "CASE status WHEN 'open' THEN 0 ELSE 1 END, "
                                "CASE urgency WHEN 'emergency' THEN 0 WHEN 'urgent' THEN 1 ELSE 2 END, "
                                "created_at, id LIMIT ?",
                                ([status] if where else []) + [limit]).fetchall()
        unsaved = [_memory_view(t) for t in self._tickets]
        found = [_staff_view(r) for r in rows] + [t for t in unsaved if status in ("all", t["status"])]
        return sorted(found, key=lambda t: (t["status"] == "resolved", -URGENCY_RANK[t["urgency"]],
                                            t["created_at"]))[:limit]

    def search(self, search: TicketSearch) -> dict:
        """Exact full-history results; SQL indexed paging without query, streaming substring scan
        with query. No session credentials or transcript data enter the matching projection."""
        clauses, values = [], []
        if search.status != 'all':
            clauses.append('status=?')
            values.append(search.status)
        if search.urgency == 'priority':
            clauses.append("urgency IN ('emergency','urgent')")
        elif search.urgency != 'all':
            clauses.append('urgency=?')
            values.append(search.urgency)
        ownership_clause = {
            'all': '', 'unacknowledged': "status='open' AND acknowledged_at IS NULL",
            'acknowledged': 'acknowledged_at IS NOT NULL',
            'assigned': "status='open' AND assigned_to IS NOT NULL AND acknowledged_at IS NULL",
            'unassigned': "status='open' AND assigned_to IS NULL AND acknowledged_at IS NULL",
        }[search.ownership]
        if ownership_clause:
            clauses.append(ownership_clause)
        where = ' WHERE ' + ' AND '.join(clauses) if clauses else ''
        terms = _normalize(search.query).split()
        with self._lock:
            unsaved = [_memory_view(ticket) for ticket in self._tickets]
        unsaved = sorted([ticket for ticket in unsaved if _matches_filters(ticket, search)
                          and _matches_text(ticket, terms)], key=_order_key)
        offset = (search.page - 1) * search.page_size
        with closing(connect(self._path())) as conn, conn:
            # Count and selected records share a read snapshot, without taking the writer lock.
            if is_postgres(conn):
                conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
            else:
                conn.execute('BEGIN')
            if not terms:
                total = conn.execute('SELECT COUNT(*) FROM escalation_tickets' + where, values).fetchone()[0] + len(unsaved)
                start = max(0, offset - len(unsaved))
                rows = conn.execute('SELECT * FROM escalation_tickets' + where + f' ORDER BY {_ORDER} LIMIT ? OFFSET ?',
                                    [*values, search.page_size + len(unsaved), start]).fetchall()
                merged = sorted([_staff_view(row) for row in rows] + unsaved, key=_order_key)
                tickets = merged[offset - start:offset - start + search.page_size]
            else:
                # The SQL predicates prune the scan. Arbitrary normalized substrings cannot use
                # a B-tree text index; retain only the requested page, not the matched history.
                rows = _search_rows(conn, where, values)
                pending = iter(unsaved)
                memory = next(pending, None)
                total, tickets = 0, []

                def collect(ticket):
                    nonlocal total
                    if offset <= total < offset + search.page_size:
                        tickets.append(ticket)
                    total += 1

                for row in rows:
                    ticket = _staff_view(row)
                    if not _matches_text(ticket, terms):
                        continue
                    while memory is not None and _order_key(memory) < _order_key(ticket):
                        collect(memory)
                        memory = next(pending, None)
                    collect(ticket)
                while memory is not None:
                    collect(memory)
                    memory = next(pending, None)
        pages = (total + search.page_size - 1) // search.page_size
        return {'tickets': tickets, 'total': total, 'page': search.page, 'page_size': search.page_size,
                'pages': pages, 'has_previous': search.page > 1, 'has_next': search.page < pages}

    def change(self, ticket_id: str, actor: Actor, revision: int, action: str, *,
               assignee_id: str | None = None, reason: str | None = None) -> dict | None:
        """HTTP writes are authorized again under the writer lock and compare the displayed revision.
        The memory fallback changes only after its durable audit transaction has committed."""
        stamp = clinic_now().isoformat(timespec='seconds')
        if action == 'handed_over' and (not reason or not reason.strip()):
            raise WorkflowError('A handover reason is required.', 422)
        with self._lock:
            index = next((i for i, ticket in enumerate(self._tickets)
                          if ticket['ticket_id'] == ticket_id.strip().upper()), None)
            with closing(connect(self._path())) as conn, conn:
                begin_write(conn)
                self._check_actor(conn, actor)
                row = None if index is not None else conn.execute('SELECT * FROM escalation_tickets WHERE id=?',
                                                                  (_ticket_number(ticket_id),)).fetchone()
                ticket = _memory_view(self._tickets[index]) if index is not None else _staff_view(row) if row else None
                if ticket is None:
                    return None
                if ticket['revision'] != revision:
                    raise WorkflowError('This callback changed. Reload it before trying again.', 409)
                updates = self._ownership_updates(conn, ticket, actor, action, stamp, assignee_id)
                if not updates:
                    return ticket  # same owner reaccepting or already resolved at this revision
                updated = {**ticket, **updates, 'revision': revision + 1}
                if index is None:
                    columns = [*updates, 'revision']
                    changed = conn.execute('UPDATE escalation_tickets SET ' + ','.join(f'{column}=?' for column in columns)
                                           + ' WHERE id=? AND revision=?',
                                           [*(updated[column] for column in columns), row['id'], revision]).rowcount
                    if changed != 1:
                        raise WorkflowError('This callback changed. Reload it before trying again.', 409)
                details = {'revision': revision + 1, 'previous_assignee': ticket['assigned_to'],
                           'previous_accepted_by': ticket['acknowledged_by'],
                           'previous_accepted_at': ticket['acknowledged_at'], 'assignee': updated['assigned_to']}
                if reason is not None:
                    details['reason'] = reason
                self._audit(conn, actor.clinic_id, actor.id, ticket['ticket_id'], action, stamp, details)
            if index is not None:
                self._tickets[index] = {**self._tickets[index], **updates, 'revision': revision + 1}
            return updated

    @staticmethod
    def _check_actor(conn, actor: Actor) -> None:
        if actor.clinic_id != settings.clinic_id:
            raise WorkflowError('Not Found', 404)
        if table_columns(conn, 'app_clinic'):
            bound = conn.execute('SELECT clinic_id FROM app_clinic WHERE id=1').fetchone()
            if bound and bound['clinic_id'] != actor.clinic_id:
                raise WorkflowError('Not Found', 404)
        if actor.role not in OPERATIONAL_ROLES:
            raise WorkflowError('An operational staff identity is required.', 403)
        if actor.id == 'legacy-operator':
            return
        row = conn.execute('SELECT role FROM workflow_staff WHERE clinic_id=? AND id=? AND active=1',
                           (actor.clinic_id, actor.id)).fetchone()
        if not row or row['role'] != actor.role:
            raise WorkflowError('An active staff identity is required.', 403)

    @staticmethod
    def _ownership_updates(conn, ticket, actor, action, stamp, assignee_id):
        if action == 'resolved':
            if ticket['status'] == 'resolved':
                return {}
            owner = ticket['assigned_to'] or ticket['acknowledged_by']
            personal_admin = actor.role == 'admin' and actor.id != 'legacy-operator' and not actor.id.startswith('automation:')
            if owner and owner != actor.id and not personal_admin:
                raise WorkflowError('Only the owner or a personal admin can resolve an owned callback.', 403)
            return {'status': 'resolved', 'resolved_at': stamp}
        if ticket['status'] != 'open':
            raise WorkflowError('Only open callbacks can change ownership.', 409)
        if action == 'acknowledged':
            owner = ticket['assigned_to'] or ticket['acknowledged_by']
            if owner and owner != actor.id:
                raise WorkflowError('This callback belongs to another staff member. Ask for a handover.', 403)
            if ticket['acknowledged_at']:
                return {}
            return {'acknowledged_at': stamp, 'acknowledged_by': actor.id}
        if action != 'handed_over':
            raise ValueError('Unknown callback action')
        if actor.id == 'legacy-operator' or actor.id.startswith('automation:'):
            raise WorkflowError('Handover requires a personal staff identity.', 403)
        if actor.role != 'admin' and ticket['acknowledged_by'] != actor.id:
            raise WorkflowError('Only the staff member who accepted this callback or a personal admin can hand it over.', 403)
        target = conn.execute('SELECT role FROM workflow_staff WHERE clinic_id=? AND id=? AND active=1',
                              (actor.clinic_id, assignee_id)).fetchone()
        if not target or target['role'] not in OPERATIONAL_ROLES or assignee_id == 'legacy-operator' or assignee_id.startswith('automation:'):
            raise WorkflowError('Choose an active operational staff member in this business.', 422)
        if assignee_id == (ticket['assigned_to'] or ticket['acknowledged_by']):
            raise WorkflowError('Choose a different assignee.', 409)
        return {'assigned_to': assignee_id, 'assigned_at': stamp, 'assigned_by': actor.id,
                'acknowledged_at': None, 'acknowledged_by': None}

    def ticket(self, ticket_id: str) -> dict | None:
        """One ticket with its call transcript (empty if the session wasn't saved or was pruned).
        The session id stays out: it is the caller's credential, and staff don't need it."""
        found = self._unsaved(ticket_id)
        with closing(connect(self._path())) as conn:
            if found is None and (number := _ticket_number(ticket_id)) is not None:
                row = conn.execute("SELECT * FROM escalation_tickets WHERE id = ?", (number,)).fetchone()
                found = (_staff_view(row), row["session_id"]) if row else None
            if found is None:
                return None
            turns = conn.execute("SELECT speaker, text FROM session_turns WHERE session_id = ? ORDER BY seq",
                                 (found[1],)).fetchall()
        return {**found[0], "transcript": [dict(t) for t in turns]}

    def resolve(self, ticket_id: str, now: datetime | None = None, *, actor_id: str | None = None,
                clinic_id: str = 'default') -> dict | None:
        """Trusted internal helper; HTTP writes use change() for authority/revision checks.
        Mark resolved (again is a no-op: the first resolved_at stays). None if unknown."""
        stamp = (now or clinic_now()).isoformat(timespec="seconds")
        if self._unsaved(ticket_id):
            return self._memory_action(ticket_id, 'resolved', {'status': 'resolved', 'resolved_at': stamp},
                                       actor_id, clinic_id, stamp)
        if (number := _ticket_number(ticket_id)) is None:
            return None
        with closing(connect(self._path())) as conn, conn:
            changed = conn.execute("UPDATE escalation_tickets SET status = 'resolved', resolved_at = COALESCE(resolved_at, ?), revision=revision+1 "
                                   "WHERE id = ? AND status!='resolved'", (stamp, number)).rowcount
            row = conn.execute("SELECT * FROM escalation_tickets WHERE id = ?", (number,)).fetchone()
            if changed and actor_id:
                self._audit(conn, clinic_id, actor_id, ticket_id, 'resolved', stamp)
        return _staff_view(row) if row else None

    def acknowledge(self, ticket_id: str, actor_id: str, clinic_id: str) -> dict | None:
        """Trusted internal compatibility helper. HTTP acceptance goes through change()."""
        number = _ticket_number(ticket_id)
        stamp = clinic_now().isoformat(timespec='seconds')
        if self._unsaved(ticket_id):
            return self._memory_action(ticket_id, 'acknowledged', {'acknowledged_at': stamp, 'acknowledged_by': actor_id},
                                       actor_id, clinic_id, stamp)
        with closing(connect(self._path())) as conn, conn:
            changed = conn.execute("UPDATE escalation_tickets SET acknowledged_at=?, acknowledged_by=?, revision=revision+1 "
                                   "WHERE id=? AND status='open' AND acknowledged_at IS NULL AND (assigned_to IS NULL OR assigned_to=?)",
                                   (stamp, actor_id, number, actor_id)).rowcount
            row = conn.execute('SELECT * FROM escalation_tickets WHERE id=?', (number,)).fetchone()
            if changed:
                self._audit(conn, clinic_id, actor_id, ticket_id, 'acknowledged', stamp)
        return _staff_view(row) if row else None

    def _memory_action(self, ticket_id, action, updates, actor_id, clinic_id, stamp):
        with self._lock:
            for index, ticket in enumerate(self._tickets):
                if ticket['ticket_id'] != ticket_id.strip().upper():
                    continue
                if ticket.get('status') == 'resolved' or (action == 'acknowledged' and ticket.get('acknowledged_at')):
                    return _memory_view(ticket)
                if action == 'acknowledged' and ticket.get('assigned_to') not in (None, actor_id):
                    return _memory_view(ticket)
                if actor_id:
                    # If durable auditing fails, do not claim that ownership or resolution changed.
                    with closing(connect(self._path())) as conn, conn:
                        self._audit(conn, clinic_id, actor_id, ticket_id, action, stamp)
                updated = {**ticket, **updates, 'revision': ticket.get('revision', 1) + 1}
                self._tickets[index] = updated
                return _memory_view(updated)
        return None

    def note(self, ticket_id: str, action: str, clinic_id: str, actor_id: str = "automation:phone") -> None:
        """Record what happened to a ticket's caller (e.g. a live transfer) in the staff queue audit."""
        if not self.persist:
            return
        stamp = clinic_now().isoformat(timespec='seconds')
        with closing(connect(self._path())) as conn, conn:
            self._audit(conn, clinic_id, actor_id, ticket_id, action, stamp)

    @staticmethod
    def _audit(conn, clinic_id, actor_id, ticket_id, action, stamp, details=None):
        conn.execute('INSERT INTO staff_queue_events (clinic_id,actor_id,ticket_id,action,created_at,details) VALUES (?,?,?,?,?,?)',
                     (clinic_id, actor_id, ticket_id, action, stamp, json.dumps(details or {})))

    def audit_read(self, actor_id: str, clinic_id: str, ticket_id: str | None = None) -> None:
        with closing(connect(self._path())) as conn, conn:
            self._audit(conn, clinic_id, actor_id, ticket_id, 'read', clinic_now().isoformat(timespec='seconds'))

    def _unsaved(self, ticket_id: str) -> tuple[dict, str] | None:
        """(staff view, session id) of a ticket kept in memory only, if `ticket_id` is one."""
        wanted = ticket_id.strip().upper()
        return next(((_memory_view(t), t["session_id"]) for t in self._tickets if t["ticket_id"] == wanted), None)


def _ticket_number(ticket_id: str) -> int | None:
    match = re.fullmatch(r"ESC-(\d{1,9})", ticket_id.strip().upper())
    return int(match.group(1)) if match else None


def _memory_view(ticket: dict) -> dict:
    return {k: ticket.get(k) for k in _STAFF_FIELDS} | {"status": ticket.get("status", "open"),
                                                    'caller': _caller_view(ticket['caller']),
                                                    'revision': ticket.get('revision', 1)}


_STAFF_FIELDS = ("ticket_id", "status", "urgency", "callback_eta", "reason", "caller", "verified_patient_id",
                 "requested_action", "created_at", "resolved_at", "acknowledged_at", "acknowledged_by",
                 'revision', 'assigned_to', 'assigned_at', 'assigned_by')


def _staff_view(row: Row) -> dict:
    return {"ticket_id": f"ESC-{row['id']:04d}", "status": row["status"], "urgency": row["urgency"],
            "callback_eta": row["callback_eta"], "reason": row["reason"], "caller": _caller_view(json.loads(row["caller"])),
            "verified_patient_id": row["verified_patient_id"], "requested_action": row["requested_action"],
            "created_at": row["created_at"], "resolved_at": row["resolved_at"],
            "acknowledged_at": row["acknowledged_at"], "acknowledged_by": row["acknowledged_by"],
            'revision': row['revision'], 'assigned_to': row['assigned_to'],
            'assigned_at': row['assigned_at'], 'assigned_by': row['assigned_by']}


def _order_key(ticket: dict) -> tuple:
    memory = ticket['ticket_id'].startswith('ESC-M')
    return (ticket['status'] == 'resolved', -URGENCY_RANK[ticket['urgency']], ticket['created_at'],
            memory, int(ticket['ticket_id'].removeprefix('ESC-M' if memory else 'ESC-')))


def _search_rows(conn, where, values):
    """Keyset batches bound driver buffering too (psycopg's ordinary cursor buffers results)."""
    last = None
    while True:
        after = (' AND ' if where else ' WHERE ') + f'({_ORDER}) > (?,?,?,?)' if last else ''
        rows = conn.execute('SELECT * FROM escalation_tickets' + where + after + f' ORDER BY {_ORDER} LIMIT 256',
                            [*values, *last] if last else values).fetchall()
        if not rows:
            return
        yield from rows
        row = rows[-1]
        last = (0 if row['status'] == 'open' else 1, 2 - URGENCY_RANK[row['urgency']], row['created_at'], row['id'])


def _normalize(value: str) -> str:
    return ''.join(character for character in unicodedata.normalize('NFKD', value)
                   if not unicodedata.category(character).startswith('M')).casefold()


def _caller_view(caller: dict) -> dict:
    return {key: value for key, value in caller.items() if key in _CALLER_FIELDS and isinstance(value, str)}


def _matches_text(ticket: dict, terms: list[str]) -> bool:
    text = _normalize(' '.join([ticket['ticket_id'], ticket['reason'], ticket['requested_action'] or '',
                               ticket['acknowledged_by'] or '', ticket['assigned_to'] or '',
                               *ticket['caller'].values()]))
    phones = [re.sub(r'\D', '', ticket['caller'].get(key, '')) for key in ('phone', 'callback_number')]
    return all(term in text or (re.fullmatch(r'[\d()+.\-]+', term) and (digits := re.sub(r'\D', '', term))
                               and any(digits in phone for phone in phones)) for term in terms)


def _matches_filters(ticket: dict, search: TicketSearch) -> bool:
    if search.status != 'all' and search.status != ticket['status']:
        return False
    if search.urgency == 'priority' and ticket['urgency'] == 'routine':
        return False
    if search.urgency not in ('all', 'priority') and ticket['urgency'] != search.urgency:
        return False
    accepted = ticket['acknowledged_at'] is not None
    return {'all': True, 'acknowledged': accepted,
            'unacknowledged': ticket['status'] == 'open' and not accepted,
            'assigned': ticket['status'] == 'open' and not accepted and ticket['assigned_to'] is not None,
            'unassigned': ticket['status'] == 'open' and not accepted and ticket['assigned_to'] is None}[search.ownership]


human_queue = HumanEscalationQueue(persist=True)  # the app's queue: tickets go to settings.database_path
