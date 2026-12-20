"""Personal-admin configuration. Credentials and business authority are never editable."""
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, Query
from pydantic import ValidationError

from app.agent.configuration import AgentConfigStore, RestoreConfiguration, SaveConfiguration
from app.core.config import settings
from app.core.offload import run_sync
from app.db.backend import DB_ERRORS
from app.workflows.auth import StaffIdentityStore, staff_actor
from app.workflows.models import Actor, WorkflowError
from app.agent.business_setup import connection_choices, deployment_bundle, setup_choices
from app.integrations.hub import ConnectorError, IntegrationHub
from app.schemas.config_preview import ConfigurationPreview
from app.services.config_preview import preview_configuration


def _admin_actor(request: Request) -> Actor:
    try:
        if not settings.staff_api_token and not settings.staff_oidc_issuer and not StaffIdentityStore().members(settings.clinic_id):
            raise HTTPException(404, 'Not Found')
        actor = staff_actor(request)
    except DB_ERRORS:
        raise HTTPException(503, 'Admin access is temporarily unavailable.') from None
    if actor.clinic_id != settings.clinic_id:
        raise HTTPException(404, 'Not Found')
    if actor.role != 'admin':
        raise HTTPException(403, 'Agent configuration requires a personal admin identity.')
    return actor


AdminActor = Annotated[Actor, Depends(_admin_actor)]
router = APIRouter(prefix='/staff/agent-config', tags=['agent configuration'])


def _setup_view(view: dict, request: Request) -> dict:
    hub = getattr(request.app.state, 'integrations', None)
    owned = hub is None
    if owned:
        hub = IntegrationHub()
    try:
        setup = setup_choices(settings.business_profile, settings.workflow_enabled)
        setup['connectors'] = connection_choices(hub.catalog(), tuple(view['configuration']['blocked_connectors']))
        setup['booking_source'] = 'Demo booking records' if settings.ehr_backend == 'sqlite' else 'FHIR record system'
        return {**view, 'setup': setup}
    finally:
        if owned:
            hub.close()


@router.get('')
def read_configuration(actor: AdminActor, request: Request) -> dict:
    try:
        return _setup_view(AgentConfigStore().view(actor), request)
    except WorkflowError as error:
        raise HTTPException(error.status_code, str(error)) from None
    except (*DB_ERRORS, ValueError, ConnectorError):
        raise HTTPException(503, 'Agent configuration is unavailable.') from None


@router.post('')
async def save_configuration(request: Request, actor: AdminActor) -> dict:
    try:
        body = SaveConfiguration.model_validate(await request.json())
    except (ValueError, ValidationError):
        raise HTTPException(422, 'Configuration fields are invalid.') from None
    try:
        def save():
            view = AgentConfigStore().save(actor, base_revision=body.base_revision, configuration=body.configuration)
            return _setup_view(view, request)
        return await run_sync(save)
    except WorkflowError as error:
        raise HTTPException(error.status_code, str(error)) from None
    except (*DB_ERRORS, ValueError, ConnectorError):
        raise HTTPException(503, 'The save result could not be confirmed. Reload to verify the current revision before trying again.') from None


@router.get('/deployment')
def plan_workspace(actor: AdminActor, industry: str, name: str = Query(min_length=1, max_length=120),
                   hostname: str = Query(max_length=253), timezone: str = Query('UTC', max_length=80)) -> Response:
    try:
        view = AgentConfigStore().view(actor)
        content = deployment_bundle(industry, name, hostname, timezone, view['configuration']['agent_model'])
    except WorkflowError as error:
        raise HTTPException(error.status_code, str(error)) from None
    except (ValueError, KeyError):
        raise HTTPException(422, 'Review the business type, public hostname, IANA timezone and model identifier.') from None
    except DB_ERRORS:
        raise HTTPException(503, 'Workspace planning is temporarily unavailable.') from None
    return Response(content, media_type='application/zip', headers={'Content-Disposition': 'attachment; filename="business-setup.zip"', 'Cache-Control': 'no-store'})


@router.post('/preview', response_model=ConfigurationPreview)
async def preview_candidate(request: Request, actor: AdminActor, response: Response) -> ConfigurationPreview:
    response.headers['Cache-Control'] = 'no-store'
    try:
        body = SaveConfiguration.model_validate(await request.json())
    except (ValueError, ValidationError):
        raise HTTPException(422, 'Review the guided setup fields before previewing.') from None
    try:
        return await run_sync(preview_configuration, actor, AgentConfigStore(),
                              base_revision=body.base_revision, configuration=body.configuration)
    except WorkflowError as error:
        raise HTTPException(error.status_code, str(error)) from None
    except Exception:
        # Synthetic execution failures must not expose paths, runtime data or provider text.
        raise HTTPException(503, 'Synthetic preview could not finish. Ask your operator to inspect the preview runtime, then try again. No settings were published.') from None


@router.get('/history')
def configuration_history(actor: AdminActor, response: Response,
                          before_revision: int | None = Query(None, ge=1), limit: int = Query(20, ge=1, le=50)) -> dict:
    response.headers['Cache-Control'] = 'no-store'
    try:
        return AgentConfigStore().history(actor, before_revision=before_revision, limit=limit)
    except WorkflowError as error:
        raise HTTPException(error.status_code, str(error)) from None
    except DB_ERRORS:
        raise HTTPException(503, 'Configuration history is temporarily unavailable.') from None


@router.get('/revisions/{revision}')
def configuration_snapshot(revision: int, actor: AdminActor, response: Response) -> dict:
    response.headers['Cache-Control'] = 'no-store'
    try:
        return AgentConfigStore().snapshot(actor, revision)
    except WorkflowError as error:
        raise HTTPException(error.status_code, str(error)) from None
    except (*DB_ERRORS, ValueError):
        raise HTTPException(503, 'That configuration snapshot is unavailable.') from None


@router.post('/restore')
async def restore_configuration(request: Request, actor: AdminActor, response: Response) -> dict:
    response.headers['Cache-Control'] = 'no-store'
    try:
        body = RestoreConfiguration.model_validate(await request.json())
    except (ValueError, ValidationError):
        raise HTTPException(422, 'Select a saved revision and reload the current revision before restoring.') from None
    try:
        def restore():
            view = AgentConfigStore().restore(actor, base_revision=body.base_revision, source_revision=body.source_revision)
            return _setup_view(view, request)
        return await run_sync(restore)
    except WorkflowError as error:
        raise HTTPException(error.status_code, str(error)) from None
    except (*DB_ERRORS, ValueError, ConnectorError):
        raise HTTPException(503, 'The restore result could not be confirmed. Reload to verify the current revision before trying again.') from None
