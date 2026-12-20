"""Operational staff controls for scheduled delivery and channel opt-outs."""
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import AwareDatetime, Field

from app.api.routes.workflows import Revision, StaffActor, _enabled, invoke, service
from app.ehr import EhrError
from app.workflows.automation import Automation
from app.workflows.models import StrictModel

router = APIRouter(prefix='/staff', tags=['automation'], dependencies=[Depends(_enabled)])


def automation(request):
    return getattr(request.app.state, 'automation', None) or Automation(service(request), getattr(request.app.state, 'ehr', None))


class Schedule(Revision):
    due_at: AwareDatetime


class Preference(StrictModel):
    connector_id: str = Field(min_length=1, max_length=100)
    opted_out: bool
    note: str = Field(min_length=1, max_length=1000)

class Close(StrictModel):
    note: str = Field(min_length=1, max_length=1000)

class SmsResume(Revision):
    stop_event_id: str = Field(pattern=r'^(SM|MM)[0-9a-f]{32}$')
    note: str = Field(min_length=1, max_length=1000)


@router.post('/workflows/{task_id}/schedule')
def schedule(request: Request, actor: StaffActor, task_id: str, body: Schedule):
    try:
        return invoke(automation(request).schedule, actor, task_id, body.revision, body.due_at)
    except EhrError:
        raise HTTPException(502, 'The appointment source is unavailable; delivery was not scheduled.') from None


@router.get('/automation/jobs')
def jobs(request: Request, actor: StaffActor, task_id: str | None = None):
    return {'jobs': invoke(automation(request).jobs, actor, task_id)}


@router.post('/automation/jobs/{job_id}/cancel')
def cancel(request: Request, actor: StaffActor, job_id: str):
    return invoke(automation(request).cancel, actor, job_id)


@router.get('/communication-preferences/{patient_id}')
def preference(request: Request, actor: StaffActor, patient_id: str, connector_id: str):
    return invoke(automation(request).preference, actor, patient_id, connector_id)


@router.get('/workflows/{task_id}/sms-preference')
def sms_preference(request: Request, actor: StaffActor, task_id: str, revision: int):
    from app.workflows.sms_consent import SmsConsent
    return invoke(SmsConsent(service(request)).for_task, actor, task_id, revision)


@router.post('/workflows/{task_id}/sms-resume')
def sms_resume(request: Request, actor: StaffActor, task_id: str, body: SmsResume):
    from app.workflows.sms_consent import SmsConsent
    return invoke(SmsConsent(service(request)).resume, actor, task_id, body.revision, body.stop_event_id, body.note)


@router.post('/automation/jobs/{job_id}/close')
def close(request: Request, actor: StaffActor, job_id: str, body: Close):
    return invoke(automation(request).close_uncertain, actor, job_id, body.note)


@router.post('/communication-preferences/{patient_id}')
def set_preference(request: Request, actor: StaffActor, patient_id: str, body: Preference):
    return invoke(automation(request).set_preference, actor, patient_id, body.connector_id, body.opted_out, body.note)
