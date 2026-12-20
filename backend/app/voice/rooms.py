"""LiveKit server API: room lifecycle and access tokens. LiveKit carries the WebRTC audio and our
data messages only; transcription and replies are ours."""

import hashlib
import math
from datetime import timedelta

from google.protobuf.duration_pb2 import Duration
from livekit import api

from app.core.config import settings

CALLER_IDENTITY = "caller"  # the browser; a second tab with the same identity replaces the first
AGENT_IDENTITY = "clinic-voice"  # our backend receiver; also publishes the agent's voice
TOKEN_TTL = timedelta(minutes=10)  # only has to outlive the join; LiveKit refreshes it afterwards


def room_name(session_id: str) -> str:
    """A digest, not the session id: room names reach LiveKit's logs, dashboard and webhooks, and the
    session id is the caller's bearer token."""
    return f"voice-{hashlib.sha256(session_id.encode()).hexdigest()[:32]}"


def _secret(value) -> str:
    assert value  # checked by the voice route (Settings.missing_voice_settings)
    return value.get_secret_value()


def _token(identity: str, grants: api.VideoGrants) -> str:
    return (api.AccessToken(_secret(settings.livekit_api_key), _secret(settings.livekit_api_secret))
            .with_identity(identity).with_ttl(TOKEN_TTL).with_grants(grants).to_jwt())


def caller_token(room: str) -> str:
    """Browser: this room only, may publish its microphone, receives our data messages."""
    return _token(CALLER_IDENTITY, api.VideoGrants(
        room_join=True, room=room, can_publish=True, can_publish_sources=["microphone"],
        can_publish_data=False, can_subscribe=True))


def agent_token(room: str) -> str:
    """Backend receiver: subscribes to the caller's mic, publishes transcripts, replies and the
    agent's voice track. Not hidden: a hidden participant's tracks can't be heard by the caller."""
    return _token(AGENT_IDENTITY, api.VideoGrants(
        room_join=True, room=room, hidden=False, can_publish=True, can_publish_sources=["microphone"],
        can_publish_data=True, can_subscribe=True))


def _server() -> api.LiveKitAPI:
    assert settings.livekit_url
    return api.LiveKitAPI(settings.livekit_url, _secret(settings.livekit_api_key),
                          _secret(settings.livekit_api_secret))


async def ensure_room(room: str, *, idle_timeout: float | None = None) -> None:
    """Idempotent: CreateRoom returns the existing room when the name is taken. empty_timeout is a
    server-side backstop; the receiver deletes the room itself when voice stops."""
    async with _server() as lk:
        await lk.room.create_room(api.CreateRoomRequest(
            name=room, empty_timeout=max(1, math.ceil(settings.voice_idle_timeout_seconds if idle_timeout is None else idle_timeout))))


async def transfer(room: str, participant: str, to: str, ringing_seconds: int) -> None:
    """Hand a phone caller to `to` (SIP REFER). Raises if the trunk refuses or nobody answers in time."""
    async with _server() as lk:
        await lk.sip.transfer_sip_participant(api.TransferSIPParticipantRequest(
            room_name=room, participant_identity=participant, transfer_to=to, play_dialtone=True,
            ringing_timeout=Duration(seconds=ringing_seconds)), timeout=ringing_seconds + 10)


async def dial(room: str, identity: str, number: str, trunk_id: str, ringing_seconds: int, max_seconds: float) -> None:
    """Call `number` into `room` through the outbound trunk. Returns once answered; raises otherwise."""
    async with _server() as lk:
        await lk.sip.create_sip_participant(api.CreateSIPParticipantRequest(
            sip_trunk_id=trunk_id, sip_call_to=number, room_name=room, participant_identity=identity,
            wait_until_answered=True, ringing_timeout=Duration(seconds=ringing_seconds),
            max_call_duration=Duration(seconds=int(max_seconds))), timeout=ringing_seconds + 15)


async def delete_room(room: str) -> None:
    async with _server() as lk:
        await lk.room.delete_room(api.DeleteRoomRequest(room=room))
