"""Authenticated review of clinic-scoped requests; no prescribing endpoint."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import Field, JsonValue

from app.core.config import settings
from app.ehr import EhrError
from app.workflows.auth import staff_actor
from app.workflows.models import Actor, StrictModel, TaskKind, TaskStatus, WorkflowError
from app.workflows.service import WorkflowService

def _enabled() -> None:
    if not settings.workflow_enabled:
        raise HTTPException(404, 'Not Found')


router = APIRouter(prefix='/staff', tags=['workflows'], dependencies=[Depends(_enabled)])
StaffActor = Annotated[Actor, Depends(staff_actor)]


def service(request: Request) -> WorkflowService:
    return getattr(request.app.state, 'workflows', None) or WorkflowService(clinic_id=getattr(settings, 'clinic_id', 'default'))


def invoke(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except WorkflowError as error:
        raise HTTPException(error.status_code, str(error)) from None


class Submit(StrictModel):
    kind: TaskKind
    payload: dict[str, JsonValue]
    title: str | None = Field(None, min_length=1, max_length=200)
    patient_id: str | None = Field(None, min_length=1, max_length=200)


class Revision(StrictModel):
    revision: int = Field(ge=1)


class Revise(Revision):
    payload: dict[str, JsonValue]
    note: str = Field('', max_length=4000)


class Assign(Revision):
    assignee: str = Field(min_length=1, max_length=200)


class Decision(Revision):
    decision: Literal['approve', 'reject']
    note: str = Field('', max_length=4000)


class Reconcile(Revision):
    outcome: Literal['completed', 'failed']
    external_reference: str = Field(min_length=1, max_length=500)
    note: str = Field(min_length=1, max_length=4000)


class Cancel(Revision):
    note: str = Field('', max_length=4000)


@router.get('/platform')
def platform(request: Request, actor: StaffActor, response: Response):
    from app.agent.registry import agent_catalog
    from app.agent.configuration import AgentConfigStore
    from app.integrations.hub import ConnectorError, IntegrationHub

    response.headers['Cache-Control'] = 'no-store'
    configured = service(request)
    invoke(configured._scope, actor)
    owned = configured.hub is None
    policy_config = settings.model_copy(update={'clinic_id': configured.clinic_id})
    hub = configured.hub if configured.hub is not None else IntegrationHub(connector_policy=AgentConfigStore(configured.db_path, config=policy_config).blocked_connectors)
    try:
        connectors = hub.catalog()
    except ConnectorError:
        raise HTTPException(503, 'Connection policy is temporarily unavailable.') from None
    finally:
        if owned:
            hub.close()
    return {'actor': {'id': actor.id, 'role': actor.role, 'clinic_id': actor.clinic_id},
            'agents': agent_catalog(), 'connectors': connectors,
            'task_kinds': sorted(configured.allowed_kinds),
            'features': {'medication_workbench': settings.medication_workbench_enabled and 'medication_review' in configured.allowed_kinds, 'automation': settings.automation_enabled}}


@router.get('/workflows')
def list_workflows(request: Request, actor: StaffActor, status: TaskStatus | None = None, kind: TaskKind | None = None):
    return {'tasks': invoke(service(request).list, actor, status=status, kind=kind)}


@router.post('/workflows', status_code=201)
def submit(request: Request, actor: StaffActor, body: Submit):
    return invoke(service(request).submit, actor, body.kind, body.payload, title=body.title, patient_id=body.patient_id)


@router.get('/workflows/{task_id}')
def detail(request: Request, actor: StaffActor, task_id: str):
    return invoke(service(request).get, actor, task_id)


@router.post('/workflows/{task_id}/revise')
def revise(request: Request, actor: StaffActor, task_id: str, body: Revise):
    return invoke(service(request).revise, actor, task_id, body.revision, body.payload, note=body.note)


@router.post('/workflows/{task_id}/assign')
def assign(request: Request, actor: StaffActor, task_id: str, body: Assign):
    return invoke(service(request).assign, actor, task_id, body.revision, body.assignee)


@router.post('/workflows/{task_id}/decision')
def decide(request: Request, actor: StaffActor, task_id: str, body: Decision):
    return invoke(service(request).decide, actor, task_id, body.revision, decision=body.decision, note=body.note)


@router.post('/workflows/{task_id}/execute')
def execute(request: Request, actor: StaffActor, task_id: str, body: Revision):
    return invoke(service(request).execute, actor, task_id, body.revision)


@router.post('/workflows/{task_id}/cancel')
def cancel(request: Request, actor: StaffActor, task_id: str, body: Cancel):
    return invoke(service(request).cancel, actor, task_id, body.revision, note=body.note)


@router.post('/workflows/{task_id}/reconcile')
def reconcile(request: Request, actor: StaffActor, task_id: str, body: Reconcile):
    return invoke(service(request).reconcile, actor, task_id, body.revision, body.outcome,
                  body.external_reference, body.note)


@router.get('/clinical/{patient_id}')
def chart(request: Request, actor: StaffActor, patient_id: str):
    from app.clinical.chart import reader_from_ehr
    from app.profiles import active

    if not active().clinical:
        raise HTTPException(404, 'Not Found')

    configured = service(request)
    invoke(configured.record_chart_access, actor, patient_id)
    ehr = getattr(request.app.state, 'ehr', None)
    if ehr is None:
        raise HTTPException(503, 'Clinical records are not connected in this application instance.')
    try:
        return reader_from_ehr(ehr).read(patient_id)
    except EhrError:
        raise HTTPException(502, 'The clinical record system is unavailable.') from None
