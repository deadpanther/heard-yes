"""Our backend audio receiver: a hidden LiveKit participant per chat session.

caller mic (WebRTC) -> rtc.AudioStream (16 kHz mono) -> Deepgram Flux -> VoiceBridge -> ChatSession.
Transcripts and replies go back to the browser as LiveKit data messages in the same room.

_receivers holds transport handles only (room, tasks). Conversation, identity and scheduling state
stay in the session's ChatSession from the chat routes' registry.
"""

import asyncio
import json
import logging
from functools import partial

from livekit import rtc

from app.core.config import settings
from app.agent.configuration import AgentTuning
from app.core.offload import finish_on_cancel, run_sync
from app.voice import providers, rooms
from app.voice.bridge import TOPIC_ERROR, GetSession, VoiceBridge
from app.voice.speaker import AgentSpeaker, create_agent_track

logger = logging.getLogger(__name__)

CONNECT_TIMEOUT_SECONDS = 15
CLEANUP_TIMEOUT_SECONDS = 5
STT_MAX_FAILURES = 3  # consecutive Deepgram failures before voice gives up
STT_STABLE_SECONDS = 30  # a Deepgram socket that lasted this long resets the failure count
STT_UNAVAILABLE = "Speech recognition is unavailable right now. You can keep typing."
HOLD_LINE = "Connecting you to our staff now. Please hold."
TRANSFER_FAILED = ("I couldn't connect you right now. Your reference is {ticket}, and our staff will call you back. "
                   "Is there anything else I can help with?")


