"""Staff queue: the escalation tickets the assistant created, for clinic staff to call back.

Staff identities are enrolled per clinic. A legacy shared operator token remains supported.
Responses carry patient details: no-store (middleware), and nothing from them is logged.
Access, acknowledgement, and resolution are audited under the authenticated identity.
"""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request

from app.agent.escalation import OPERATIONAL_ROLES, human_queue
from app.core.config import settings
from app.schemas.staff import (StaffTicket, StaffTicketDetail, TicketList, TicketSearch, TicketSearchResult,
                               TicketRevision, TicketHandover, StaffRoster)
from app.workflows.auth import StaffIdentityStore, staff_actor
from app.workflows.models import Actor, WorkflowError


def _queue_actor(request: Request) -> Actor:
    if not settings.staff_api_token and not settings.staff_oidc_issuer and not StaffIdentityStore().members(settings.clinic_id):
        raise HTTPException(404, 'Not Found')
    actor = staff_actor(request)
    if actor.clinic_id != settings.clinic_id:
        raise HTTPException(404, 'Not Found')
    if actor.role not in {'operator', 'nurse', 'clinician', 'admin'}:
        raise HTTPException(403, 'Callback queue access requires an operational staff role.')
    return actor


QueueActor = Annotated[Actor, Depends(_queue_actor)]
router = APIRouter(prefix='/staff', tags=['staff'])


def _found(ticket: dict | None) -> dict:
    if ticket is None:
        raise HTTPException(status_code=404, detail="Ticket not found.")
    return ticket


@router.get("/tickets")
def list_tickets(actor: QueueActor, status: Literal["open", "resolved", "all"] = "open") -> TicketList:
    human_queue.audit_read(actor.id, actor.clinic_id)
    return TicketList(tickets=human_queue.queue(status))


@router.post('/tickets/search')
def search_tickets(body: TicketSearch, actor: QueueActor) -> TicketSearchResult:
    result = human_queue.search(body)
    human_queue.audit_read(actor.id, actor.clinic_id)
    return TicketSearchResult(**result)


@router.get('/roster')
def staff_roster(actor: QueueActor) -> StaffRoster:
    # Operations needs only active assignees, never credentials or enrollment metadata.
    members = [member for member in StaffIdentityStore().members(actor.clinic_id)
               if member['role'] in OPERATIONAL_ROLES and member['id'] != 'legacy-operator'
               and not member['id'].startswith('automation:')]
    personal = actor.id != 'legacy-operator' and not actor.id.startswith('automation:')
    return StaffRoster(actor={'id': actor.id, 'role': actor.role, 'personal': personal}, members=members)


@router.get("/tickets/{ticket_id}")
def get_ticket(ticket_id: str, actor: QueueActor) -> StaffTicketDetail:
    result = _found(human_queue.ticket(ticket_id))
    human_queue.audit_read(actor.id, actor.clinic_id, ticket_id)
    return StaffTicketDetail(**result)


@router.post("/tickets/{ticket_id}/resolve")
def resolve_ticket(ticket_id: str, body: TicketRevision, actor: QueueActor) -> StaffTicket:
    return _change(ticket_id, actor, body.revision, 'resolved')


@router.post('/tickets/{ticket_id}/acknowledge')
def acknowledge_ticket(ticket_id: str, body: TicketRevision, actor: QueueActor) -> StaffTicket:
    return _change(ticket_id, actor, body.revision, 'acknowledged')


@router.post('/tickets/{ticket_id}/handover')
def handover_ticket(ticket_id: str, body: TicketHandover, actor: QueueActor) -> StaffTicket:
    return _change(ticket_id, actor, body.revision, 'handed_over', assignee_id=body.assignee_id, reason=body.reason)


def _change(ticket_id: str, actor: Actor, revision: int, action: str, **kwargs) -> StaffTicket:
    try:
        return StaffTicket(**_found(human_queue.change(ticket_id, actor, revision, action, **kwargs)))
    except WorkflowError as error:
        raise HTTPException(error.status_code, str(error)) from None
