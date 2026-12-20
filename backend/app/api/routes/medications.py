"""Staff source capture for medication reconciliation; decision authority remains in workflows."""

from typing import Annotated
from fastapi import APIRouter, Depends, Query, Request

from app.api.routes.workflows import Revision, StaffActor, _enabled, invoke, service
from app.clinical.medications import MedicationWorkbench

router = APIRouter(prefix='/staff/workflows', tags=['medication reconciliation'], dependencies=[Depends(_enabled)])


@router.post('/{task_id}/medication-snapshot')
def capture(request: Request, actor: StaffActor, task_id: str, body: Revision):
    workflows = service(request)
    return invoke(MedicationWorkbench(workflows, workflows.chart_reader).capture, actor, task_id, body.revision)


@router.get('/{task_id}/medication-snapshot')
def saved(request: Request, actor: StaffActor, task_id: str, revision: Annotated[int, Query(ge=1)]):
    workflows = service(request)
    return invoke(MedicationWorkbench(workflows, workflows.chart_reader).saved, actor, task_id, revision)
