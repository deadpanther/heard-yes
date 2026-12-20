"""Voice -> the session's existing ChatSession. Partials and final utterances are published as they
arrive; utterances are answered one at a time, in order, by the same ChatSession.send typed chat
uses, and the reply is published as the text route's ChatMessageResponse, then spoken into the room.

Barge-in: while the agent is talking, caller speech (enough words in the live transcript, or a
finished utterance) stops it at once, and the caller's words become the next turn. A reply whose
turn the caller has already moved past is shown but not spoken.

End-of-turn grace: Deepgram's end of turn can come at a mid-thought pause ("Which doctors do you
have? ... and when do they work?"). A finished utterance waits a short grace period before it goes
to the agent; if the caller keeps talking, their next words join the same turn. Longer grace when
the utterance ends on a connector ("and", "so", "um").

Words that never become a turn (filler Deepgram doesn't finalize, a mid-turn STT reconnect) are
given up on after partial_timeout_seconds: held speech is still sent and the reply still spoken.

Progress acknowledgement (VOICE_FILLER): when an agent model call asks for tools, so the reply needs
at least one more call, a short neutral phrase from FILLERS is spoken meanwhile, at most once per
turn. It is not a reply (no voice.reply, not in the transcript). The reply waits for it to finish
(at most FILLER_MAX_SECONDS, in case its stream stalls); barge-in stops it like any agent speech,
and the reply is then skipped as usual. Until the reply starts, a caller utterance that is only a
backchannel ("Okay.", "Mm-hmm.") is not a turn: the reply still plays. Over the reply itself it
barges in as usual (a cut-off read-back stays unheard)."""

import asyncio
import itertools
import logging
import math
import re
import time
from functools import partial
from collections.abc import Awaitable, Callable

from fastapi import HTTPException

from app.agent.runtime import ChatSession
from app.core.config import settings
from app.agent.configuration import AgentTuning
from app.core.offload import run_sync
from app.api.rate_limit import buckets
from app.schemas.chat import message_response
from app.voice import timing as t
from app.voice.speaker import AgentSpeaker, should_interrupt
from app.voice.turns import Partial, Utterance

logger = logging.getLogger(__name__)

# LiveKit data topics the browser listens on.
TOPIC_PARTIAL = "voice.partial"  # {"text"}: live transcript of the current caller turn
TOPIC_USER = "voice.user"  # {"text"}: the caller's final utterance, as sent to ChatSession
TOPIC_REPLY = "voice.reply"  # ChatMessageResponse
TOPIC_ERROR = "voice.error"  # {"message"}: shown to the caller
# {"state": "speaking" | "done" | "interrupted" | "skipped" | "unavailable", "text"?}. "speaking" is
# sent once the first audio frame is in the room. On "unavailable" (no agent voice, e.g. TTS down)
# the browser speaks "text" itself.
TOPIC_TTS = "voice.tts"

TOO_LONG = "That was a lot to take in at once. Could you say it again in shorter parts?"
TURN_FAILED = "Sorry, something went wrong on our side. Could you say that again?"
SESSION_GONE = "This conversation has ended. Start a new one to keep talking."
# Neutral on purpose: no yes/no, no claim, no outcome. Cycled, so consecutive ones in a call differ.
FILLERS = ("One moment.", "Let me check.", "Just a moment.", "Let me look that up.")
FILLER_MAX_SECONDS = 3.0  # a ready reply waits at most this long for a playing acknowledgement (<2 s of audio)

# A turn ending on one of these is probably unfinished: wait longer for the rest.
_TRAILING_CONNECTOR = re.compile(
    r"\b(and|but|or|so|because|then|also|plus|um+|uh+|er|like|which|that|with|for|to|the|a)[\s.,!?]*$",
    re.IGNORECASE)
# Nothing but acknowledgement ("Okay.", "Mm-hmm.", "Thanks!"): not a turn while FILLERS play.
# Only the trailing [\s.,!]* eats separators (transcripts are whitespace-collapsed): a second way to
# split each gap would make a failed match backtrack exponentially on the shared event loop.
_BACKCHANNEL = re.compile(
    r"(?:(?:ok(?:ay)?|sure|alright|all right|m+[- ]?h+m+|h+m+|uh[- ]?huh|yeah|yep|yes|got it|thanks"
    r"|thank you|cool|great|perfect|no problem)\b[\s.,!]*)+",
    re.IGNORECASE)

Publish = Callable[[str, dict], Awaitable[None]]


def partial_timeout_seconds(configuration: AgentTuning | None = None) -> float:
    """How long caller words may wait for their turn: Flux ends a turn after DEEPGRAM_EOT_TIMEOUT_MS
    of silence (default 5 s); a little more and no EndOfTurn is coming."""
    return ((configuration or settings).deepgram_eot_timeout_ms or 5000) / 1000 + 1


