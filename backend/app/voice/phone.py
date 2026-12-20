"""Phone calls through LiveKit telephony.

A LiveKit SIP trunk and dispatch rule put each inbound call in its own room (PHONE_ROOM_PREFIX...).
LiveKit's signed webhook tells us the SIP participant joined; we start a chat session and a voice
receiver for that room, and the caller hears the greeting once their audio arrives. Hanging up, or
the room closing, stops the receiver; so do the idle timeout and PHONE_MAX_CALL_SECONDS.

Caller ID is spoofable: it is kept only as the callback number on staff tickets, never as an
identity claim, and never logged (dispatch room names can contain it too).
"""

import asyncio
import logging
from collections import OrderedDict
from uuid import uuid4

from livekit import api

from app.core.config import settings
from app.core.offload import run_sync
from app.voice import receiver as voice
from app.voice import rooms

logger = logging.getLogger(__name__)

SEEN_EVENTS = 1000  # replayed webhook ids remembered
_calls: dict[str, str] = {}  # room -> chat session id
_connecting: set[str] = set()  # session ids still joining their room (counted against the cap)
_seen: OrderedDict[str, None] = OrderedDict()
_tasks: set[asyncio.Task] = set()


def verify(body: bytes, authorization: str) -> api.WebhookEvent:
    """The event, if LiveKit signed this exact body with our API secret. Raises otherwise."""
    verifier = api.TokenVerifier(settings.livekit_api_key.get_secret_value(),
                                 settings.livekit_api_secret.get_secret_value())
    token = authorization.removeprefix("Bearer ").strip()
    return api.WebhookReceiver(verifier).receive(body.decode(), token)


def active_calls() -> int:
    for room in [r for r, sid in _calls.items() if sid not in _connecting and not voice.running(sid)]:
        _calls.pop(room, None)  # ended on its own (caller left, idle, time limit)
    return len(_calls)


def reserve_call(room: str) -> str | None:
    """Reserve on the event loop before offloading session storage; a DB wait must not race the cap."""
    if room in _calls or active_calls() >= settings.phone_max_concurrent_calls:
        return None
    reservation = 'connecting-' + uuid4().hex
    _calls[room] = reservation
    _connecting.add(reservation)
    return reservation


def attach_session(room: str, reservation: str, session_id: str) -> bool:
    if _calls.get(room) != reservation:
        return False  # caller left while session storage was busy
    _calls[room] = session_id
    _connecting.add(session_id)
    return True


async def stop_pending() -> None:
    tasks = [task for task in _tasks if not task.done()]
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)


async def handle(event: api.WebhookEvent, sessions) -> None:
    """Act on one verified webhook. Unrelated and repeated events are ignored."""
    if event.id in _seen:
        return
    _seen[event.id] = None
    while len(_seen) > SEEN_EVENTS:
        _seen.popitem(last=False)
    room, participant = event.room.name, event.participant
    sip = participant.kind == api.ParticipantInfo.Kind.SIP
    if event.event == "participant_joined" and sip and room.startswith(settings.phone_room_prefix):
        await _answer(room, participant, sessions)
    elif (event.event == "participant_left" and sip) or event.event == "room_finished":
        if (session_id := _calls.pop(room, None)) is not None:
            await voice.stop(session_id)


async def _answer(room: str, participant, sessions) -> None:
    if room in _calls:
        return
    reservation = reserve_call(room)
    if reservation is None:
        logger.warning("Phone call refused: %d calls already active", len(_calls))
        await _hang_up(room)
        return
    try:
        chat = await run_sync(sessions.create)
        if not attach_session(room, reservation, chat.session_id):
            return
    except asyncio.CancelledError:
        if _calls.get(room) == reservation:
            _calls.pop(room, None)
            await _hang_up(room)
        raise
    except Exception:
        if _calls.get(room) == reservation:
            _calls.pop(room, None)
            await _hang_up(room)
        raise
    finally:
        _connecting.discard(reservation)
    chat.session.conversation.caller_id = participant.attributes.get("sip.phoneNumber") or None
    task = asyncio.create_task(_connect(room, participant.identity, chat, sessions))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


async def _connect(room: str, identity: str, chat, sessions) -> None:
    session_id = chat.session_id
    try:
        hello = await run_sync(chat.greet)
        if _calls.get(room) != session_id:
            return
        await voice.start(session_id, lambda: sessions.get(session_id), room=room, caller=identity,
                          greeting=hello, max_seconds=settings.phone_max_call_seconds,
                          transfer_to=settings.phone_transfer_to, configuration=chat.profile.configuration)
        logger.info("Phone call answered: session %s", session_id[:8])
    except asyncio.CancelledError:
        if _calls.get(room) == session_id:
            _calls.pop(room, None)
        await voice.stop(session_id)
        await _hang_up(room)
        raise
    except Exception as e:  # the receiver deletes the room itself when its join fails
        logger.warning("Phone call for session %s couldn't be answered: %s", session_id[:8], type(e).__name__)
        if _calls.get(room) == session_id:
            _calls.pop(room, None)
        await voice.stop(session_id)
    finally:
        _connecting.discard(session_id)


async def _hang_up(room: str) -> None:
    try:
        await rooms.delete_room(room)
    except Exception as e:
        logger.warning("Couldn't hang up a refused phone call: %s", type(e).__name__)
