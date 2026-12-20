"""Speak the session's latest assistant reply.

Takes no text on purpose: an endpoint that voices arbitrary text would let anyone spend our
speech provider's credits. It only voices what the assistant just said in an existing session, read
from that session's transcript (no extra state).
"""

import logging

from fastapi import APIRouter, HTTPException, Response

from app.agent.state import Turn
from app.api.rate_limit import rate_limit
from app.api.routes.chat import _session
from app.services.tts import TTSError, TTSUnavailable
from app.voice import providers

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/chat", tags=["tts"])


def latest_reply(transcript: list[Turn]) -> str:
    """Everything said to the caller since their last message (agent replies + code-written text)."""
    last_caller = max((i for i, t in enumerate(transcript) if t.speaker == "caller"), default=-1)
    return " ".join(t.text for t in transcript[last_caller + 1:])


@router.post("/sessions/{session_id}/tts", dependencies=[rate_limit("tts")])
def speak_latest_reply(session_id: str) -> Response:
    session = _session(session_id)
    text = latest_reply(list(session.session.conversation.transcript))
    if not text:
        raise HTTPException(status_code=409, detail="Nothing to speak yet.")
    try:
        speech = providers.text_to_speech()
        audio, media_type = speech.synthesize(speech.prepare(text), configuration=session.profile.configuration)
    except (TTSUnavailable, providers.ProviderError) as e:
        raise HTTPException(status_code=503, detail=str(e)) from None
    except TTSError as e:
        # Not the message itself: it can carry the provider's response body, which may echo the reply.
        logger.warning("TTS failed: %s", type(e).__name__)
        raise HTTPException(status_code=502, detail="Speech synthesis failed.") from None
    return Response(content=audio, media_type=media_type, headers={"Cache-Control": "no-store"})