def grace_seconds(text: str, configuration: AgentTuning | None = None) -> float:
    """How long to wait for more speech after Deepgram ends the caller's turn."""
    tuning = configuration or settings
    ms = tuning.turn_end_grace_connector_ms if _TRAILING_CONNECTOR.search(text) else tuning.turn_end_grace_ms
    return max(0, ms) / 1000
# Resolved per utterance through the chat routes' registry, so voice always uses the same
# ChatSession typed chat would get for this session_id.
GetSession = Callable[[], ChatSession | None]


class VoiceBridge:
    def __init__(self, get_session: GetSession, publish: Publish, speaker: AgentSpeaker | None = None,
                 *, configuration: AgentTuning | None = None):
        self.get_session = get_session
        self.publish = publish
        self.speaker = speaker  # set by the receiver once the agent's voice track is published
        self.configuration = configuration
        # (text, EndOfTurn time, flush time) per caller turn, for the agent worker
        self._utterances: asyncio.Queue[tuple[str, float, float]] = asyncio.Queue()
        self._caller_spoke = False  # caller started a new turn since the current one was taken
        self._hearing = False  # caller words heard whose turn hasn't arrived yet
        self._held = ""  # finished speech waiting out the end-of-turn grace period
        self._held_eot = 0.0  # when Deepgram ended the caller's latest held utterance
        self._flush: asyncio.TimerHandle | None = None
        self._turns = 0
        self._fillers = itertools.cycle(FILLERS)
        self._filler: asyncio.Task | None = None  # the progress acknowledgement, until the reply starts
        self._current: t.TurnTiming | None = None  # the turn the worker is answering
        # Phone calls: called after each turn whose reply was spoken in full (live transfer to staff).
        self.after_turn: Callable[[ChatSession], Awaitable[None]] | None = None

    async def on_event(self, event: Partial | Utterance) -> None:
        if isinstance(event, Partial):
            if should_interrupt(event.text):
                self._hearing = True
                self._barge_in()
                self._cancel_flush()  # caller kept talking: the held words wait for the rest, not forever
                loop = asyncio.get_running_loop()
                self._flush = loop.call_later(partial_timeout_seconds(self.configuration), lambda: loop.create_task(self._partial_lost()))
            await self.publish(TOPIC_PARTIAL, {"text": self._joined(event.text)})
        else:
            # "Okay." to "One moment.". Not with words held: they already moved the caller on, so the
            # final joins their turn ("No" + "problem") rather than dropping it unanswered.
            if self._filler is not None and not self._held and _BACKCHANNEL.fullmatch(event.text):
                logger.debug("Backchannel during the progress acknowledgement: not a turn")
                self._discard_held()  # nothing to send, nothing to wait for
                await self.publish(TOPIC_PARTIAL, {"text": ""})
                return
            self._caller_spoke, self._hearing = True, False
            self._barge_in()
            self._held = self._joined(event.text)
            self._held_eot = time.monotonic()
            self._cancel_flush()
            delay = grace_seconds(self._held, self.configuration)
            if delay <= 0:
                await self._send_held()
                return
            await self.publish(TOPIC_PARTIAL, {"text": self._held})  # still shown live while held
            loop = asyncio.get_running_loop()
            self._flush = loop.call_later(delay, lambda: loop.create_task(self._send_held()))

    def _joined(self, text: str) -> str:
        return f"{self._held} {text}".strip() if self._held else text

    def _cancel_flush(self) -> None:
        if self._flush is not None:
            self._flush.cancel()
            self._flush = None

    async def _partial_lost(self) -> None:
        """The caller's words never became a turn: stop waiting for it."""
        self._hearing = False
        await self._send_held()

    async def _send_held(self) -> None:
        text, self._held, self._flush = self._held, "", None
        if not text:
            return
        flushed = time.monotonic()
        await self.publish(TOPIC_USER, {"text": text})
        self._utterances.put_nowait((text, self._held_eot or flushed, flushed))

    def close(self) -> None:
        """Stop progress callbacks immediately, even while a cancelled tool is still draining."""
        self._current = None
        self._discard_held()

    def _discard_held(self) -> None:
        self._cancel_flush()
        self._held, self._hearing = "", False

    def caller_interjected(self) -> None:
        """The caller typed while voice is on: same as speaking over the agent."""
        self._caller_spoke = True
        self._barge_in()

    def _barge_in(self) -> None:
        """Caller is talking: stop the agent now. The worker reports "interrupted"."""
        if self.speaker is not None and self.speaker.interrupt():
            logger.info("Barge-in: caller interrupted the agent")

    def _start_filler(self, timing: t.TurnTiming) -> None:
        """The reply needs another model call: acknowledge the caller meanwhile. Not without an agent
        voice, nor while the caller is talking or has moved on (that reply will be skipped), nor for a
        turn no longer being answered (voice stopped while send's thread kept going)."""
        if (timing is not self._current or not (self.configuration or settings).voice_filler or self.speaker is None
                or self._hearing or self._caller_spoke
                or not self._utterances.empty()):
            return
        self._filler = asyncio.create_task(self._say_filler(timing))

    async def _say_filler(self, timing: t.TurnTiming) -> None:
        async def speaking() -> None:
            timing.mark(t.FILLER)
            await self.publish(TOPIC_TTS, {"state": "speaking"})

        state = await self.speaker.speak(next(self._fillers), on_audio=speaking)
        if t.FILLER in timing.marks:  # never "unavailable": the browser would speak it, and the reply follows
            await self.publish(TOPIC_TTS, {"state": "interrupted" if state == "interrupted" else "done"})

    async def greet(self, text: str) -> None:
        """Speak the greeting that opens a phone call. The caller can talk over it (barge-in)."""
        if self.speaker is not None:
            await self.speaker.speak(text)

    async def _say(self, reply: str, timing: t.TurnTiming) -> str:
        """Speak the reply; returns the final voice.tts state (or "silent" for an empty reply)."""
        filler = self._filler  # kept until the reply starts: a backchannel meanwhile is not a turn
        if filler is not None:
            # Never cut off or talk over an acknowledgement that is playing, but don't hold a ready reply
            # for one not heard yet (TTS slow or down) or stalled mid-stream.
            if t.FILLER in timing.marks:
                await asyncio.wait({filler}, timeout=FILLER_MAX_SECONDS)
            self.speaker.interrupt()  # no-op once it has finished
            await asyncio.wait({filler})
        if not reply:
            return "silent"
        while self._hearing:  # caller is mid-turn: skip this reply only if that turn arrives
            await asyncio.sleep(0.05)
        self._filler = None  # from here, caller speech is over the reply and barges in as usual
        if self._caller_spoke or not self._utterances.empty():
            await self.publish(TOPIC_TTS, {"state": "skipped"})  # caller already moved on
            return "skipped"
        if self.speaker is None:
            await self.publish(TOPIC_TTS, {"state": "unavailable", "text": reply})
            return "unavailable"
        speaking = partial(self.publish, TOPIC_TTS, {"state": "speaking"})
        state = await self.speaker.speak(reply, timing.mark, speaking)
        timing.mark(t.END)
        await self.publish(TOPIC_TTS, {"state": state, **({"text": reply} if state == "unavailable" else {})})
        return state

    async def run(self) -> None:
        """Single worker: one ChatSession.send per utterance, in arrival order, off the event loop
        (send is synchronous and holds the session lock, so typed messages interleave safely)."""
        while True:
            text, eot, flushed = await self._utterances.get()
            self._caller_spoke = False
            self._turns += 1
            timing = t.TurnTiming(self._turns, {t.EOT: eot, t.FLUSH: flushed})
            outcome = "cancelled"
            self._current = timing
            try:
                outcome = await self._turn(text, timing)
            finally:
                self._current = self._filler = None
                timing.log(outcome)

    async def _turn(self, text: str, timing: t.TurnTiming) -> str:
        """Answer one caller turn. Returns its outcome for the timing log."""
        timing.mark(t.AGENT_START)
        chat = await run_sync(self.get_session)
        if chat is None:
            await self.publish(TOPIC_ERROR, {"message": SESSION_GONE})
            return "no_session"
        limit = settings.rate_limit_messages_per_minute
        try:
            wait = await run_sync(buckets.take, [f"messages:session:{chat.session_id}"], limit) if limit > 0 else 0
        except HTTPException:
            await self.publish(TOPIC_ERROR, {"message": TURN_FAILED})
            return "budget_unavailable"
        if wait:
            await self.publish(TOPIC_ERROR, {"message": f"Too many messages. Please wait {max(1, math.ceil(wait))} "
                                           "seconds before trying again."})
            return "rate_limited"
        timing.session = chat.session_id[:8]
        loop = asyncio.get_running_loop()
        on_progress = lambda: loop.call_soon_threadsafe(self._start_filler, timing)  # from send's thread
        try:
            reply = await run_sync(chat.send, text, on_progress=on_progress)
        except ValueError:  # over MAX_MESSAGE_CHARS
            await self.publish(TOPIC_ERROR, {"message": TOO_LONG})
            return "too_long"
        except Exception:
            logger.exception("Voice turn failed for session %s", chat.session_id[:8])
            await self.publish(TOPIC_ERROR, {"message": TURN_FAILED})
            return "error"
        finally:
            timing.agent_stages = chat.last_turn_timing
        timing.mark(t.AGENT_END)
        await self.publish(TOPIC_REPLY, message_response(chat, reply).model_dump(mode="json"))
        state = await self._say(reply, timing)
        if state in ("skipped", "interrupted"):  # a read-back in it must be heard before a yes counts
            await run_sync(chat.read_back_unheard)  # takes the session lock
        elif state == "done" and self.after_turn is not None:
            await self.after_turn(chat)
        return state
