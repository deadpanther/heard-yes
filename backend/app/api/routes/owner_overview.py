"""Operational projections only; recovery actions remain in the authorized workbench."""
from contextlib import closing
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from app.agent.escalation import human_queue
from app.api.routes.staff import QueueActor
from app.api.routes.workflows import service
from app.core.config import settings
from app.db.backend import DB_ERRORS
from app.db.database import connect
from app.schemas.staff import TicketSearch
from app.workflows.models import WorkflowError

router = APIRouter(prefix='/staff/overview', tags=['owner overview'])


class Metric(BaseModel):
    label: str
    value: int = Field(ge=0)


class AttentionItem(BaseModel):
    id: str
    label: str
    status: str
    href: str


class ReadyPanel(BaseModel):
    status: Literal['ready'] = 'ready'
    checked_at: str
    metrics: list[Metric]
    items: list[AttentionItem]
    action: str
    href: str


class UnavailablePanel(BaseModel):
    status: Literal['unavailable', 'disabled']
    checked_at: str
    message: str
    action: str
    href: str


Panel = ReadyPanel | UnavailablePanel


def callbacks(actor) -> dict:
    opened = human_queue.search(TicketSearch(page_size=5))
    unowned = human_queue.search(TicketSearch(ownership='unacknowledged', page_size=1))
    priority = human_queue.search(TicketSearch(urgency='priority', page_size=1))
    human_queue.audit_read(actor.id, actor.clinic_id)
    return {'metrics': [{'label': 'Open callbacks', 'value': opened['total']},
                        {'label': 'Awaiting acceptance', 'value': unowned['total']},
                        {'label': 'Urgent or emergency', 'value': priority['total']}],
            'items': [{'id': t['ticket_id'], 'label': f"{t['urgency'].capitalize()} callback", 'status': t['status'],
                       'href': '/staff#callback=' + t['ticket_id']} for t in opened['tickets']]}


def workflows(request: Request, actor) -> dict:
    configured = service(request)
    configured._scope(actor)
    allowed = sorted(configured.allowed_kinds)
    if not allowed:
        return {'metrics': [], 'items': []}
    marks = ','.join('?' for _ in allowed)
    # Expired execution leases also need inspection; opening the workbench performs its durable recovery.
    state = "CASE WHEN status='running' AND lease_until IS NOT NULL AND lease_until<=? THEN 'uncertain' ELSE status END"
    where = f'clinic_id=? AND kind IN ({marks})'
    with closing(connect(configured.db_path)) as conn:
        rows = conn.execute(f'SELECT {state} AS state,COUNT(*) AS n FROM workflow_tasks WHERE {where} '
                            'GROUP BY state', [configured._stamp(), actor.clinic_id, *allowed]).fetchall()
        counts = {row['state']: row['n'] for row in rows}
        items = conn.execute(f'SELECT id,kind,{state} AS state FROM workflow_tasks WHERE {where} '
                             "AND (status IN ('failed','uncertain') OR (status='running' AND lease_until<=?)) "
                             'ORDER BY updated_at,id LIMIT 5',
                             [configured._stamp(), actor.clinic_id, *allowed, configured._stamp()]).fetchall()
    return {'metrics': [{'label': 'Awaiting review', 'value': counts.get('submitted', 0) + counts.get('in_review', 0)},
                        {'label': 'Needs verification', 'value': counts.get('uncertain', 0)},
                        {'label': 'Failed requests', 'value': counts.get('failed', 0)}],
            'items': [{'id': row['id'], 'label': row['kind'].replace('_', ' ').capitalize(),
                       'status': row['state'], 'href': '/workbench#request=' + row['id']} for row in items]}


def delivery(request: Request, actor) -> dict:
    configured = service(request)
    configured._scope(actor)
    allowed = sorted(configured.allowed_kinds)
    if not allowed:
        return {'metrics': [], 'items': []}
    marks = ','.join('?' for _ in allowed)
    state = "CASE WHEN j.status='running' AND j.lease_until IS NOT NULL AND j.lease_until<=? THEN 'uncertain' ELSE j.status END"
    where = f'j.clinic_id=? AND t.clinic_id=j.clinic_id AND t.kind IN ({marks})'
    source = 'automation_jobs j JOIN workflow_tasks t ON t.id=j.task_id'
    with closing(connect(configured.db_path)) as conn:
        rows = conn.execute(f'SELECT {state} AS state,COUNT(*) AS n FROM {source} WHERE {where} GROUP BY state',
                            [configured._stamp(), actor.clinic_id, *allowed]).fetchall()
        counts = {row['state']: row['n'] for row in rows}
        items = conn.execute(f'SELECT j.id,j.task_id,j.kind,{state} AS state FROM {source} WHERE {where} '
                             "AND (j.status IN ('failed','uncertain') OR (j.status='running' AND j.lease_until<=?)) "
                             'ORDER BY j.due_at,j.id LIMIT 5',
                             [configured._stamp(), actor.clinic_id, *allowed, configured._stamp()]).fetchall()
    return {'metrics': [{'label': 'Scheduled deliveries', 'value': counts.get('scheduled', 0)},
                        {'label': 'Uncertain deliveries', 'value': counts.get('uncertain', 0)},
                        {'label': 'Failed deliveries', 'value': counts.get('failed', 0)}],
            'items': [{'id': row['id'], 'label': row['kind'].replace('_', ' ').capitalize(),
                       'status': row['state'], 'href': '/workbench#request=' + row['task_id']} for row in items]}


def panel(read, *, action: str, href: str, enabled: bool = True) -> Panel:
    stamp = datetime.now(UTC).isoformat()
    if not enabled:
        return UnavailablePanel(status='disabled', checked_at=stamp, message='Workflows are disabled in this installation.',
                                action=action, href=href)
    try:
        return ReadyPanel(checked_at=stamp, action=action, href=href, **read())
    except (*DB_ERRORS, WorkflowError, ValueError):
        return UnavailablePanel(status='unavailable', checked_at=stamp,
                                message='This section could not be checked. Open its workspace or refresh to try again.',
                                action=action, href=href)


@router.get('')
def overview(request: Request, actor: QueueActor):
    return {'actor': {'id': actor.id, 'role': actor.role, 'clinic_id': actor.clinic_id},
            'automation_enabled': settings.automation_enabled,
            'callbacks': panel(lambda: callbacks(actor), action='Open callback queue', href='/staff'),
            'workflows': panel(lambda: workflows(request, actor), action='Review requests', href='/workbench',
                               enabled=settings.workflow_enabled),
            'delivery': panel(lambda: delivery(request, actor), action='Inspect delivery outcomes', href='/workbench',
                              enabled=settings.workflow_enabled)}
