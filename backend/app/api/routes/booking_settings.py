"""Personal-admin access to authoritative local booking rules, independent of workflows."""
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import ValidationError

from app.booking_policy.models import SaveBookingPolicy
from app.booking_policy.service import BookingPolicyStore
from app.core.config import settings
from app.core.offload import run_sync
from app.db.backend import DB_ERRORS
from app.workflows.auth import StaffIdentityStore, staff_actor
from app.workflows.models import Actor, WorkflowError

router = APIRouter(prefix='/staff/booking-settings', tags=['booking settings'])


def _admin_actor(request: Request) -> Actor:
    try:
        if not settings.staff_api_token and not settings.staff_oidc_issuer and not StaffIdentityStore().members(settings.clinic_id):
            raise HTTPException(404, 'Not Found')
        actor = staff_actor(request)
    except DB_ERRORS:
        raise HTTPException(503, 'Booking settings access is temporarily unavailable.') from None
    if actor.clinic_id != settings.clinic_id:
        raise HTTPException(404, 'Not Found')
    if actor.role != 'admin':
        raise HTTPException(403, 'Booking settings require a personal admin identity.')
    return actor


AdminActor = Annotated[Actor, Depends(_admin_actor)]


def _read(actor: Actor, provider_id: str | None = None) -> dict:
    try:
        store = BookingPolicyStore()
        return store.catalog(actor) if provider_id is None else store.view(actor, provider_id)
    except WorkflowError as error:
        raise HTTPException(error.status_code, str(error)) from None
    except (*DB_ERRORS, ValueError):
        raise HTTPException(503, 'Booking settings are unavailable. Reload before trying again.') from None


@router.get('')
def catalog(actor: AdminActor) -> dict:
    return _read(actor)


@router.get('/{provider_id}')
def read_policy(provider_id: str, actor: AdminActor) -> dict:
    return _read(actor, provider_id)


@router.post('/{provider_id}')
async def save_policy(provider_id: str, request: Request, actor: AdminActor) -> dict:
    try:
        body = SaveBookingPolicy.model_validate(await request.json())
    except (ValueError, ValidationError):
        raise HTTPException(422, 'Review duration (1–480 minutes), buffers (0–240), dates and non-overlapping '
                            'minute-only windows. Each window must fit the service and both buffers; '
                            'use one hours/closed override per date.') from None
    try:
        return await run_sync(lambda: BookingPolicyStore().save(actor, provider_id, body))
    except WorkflowError as error:
        raise HTTPException(error.status_code, str(error)) from None
    except ValidationError:
        raise HTTPException(422, 'Booking policy fields are invalid.') from None
    except (*DB_ERRORS, ValueError):
        raise HTTPException(503, 'The save result could not be confirmed. Reload to verify the current revision '
                            'before trying again.') from None