class VoiceReceiver:
    def __init__(self, session_id: str, get_session: GetSession, *, room: str | None = None,
                 caller: str = rooms.CALLER_IDENTITY, greeting: str | None = None, max_seconds: float | None = None,
                 transfer_to: str | None = None, configuration: AgentTuning | None = None):
        """room/caller: a phone call's dispatch room and SIP participant (default: the browser's room).
        greeting: spoken once the caller's audio arrives. max_seconds: the call is ended after this long.
        transfer_to: hand the caller to staff here after a non-emergency escalation (live handoff)."""
        loop = asyncio.get_running_loop()
        self.loop = loop
        self.room_name = room or rooms.room_name(session_id)  # a phone room name can hold the caller's number: never log it
        self.caller, self.greeting, self.max_seconds = caller, greeting, max_seconds
        self._caller_audio = False
        self.transfer_to, self._transferred = transfer_to, False
        self._ends_at = loop.time() + max_seconds if max_seconds else None
        self.log_name = f"voice-{session_id[:8]}"  # for logs: the room name holds the session id
        self.room = rtc.Room()
        self.configuration = configuration
        self.bridge = VoiceBridge(get_session, self._publish, configuration=configuration)
        if transfer_to:
            self.bridge.after_turn = self._hand_off
        self.connected: asyncio.Future[None] = loop.create_future()
        self.connected.add_done_callback(lambda f: f.cancelled() or f.exception())  # mark retrieved
        self._closed = asyncio.Event()
        self._tasks: set[asyncio.Task] = set()
        self._last_activity = loop.time()
        self._agent_source: rtc.AudioSource | None = None
        self.task = asyncio.create_task(self._run(), name=f"voice:{self.log_name}")

    async def close(self) -> None:
        self._closed.set()
        if not self.connected.done():
            # Still joining: don't wait out LiveKit's retries, and never cancel room.connect(). livekit-rtc
            # can't abort a join; one that lands after Python stopped listening makes its FFI panic and
            # SIGTERM the whole backend. _run leaves and deletes the room as soon as the join resolves.
            # ponytail: that late join can briefly kick a newer receiver for the same session (same identity);
            # track closing receivers per session and have start() wait for them if this bites.
            return
        _, pending = await asyncio.wait([self.task], timeout=3 * CLEANUP_TIMEOUT_SECONDS)
        if pending:
            self.task.cancel()
            logger.warning("Voice receiver %s did not stop in time; cancelled", self.log_name)

    # ---- lifecycle ---------------------------------------------------------------

    async def _run(self) -> None:
        room = self.room
        room.on("track_published", self._on_track_published)
        room.on("track_subscribed", self._on_track_subscribed)
        room.on("track_subscription_failed", lambda participant, sid, error: logger.warning(
            "Voice %s: track subscription failed", self.log_name))
        room.on("participant_connected", lambda participant: self._touch())
        room.on("participant_disconnected", self._on_participant_disconnected)
        room.on("disconnected", self._on_disconnected)
        try:
            await room.connect(settings.livekit_url or "", rooms.agent_token(self.room_name),
                               rtc.RoomOptions(auto_subscribe=False))
            self.connected.set_result(None)
            logger.info("Voice receiver joined %s", self.log_name)
            if self._closed.is_set():  # stopped while joining: leave without opening Deepgram
                return
            self.bridge.speaker = await self._publish_agent_voice()
            if self.bridge.speaker is None and self.caller != rooms.CALLER_IDENTITY:
                logger.warning("Voice %s: no agent voice on a phone call; hanging up", self.log_name)
                return  # a phone has no browser to speak replies: end the call (cleanup deletes the room)
            self._maybe_greet()
            self._spawn(self.bridge.run())
            for participant in room.remote_participants.values():  # caller may have published first
                for publication in participant.track_publications.values():
                    self._on_track_published(publication, participant)
            await self._until_closed()
        except Exception as e:
            logger.warning("Voice receiver %s failed: %s", self.log_name, type(e).__name__)
        finally:
            if not self.connected.done():
                self.connected.set_exception(ConnectionError("Couldn't join the voice room."))
            # A stop timeout cancels this task while a synchronous tool may still be draining.
            # Finish the entire cleanup, including leaving/deleting the room, before re-raising.
            await finish_on_cancel(self._cleanup())

    async def _until_closed(self) -> None:
        """Return on close() / caller left / room disconnected, or after the idle timeout."""
        loop = asyncio.get_running_loop()
        while True:
            idle = (self.configuration or settings).voice_idle_timeout_seconds
            remaining = self._last_activity + idle - loop.time()
            if remaining <= 0:
                logger.info("Voice %s idle for %ss; closing", self.log_name, idle)
                return
            if self._ends_at is not None:
                if self._ends_at <= loop.time():
                    logger.info("Voice %s reached its %ss limit; closing", self.log_name, self.max_seconds)
                    return
                remaining = min(remaining, self._ends_at - loop.time())
            try:
                await asyncio.wait_for(self._closed.wait(), remaining)
                return
            except TimeoutError:
                pass

    async def _publish_agent_voice(self) -> AgentSpeaker | None:
        """The agent speaks over WebRTC so the browser's echo canceller removes it from the caller's
        mic (that's what makes barge-in work). None: the browser speaks replies itself."""
        try:
            source, track = create_agent_track()
            await self.room.local_participant.publish_track(
                track, rtc.TrackPublishOptions(source=rtc.TrackSource.SOURCE_MICROPHONE))
        except Exception as e:
            logger.warning("Voice %s: couldn't publish the agent voice: %s", self.log_name, type(e).__name__)
            return None
        self._agent_source = source
        speech = providers.text_to_speech()
        return AgentSpeaker(source, stream=partial(speech.stream_pcm, configuration=self.configuration),
                            prepare=speech.prepare)

    async def _cleanup(self) -> None:
        self.bridge.close()
        if self.bridge.speaker is not None:
            self.bridge.speaker.interrupt()
        if self._agent_source is not None:
            try:
                await self._agent_source.aclose()
            except Exception as e:
                logger.warning("Voice %s: closing agent voice failed: %s", self.log_name, type(e).__name__)
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        for step, action in (("leave", self.room.disconnect), ("delete room", self._delete_room)):
            try:
                await asyncio.wait_for(action(), CLEANUP_TIMEOUT_SECONDS)
            except Exception as e:
                logger.warning("Voice %s: %s failed: %s", self.log_name, step, type(e).__name__)
        logger.info("Voice receiver closed %s", self.log_name)

    async def _delete_room(self) -> None:
        await rooms.delete_room(self.room_name)

    # ---- room events (sync callbacks from the LiveKit SDK) ------------------------------

    def _on_track_published(self, publication: rtc.RemoteTrackPublication,
                            participant: rtc.RemoteParticipant) -> None:
        if participant.identity == self.caller and publication.source == rtc.TrackSource.SOURCE_MICROPHONE:
            publication.set_subscribed(True)

    def _on_track_subscribed(self, track: rtc.Track, publication: rtc.RemoteTrackPublication,
                             participant: rtc.RemoteParticipant) -> None:
        if participant.identity == self.caller and track.kind == rtc.TrackKind.KIND_AUDIO:
            self._touch()
            self._caller_audio = True
            self._spawn(self._transcribe(track))
            self._maybe_greet()

    async def _hand_off(self, chat) -> None:
        """Live handoff, at most once per call: after a fully heard reply on a call with an open
        non-emergency ticket, say a hold line and transfer the caller to staff. Emergencies keep the
        911/988 advice and are never transferred. A failed transfer keeps the call with a callback."""
        conversation = chat.session.conversation
        ticket = conversation.escalation_ticket
        if self._transferred or not ticket or conversation.escalation_urgency == "emergency":
            return
        self._transferred = True
        await self.bridge.greet(await run_sync(chat.announce, HOLD_LINE))
        try:
            await rooms.transfer(self.room_name, self.caller, self.transfer_to, settings.phone_transfer_ringing_seconds)
        except Exception as e:  # trunk refused REFER, nobody answered, or LiveKit unreachable
            logger.warning("Voice %s: transfer to staff failed: %s", self.log_name, type(e).__name__)
            await run_sync(chat.escalation_queue.note, ticket, "phone_transfer_failed", settings.clinic_id)
            await self.bridge.greet(await run_sync(chat.announce, TRANSFER_FAILED.format(ticket=ticket)))
            return
        logger.info("Voice %s: transferred to staff", self.log_name)
        await run_sync(chat.escalation_queue.note, ticket, "phone_transferred", settings.clinic_id)

    def _maybe_greet(self) -> None:
        """A phone call's greeting, spoken once both the caller's audio and the agent voice exist
        (they can arrive in either order)."""
        if self.greeting and self._caller_audio and self.bridge.speaker is not None:
            greeting, self.greeting = self.greeting, None
            self._spawn(self.bridge.greet(greeting))

    def _on_participant_disconnected(self, participant: rtc.RemoteParticipant) -> None:
        if participant.identity == self.caller:
            logger.info("Voice %s: caller left", self.log_name)
            self._closed.set()

    def _on_disconnected(self, reason) -> None:
        logger.info("Voice %s: disconnected from LiveKit (reason %s)", self.log_name, reason)
        self._closed.set()

    # ---- audio -> speech-to-text (app.voice.providers; Deepgram Flux by default) -------

    async def _transcribe(self, track: rtc.Track) -> None:
        """Pump the caller's mic into speech-to-text until the track ends, reconnecting dropped sockets."""
        loop = asyncio.get_running_loop()
        speech = providers.speech_to_text()
        stream = rtc.AudioStream.from_track(track=track, sample_rate=speech.sample_rate, num_channels=1,
                                            frame_size_ms=speech.frame_ms)
        audio = (event.frame.data.tobytes() async for event in stream)
        failures = 0
        try:
            while failures < STT_MAX_FAILURES:
                started = loop.time()
                try:
                    if await speech.transcribe(audio, self.bridge.on_event, configuration=self.configuration):
                        return  # track ended
                    logger.info("Voice %s: %s closed the stream; reconnecting", self.log_name, speech.name)
                except Exception as e:  # type name only: a provider error can carry its auth header
                    logger.warning("Voice %s: %s stream failed: %s", self.log_name, speech.name, type(e).__name__)
                failures = 0 if loop.time() - started > STT_STABLE_SECONDS else failures + 1
                await asyncio.sleep(failures)
            await self._publish(TOPIC_ERROR, {"message": STT_UNAVAILABLE})
            self._closed.set()
        finally:
            await stream.aclose()

    # ---- helpers -----------------------------------------------------------------

    async def _publish(self, topic: str, payload: dict) -> None:
        self._touch()
        try:
            await self.room.local_participant.publish_data(json.dumps(payload), reliable=True, topic=topic)
        except Exception as e:
            logger.warning("Voice %s: publish %s failed: %s", self.log_name, topic, type(e).__name__)

    def _touch(self) -> None:
        self._last_activity = asyncio.get_running_loop().time()

    def _spawn(self, coro) -> None:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)


