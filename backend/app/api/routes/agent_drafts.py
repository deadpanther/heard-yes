"""Authenticated, rate-limited staff AI review; never saves or approves model output."""
from fastapi import APIRouter, HTTPException, Request

from app.api.rate_limit import rate_limit
from app.api.routes.workflows import Revision, StaffActor, invoke, service
from app.core.config import settings
from app.workflows.drafts import StaffDraftService

router = APIRouter(prefix='/staff/workflows', tags=['staff-review'])


@router.post('/{task_id}/agent-draft', dependencies=[rate_limit('messages')])
def prepare_review_packet(request: Request, actor: StaffActor, task_id: str, body: Revision):
    if not settings.workflow_enabled:
        raise HTTPException(404, 'Not Found')
    configured = getattr(request.app.state, 'staff_drafts', None)
    drafts = configured or StaffDraftService(service(request), getattr(request.app.state, 'ehr', None))
    return invoke(drafts.prepare, actor, task_id, body.revision)
