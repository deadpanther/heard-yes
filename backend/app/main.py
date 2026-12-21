import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.middleware import BodySizeLimit, RequestContext
from app.api.routes import agent_config, agent_drafts, automation, chat, health, medications, staff, team_admin, tts, webhooks, workflows
from app.api.routes import booking_settings
from app.api.routes import owner_overview
from app.api.routes import diagnostics
from app.agent.session_store import SessionStore
from app.core.checks import config_errors, demo_mode, missing_llm_keys, worker_count
from app.core.config import settings
from app.core.logging_config import configure_logging
from app.db.backend import DB_ERRORS
from app.db.database import bind_ehr_source, init_db, write_error, require_empty_sqlite_app_store
from app.db.backend import application_postgres
from app.ehr import ehr_from_settings
from app.voice import receiver as voice

logger = logging.getLogger("app.main")


def check_startup() -> None:
    """Fail fast, with every problem named, before serving a request."""
    if (workers := worker_count()) > 1:
        # Live receivers and agent histories still need exactly one owner per business.
        raise RuntimeError(f"This app must run as a single worker process (asked for {workers}). Unset "
                           "WEB_CONCURRENCY / drop --workers; scale across isolated businesses. "
                           "Same-business active-active routing is not supported.")
    if errors := config_errors(settings):
        raise RuntimeError("Invalid configuration:\n  " + "\n  ".join(errors))
    try:
        if settings.database_url:
            require_empty_sqlite_app_store(settings.database_path)
        init_db(seed_mock=False)  # schema and migrations; mock data only once the database is bound
    except (*DB_ERRORS, OSError) as e:
        if settings.database_url:
            raise RuntimeError('Postgres application database initialization failed (' + type(e).__name__ + ').') from None
        raise RuntimeError(f"DATABASE_PATH={settings.database_path} can't be opened: {e}") from e
    if error := write_error():
        if settings.database_url:
            raise RuntimeError('DATABASE_URL application storage is not writable: ' + error)
        raise RuntimeError(f"DATABASE_PATH={settings.database_path} is not writable: {error}")
    # The clinic keeps its original source names, so existing databases stay valid.
    business = "" if settings.business_profile == "clinic" else f"|{settings.business_profile}"
    source = (f"sqlite{business}" if settings.ehr_backend == "sqlite" else
              f"fhir|{settings.fhir_base_url.rstrip('/')}|{settings.fhir_appointment_id_system}|{settings.fhir_client_id or ''}")
    bind_ehr_source(source)
    if settings.ehr_backend == "sqlite":
        if application_postgres():
            from app.workflows.bootstrap import bind_clinic
            init_db(settings.database_path, seed_mock=False)
            bind_ehr_source(source, settings.database_path)
            bind_clinic(settings.clinic_id, settings.database_path)
            init_db(settings.database_path, seed_mock=True)
        else:
            init_db(seed_mock=True)
    if not settings.clinic_timezone:
        logger.warning("CLINIC_TIMEZONE is unset: scheduling uses this server's local time. Set it to the "
                       "clinic's zone (e.g. America/New_York) if they differ, as in a UTC container.")
    if missing := missing_llm_keys(settings):
        logger.warning("Missing %s: replies will fail and /ready reports 503 until it is set.", ", ".join(missing))
    if demo_mode(settings):
        logger.warning("Demo mode (AGENT_MODEL=demo): replies are scripted by rules, not an AI model. "
                       "Set a provider model and key for real conversations.")


@asynccontextmanager
async def lifespan(application: FastAPI):
    configure_logging(settings.log_level, exception_details=settings.deployment_mode != "production")
    check_startup()
    from app.workflows.bootstrap import bind_clinic
    bind_clinic(settings.clinic_id)
    from app.core.runtime_owner import RuntimeOwner
    owner = RuntimeOwner() if settings.deployment_mode == 'production' or settings.database_url else None
    if owner is not None:
        owner.acquire()
    ehr = None
    hub = None
    automation_task = None
    outbound_module = None
    automation_stop = asyncio.Event()
    try:
        ehr = ehr_from_settings()
        ehr.practitioners()  # authenticate and warm the directory before accepting sessions
        from app.workflows.service import WorkflowService
        from app.integrations.hub import IntegrationHub
        from app.agent.configuration import AgentConfigStore
        hub = IntegrationHub(connector_policy=AgentConfigStore().blocked_connectors)
        application.state.integrations = hub
        if settings.staff_alerts_enabled:
            problem = hub.staff_alert_problem(settings.staff_alert_connector, settings.staff_alert_recipient)
            if problem:
                raise RuntimeError(problem)
        application.state.ehr = ehr
        from app.clinical.chart import reader_from_ehr
        application.state.workflows = WorkflowService(clinic_id=settings.clinic_id, hub=hub,
                                                      chart_reader=reader_from_ehr(ehr))
        from app.workflows.automation import Automation
        application.state.automation = Automation(application.state.workflows, ehr)
        if settings.automation_enabled:
            automation_task = asyncio.create_task(application.state.automation.serve(automation_stop))
        chat._sessions = SessionStore(ehr=ehr)
        from app.voice import outbound
        outbound_module = outbound
        outbound.bind(asyncio.get_running_loop(), chat._sessions, ehr, application.state.workflows)
        from app.agent.provider_observations import provider_observations
        provider_observations.persist = True
        try:
            yield
        finally:
            provider_observations.persist = False
    finally:
        automation_stop.set()
        if automation_task is not None:
            await automation_task
        if outbound_module is not None:
            await outbound_module.stop_pending()
            from app.voice import phone
            await phone.stop_pending()
        await voice.stop_all()  # stop users of the shared EHR before closing its connections
        if ehr is not None:
            ehr.close()
        if hub is not None:
            hub.close()
        if owner is not None:
            owner.release()  # only after every receiver, job and integration has stopped


# Interactive docs only with DEBUG=true: in production they'd publish every route, staff ones included.
app = FastAPI(title=settings.app_name, lifespan=lifespan, redoc_url=None,
              docs_url="/docs" if settings.debug else None,
              openapi_url="/openapi.json" if settings.debug else None)
app.add_middleware(BodySizeLimit, max_bytes=settings.max_request_body_bytes)
app.add_middleware(RequestContext)  # outermost: 413s and errors get the request id and headers too
app.include_router(health.router)
app.include_router(chat.router)
app.include_router(tts.router)
app.include_router(staff.router)

app.include_router(workflows.router)

app.include_router(agent_drafts.router)
app.include_router(webhooks.router)
app.include_router(medications.router)
app.include_router(automation.router)
app.include_router(agent_config.router)
app.include_router(diagnostics.router)
app.include_router(team_admin.router)
app.include_router(booking_settings.router)
app.include_router(owner_overview.router)