# ponytail: in-process like the chat _sessions registry; move both together for multi-worker.
_receivers: dict[str, VoiceReceiver] = {}
_receiver_tasks: set[asyncio.Task] = set()  # includes receivers removed while still joining or closing


async def start(session_id: str, get_session: GetSession, **call) -> None:
    """Idempotent: reuses a running receiver. Returns once it has joined the room; raises if it can't.
    call: VoiceReceiver's phone-call options (room, caller, greeting, max_seconds)."""
    receiver = _receivers.get(session_id)
    if receiver is None or receiver.task.done():
        receiver = _receivers[session_id] = VoiceReceiver(session_id, get_session, **call)  # registered before any await
        _receiver_tasks.add(receiver.task)
        receiver.task.add_done_callback(_receiver_tasks.discard)
        receiver.task.add_done_callback(
            lambda _: _receivers.pop(session_id) if _receivers.get(session_id) is receiver else None)
    try:
        await asyncio.wait_for(asyncio.shield(receiver.connected), CONNECT_TIMEOUT_SECONDS)
    except TimeoutError:
        raise TimeoutError(f"receiver didn't join {receiver.log_name} within {CONNECT_TIMEOUT_SECONDS}s "
                           "(LiveKit signalling or WebRTC/ICE never connected)") from None


def running(session_id: str) -> bool:
    receiver = _receivers.get(session_id)
    return receiver is not None and not receiver.task.done()


def interrupt_agent(session_id: str) -> None:
    """Stop the agent's voice for this session (e.g. the caller typed). Safe from any thread."""
    receiver = _receivers.get(session_id)
    if receiver is not None and not receiver.task.done():
        receiver.loop.call_soon_threadsafe(receiver.bridge.caller_interjected)


async def stop(session_id: str) -> None:
    """Leave and delete the session's voice room. No-op when voice isn't running."""
    receiver = _receivers.pop(session_id, None)
    if receiver is not None:
        await receiver.close()


async def stop_all() -> None:
    await asyncio.gather(*(stop(session_id) for session_id in list(_receivers)))
    # close() may return before a LiveKit join or synchronous tool finishes. Retain ownership
    # and shared clients until even those no-longer-addressable receivers have actually stopped.
    await asyncio.gather(*list(_receiver_tasks), return_exceptions=True)
