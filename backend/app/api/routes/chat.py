import logging

from fastapi import APIRouter, HTTPException, Response

from app.agent.runtime import ChatSession, TurnOutcomeUnknown
from app.api.rate_limit import rate_limit
from app.agent.session_store import SessionStore
from app.core.config import settings
from app.core.offload import run_sync
from app.db.backend import DB_ERRORS
from app.schemas.chat import (ChatMessageRequest, ChatMessageResponse, StartChatResponse, VoiceSessionResponse,
                              business_fields, message_response)
from app.voice import receiver as voice
from app.voice import rooms

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/chat", tags=["chat"])

# Dict-like registry: in-memory cache (LRU + idle TTL) backed by SQLite; sessions survive restarts.
# ponytail: single process; a multi-worker deploy needs sticky sessions or a shared lock per session.
_sessions = SessionStore()


def _session(session_id: str) -> ChatSession:
    session = _sessions.get(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found. Start a new one.")
    return session


@router.post("/sessions", dependencies=[rate_limit("sessions")])
def start_session() -> StartChatResponse:
    from app.workflows.models import WorkflowError
    try:
        session = _sessions.create()
    except WorkflowError as error:
        raise HTTPException(error.status_code, str(error)) from None
    except DB_ERRORS:
        raise HTTPException(503, 'Conversations are temporarily unavailable. Please try again later.') from None
    return StartChatResponse(session_id=session.session_id, reply=session.greet(), **business_fields(session))


@router.post("/sessions/{session_id}/messages", dependencies=[rate_limit("messages")])
def send_message(session_id: str, body: ChatMessageRequest) -> ChatMessageResponse:
    session = _session(session_id)
    voice.interrupt_agent(session_id)  # typing over the agent's voice is a barge-in too
    try:
        reply = session.send_once(body.message, str(body.turn_id)) if body.turn_id else session.send(body.message)
    except TurnOutcomeUnknown:
        raise HTTPException(409, "The outcome of this message could not be recovered.") from None
    except DB_ERRORS:
        raise HTTPException(503, "The message outcome could not be saved. Check again shortly.") from None
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from None
    return message_response(session, reply)


# Voice: async routes, so the receiver task runs on the app's event loop.
@router.post("/sessions/{session_id}/voice", dependencies=[rate_limit("voice")])
async def start_voice(session_id: str) -> VoiceSessionResponse:
    """Talk to the same session: a LiveKit room plus a caller token. Our receiver in that room
    transcribes the caller's mic and feeds final utterances to this session's ChatSession."""
    session = await run_sync(_session, session_id)
    if missing := settings.missing_voice_settings():
        raise HTTPException(status_code=503, detail=f"Voice input is not configured (set {', '.join(missing)}).")
    room = rooms.room_name(session_id)
    try:
        await rooms.ensure_room(room, idle_timeout=session.profile.configuration.voice_idle_timeout_seconds)
        await voice.start(session_id, lambda: _sessions.get(session_id), configuration=session.profile.configuration)
    except Exception as e:
        # Never the full session id (in the room name): it is a bearer token.
        logger.warning("Voice start failed: %s", type(e).__name__)
        await voice.stop(session_id)
        raise HTTPException(status_code=502, detail="Couldn't connect to the voice service. Please try again.") from None
    return VoiceSessionResponse(livekit_url=settings.livekit_public_url or settings.livekit_url or "",
                                token=rooms.caller_token(room), room=room)


@router.delete("/sessions/{session_id}/voice", status_code=204)
async def stop_voice(session_id: str) -> Response:
    await run_sync(_session, session_id)
    await voice.stop(session_id)
    return Response(status_code=204)


@router.get('/sessions/{session_id}/requests', dependencies=[rate_limit("messages")])
def own_requests(session_id: str) -> dict:
    from app.agent.tools.workflows import caller_actor
    from app.workflows.models import WorkflowError
    if not settings.workflow_enabled:
        raise HTTPException(404, 'Not Found')
    chat = _session(session_id)
    try:
        requests = chat.workflow_service.list(caller_actor(chat.session, settings.clinic_id))
    except WorkflowError as error:
        raise HTTPException(error.status_code, str(error)) from None
    return {'requests': [{'task_id': t.id, 'kind': t.kind, 'status': t.status,
                          'meaning': 'Request processing status, not prescription authorization or delivery confirmation.'}
                         for t in requests]}
