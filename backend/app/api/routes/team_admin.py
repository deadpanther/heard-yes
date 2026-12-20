"""Owner-managed local staff access; no provider writes or emailed invitations."""
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import ValidationError

from app.core.offload import run_sync
from app.db.backend import DB_ERRORS
from app.schemas.team_admin import ChangeMember, EnrollStaff, IssuedAccess, MemberChange, TeamView
from app.workflows.auth import staff_actor
from app.workflows.models import Actor, WorkflowError
from app.workflows.team_admin import TeamAdminService

router = APIRouter(prefix='/staff/team', tags=['team administration'])


def _actor(request: Request) -> Actor:
    try:
        return staff_actor(request)
    except DB_ERRORS:
        raise HTTPException(503, 'Team access is temporarily unavailable.') from None


TeamActor = Annotated[Actor, Depends(_actor)]


def _invoke(action, actor: Actor, **values):
    try:
        return getattr(TeamAdminService(), action)(actor, **values)
    except WorkflowError as error:
        raise HTTPException(error.status_code, str(error)) from None
    except (*DB_ERRORS, ValueError):
        raise HTTPException(503, 'The team result could not be confirmed. Reload before trying again.') from None


async def _body(request: Request, schema):
    try:
        return schema.model_validate(await request.json())
    except (ValueError, ValidationError):
        # Default request validation can include submitted secrets in its error body.
        raise HTTPException(422, 'Team fields are invalid. Review the staff identifier, role and revision.') from None


@router.get('')
def view(actor: TeamActor, response: Response) -> TeamView:
    response.headers['Cache-Control'] = 'no-store'
    return _invoke('view', actor)


@router.post('/members', status_code=201)
async def enroll(request: Request, actor: TeamActor, response: Response) -> IssuedAccess:
    body = await _body(request, EnrollStaff)
    response.headers['Cache-Control'] = 'no-store'
    return await run_sync(lambda: _invoke('enroll', actor, staff_id=body.staff_id, role=body.role))


@router.post('/revoke')
async def revoke(request: Request, actor: TeamActor, response: Response) -> MemberChange:
    body = await _body(request, ChangeMember)
    response.headers['Cache-Control'] = 'no-store'
    return await run_sync(lambda: _invoke('revoke', actor, staff_id=body.staff_id, revision=body.revision))


@router.post('/rotate-token')
async def rotate_token(request: Request, actor: TeamActor, response: Response) -> IssuedAccess:
    body = await _body(request, ChangeMember)
    response.headers['Cache-Control'] = 'no-store'
    return await run_sync(lambda: _invoke('rotate_token', actor, staff_id=body.staff_id, revision=body.revision))
