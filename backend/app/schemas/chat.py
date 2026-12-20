from typing import Annotated
from uuid import UUID
from pydantic import AfterValidator, BaseModel, Field

from app.agent.normalize import cartesia_transcript
from app.agent.runtime import MAX_MESSAGE_CHARS, ChatSession
from app.core.text import conversation_text


class StartChatResponse(BaseModel):
    session_id: str
    reply: str
    business_name: str | None = Field(None, exclude_if=lambda value: value is None)
    business_description: str | None = Field(None, exclude_if=lambda value: value is None)


class ChatMessageRequest(BaseModel):
    turn_id: UUID | None = None
    message: Annotated[str, AfterValidator(conversation_text)] = Field(min_length=1, max_length=MAX_MESSAGE_CHARS)


class ChatMessageResponse(BaseModel):
    session_id: str
    reply: str  # normalized plain text for display; always present, even with TTS down
    business_name: str | None = Field(None, exclude_if=lambda value: value is None)
    business_description: str | None = Field(None, exclude_if=lambda value: value is None)
    speech: str  # Cartesia TTS transcript (reply + <spell> tags); send with normalization "auto"
    active_agent: str
    caller_details: dict[str, str]  # flat strings: claims, scheduling request, intents
    intents: list[str]
    urgency: str
    verified: bool
    pending_action: str | None  # read-back awaiting the caller's yes
    escalation_ticket: str | None


class VoiceSessionResponse(BaseModel):
    livekit_url: str
    token: str  # caller JWT: this room only, microphone publish only, short TTL
    room: str


def message_response(chat: ChatSession, reply: str) -> ChatMessageResponse:
    """One turn's result, as the text route returns it and the voice receiver publishes it."""
    state = chat.session
    pending = state.scheduling.pending or state.workflows.pending
    return ChatMessageResponse(
        session_id=chat.session_id,
        reply=reply,
        speech=cartesia_transcript(reply),
        active_agent=state.conversation.active_agent,
        caller_details=state.caller_details(),
        intents=state.conversation.intents,
        urgency=state.conversation.urgency,
        verified=state.identity.verified_patient_id is not None,
        pending_action=pending.read_back if pending else None,
        escalation_ticket=state.conversation.escalation_ticket,
        **business_fields(chat),
    )


def business_fields(chat: ChatSession) -> dict:
    profile = chat.session.agent_profile
    workspace = profile.configuration.workspace if profile else None
    return {'business_name': workspace.name, 'business_description': workspace.description} if workspace else {}
