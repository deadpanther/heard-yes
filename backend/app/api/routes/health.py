import logging

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from app.core.checks import demo_mode, missing_llm_keys
from app.core.config import settings
from app.db.database import write_error
from app.agent.configuration import AgentConfigStore
from app.db.backend import DB_ERRORS
from app.workflows.models import WorkflowError

logger = logging.getLogger(__name__)
router = APIRouter(tags=["health"])


@router.get("/health")
async def health() -> dict[str, str]:
    """Liveness: the process is up. Checks nothing else. Async, so it answers on the event loop even
    when every worker thread is busy with long chat turns."""
    return {"status": "ok"}


@router.get("/ready")
def ready() -> JSONResponse:
    """Readiness: the DB takes writes and an LLM key exists for every configured model provider.
    Voice and TTS are optional (text chat works without them) and reported only. Names, never values."""
    if db_error := write_error():
        logger.warning("Not ready: database not writable: %s", db_error)
    database_name = 'DATABASE_URL' if settings.database_url else 'DATABASE_PATH'
    missing = ([database_name + " (not writable)"] if db_error else []) + missing_llm_keys(settings)
    if not db_error:
        try:
            AgentConfigStore().capture()
        except (*DB_ERRORS, WorkflowError, ValueError):
            missing.append('AGENT_CONFIGURATION (unavailable)')
    body = {
        "status": "unavailable" if missing else "ok",
        "missing": missing,
        "demo_mode": demo_mode(settings),  # scripted replies, no AI model
        "optional_missing": {
            "voice": settings.missing_voice_settings(),
            "tts": settings.missing_tts_settings(),
        },
    }
    return JSONResponse(body, status_code=503 if missing else 200)
