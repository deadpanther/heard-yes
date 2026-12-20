from fastapi import APIRouter, HTTPException, Request, Response

from app.agent.configuration import AgentConfigStore
from app.api.routes.agent_config import AdminActor
from app.db.backend import DB_ERRORS
from app.integrations.hub import ConnectorError, IntegrationHub
from app.schemas.diagnostics import DiagnosticsView
from app.services.diagnostics import diagnostics
from app.workflows.models import WorkflowError

router = APIRouter(prefix='/staff/diagnostics', tags=['diagnostics'])


@router.get('', response_model=DiagnosticsView)
def read_diagnostics(actor: AdminActor, request: Request, response: Response) -> DiagnosticsView:
    response.headers['Cache-Control'] = 'no-store'
    hub = getattr(request.app.state, 'integrations', None)
    owned = hub is None
    try:
        # Authorize before constructing a hub, including for revoked/forged actors.
        store = AgentConfigStore()
        store.view(actor)
        if owned:
            hub = IntegrationHub()
        return diagnostics(actor, store, hub=hub)
    except WorkflowError as error:
        raise HTTPException(error.status_code, str(error)) from None
    except (*DB_ERRORS, ValueError, ConnectorError):
        raise HTTPException(503, 'Diagnostics are temporarily unavailable. Reload to try again.') from None
    finally:
        if owned and hub is not None:
            hub.close()
