"""Outbound phone calls: a staff-approved `phone.call` communication dials the patient through the
LiveKit outbound trunk, and the same voice agent talks with them.

Every call is a communication task: recorded consent, staff approval and channel opt-outs apply
exactly as for a text. The person who answers hears only the business name and the patient's first
name; the agent learns why we called only after it verifies that person as that patient. An
unanswered call is hung up without a message. Calls share the inbound cap and time limit.
"""

import asyncio
import hashlib
import logging
from concurrent.futures import Future

from app.core.config import settings
from app.core.offload import run_sync
from app.profiles import active as business
from app.voice import phone, rooms
from app.voice import receiver as voice

logger = logging.getLogger(__name__)

ROOM_PREFIX = "outbound-"  # never the inbound prefix: our callee joining must not look like a new inbound call
CALLEE = "phone-callee"
_bound: dict = {}  # loop, sessions, ehr, workflows: set at startup
_dial_tasks: set[asyncio.Task] = set()


def bind(loop: asyncio.AbstractEventLoop, sessions, ehr, workflows) -> None:
    _bound.update(loop=loop, sessions=sessions, ehr=ehr, workflows=workflows, closing=False)


def ready() -> bool:
    return bool(_bound) and not _bound.get('closing') and settings.phone_calls_enabled and bool(settings.phone_outbound_trunk_id)


async def stop_pending() -> None:
    _bound['closing'] = True
    tasks = [task for task in _dial_tasks if not task.done() and task is not asyncio.current_task()]
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)


def place_call(recipient: str, purpose: str, patient_id: str, task_id: str, key: str) -> Future:
    """Start dialing on the app's event loop; returns at once (the caller is a worker thread)."""
    future = asyncio.run_coroutine_threadsafe(_dial(recipient, purpose, patient_id, task_id, key), _bound["loop"])
    future.add_done_callback(lambda f: f.cancelled() or f.exception() is None or logger.warning(
        "Outbound call task %s ended with %s", task_id, type(f.exception()).__name__))
    return future


def greeting(first_name: str | None, business_name: str | None = None) -> str:
    """All anyone who answers hears before verification."""
    who = f" calling for {first_name}. Is this {first_name}?" if first_name else ". Who am I speaking with?"
    return f"Hello, this is {business_name or business().name}{who}"


async def _dial(recipient: str, purpose: str, patient_id: str, task_id: str, key: str) -> None:
    if _bound.get('closing'):
        await _outcome(task_id, 'call_not_placed', 'Call setup refused during application shutdown.')
        return
    if task := asyncio.current_task():
        _dial_tasks.add(task)
        task.add_done_callback(_dial_tasks.discard)
    room = ROOM_PREFIX + hashlib.sha256(key.encode()).hexdigest()[:32]
    reservation = phone.reserve_call(room)
    if reservation is None:
        await _outcome(task_id, "call_not_placed", "The phone line is at capacity; try again later.")
        return
    session_id = None
    try:
        chat = await run_sync(_bound["sessions"].create)
        session_id = chat.session_id
        if not phone.attach_session(room, reservation, session_id):
            await _outcome(task_id, 'call_not_placed', 'The call ended during session setup.')
            return
        conversation = chat.session.conversation
        conversation.caller_id, conversation.outbound_purpose, conversation.outbound_patient_id = recipient, purpose, patient_id
        patient = await run_sync(_bound["ehr"].patient, patient_id)
        await rooms.ensure_room(room, idle_timeout=chat.profile.configuration.voice_idle_timeout_seconds)
        try:
            await rooms.dial(room, CALLEE, recipient, settings.phone_outbound_trunk_id,
                             settings.phone_outbound_ringing_seconds, settings.phone_max_call_seconds)
        except Exception as e:  # no answer, busy, rejected: hang up without a message
            logger.info("Outbound call for task %s not answered: %s", task_id, type(e).__name__)
            phone._calls.pop(room, None)
            await phone._hang_up(room)
            await _outcome(task_id, "call_unanswered", "Nobody answered; no message was left.")
            return
        workspace = chat.profile.configuration.workspace
        hello = await run_sync(chat.announce, greeting(patient.first_name if patient else None,
                                                       workspace.name if workspace else None))
        if phone._calls.get(room) != session_id:
            await _outcome(task_id, 'call_unanswered', 'The call ended before the greeting could begin.')
            return
        await voice.start(session_id, lambda: _bound["sessions"].get(session_id), room=room, caller=CALLEE,
                          greeting=hello, max_seconds=settings.phone_max_call_seconds,
                          transfer_to=settings.phone_transfer_to, configuration=chat.profile.configuration)
        await _outcome(task_id, "call_answered", "Answered. The assistant verifies the patient before saying why.")
    except asyncio.CancelledError:
        phone._calls.pop(room, None)
        if session_id:
            await voice.stop(session_id)
        await phone._hang_up(room)
        await _outcome(task_id, 'call_failed', 'Call setup was cancelled; hang-up requested.')
        raise
    except Exception as e:
        logger.warning("Outbound call for task %s failed: %s", task_id, type(e).__name__)
        phone._calls.pop(room, None)
        if session_id:
            await voice.stop(session_id)
        await phone._hang_up(room)
        await _outcome(task_id, "call_failed", "The call could not be connected.")
    finally:
        if phone._calls.get(room) == reservation:
            phone._calls.pop(room, None)
        phone._connecting.discard(reservation)
        if session_id:
            phone._connecting.discard(session_id)


async def _outcome(task_id: str, action: str, note: str) -> None:
    """What happened to the call, on the task's history for staff (the receipt only says it was placed)."""
    workflows = _bound["workflows"]

    def record():
        with workflows._write() as conn:
            row = conn.execute("SELECT * FROM workflow_tasks WHERE id=? AND clinic_id=?",
                               (task_id, workflows.clinic_id)).fetchone()
            if row:
                workflows._event(conn, workflows._decode(row), None, action, note)
    try:
        await run_sync(record)
    except Exception as e:
        logger.warning("Couldn't record the outcome of call task %s: %s", task_id, type(e).__name__)
