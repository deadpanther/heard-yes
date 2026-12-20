"""The agent's voice in the LiveKit room, interruptible by the caller (barge-in).

Replies are streamed from Cartesia as raw PCM and published as an audio track from our receiver
participant; playback starts with the first chunk, while the rest is still being generated. Playing the agent through WebRTC (not an <audio> element or browser speech) lets the
browser's echo canceller remove it from the caller's mic, so the mic stays open while the agent
talks and the caller can cut in. Barge-in itself is detected from Deepgram's live transcript
(see should_interrupt) and handled by VoiceBridge.
"""

import asyncio
import logging
import re
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import aclosing

from livekit import rtc

from app.agent.normalize import cartesia_transcript
from app.core.config import settings
from app.services.tts import TTSError, TTSUnavailable, stream_pcm
from app.voice.timing import FIRST_FRAME, TTS_FIRST_BYTE, TTS_REQUEST

logger = logging.getLogger(__name__)

FRAME_MS = 20
TRACK_NAME = "agent-voice"
_WORD = re.compile(r"[A-Za-z0-9']+")

Stream = Callable[[str, int], AsyncIterator[bytes]]  # (transcript, sample rate) -> PCM chunks
Mark = Callable[[str], None]  # TurnTiming.mark
OnAudio = Callable[[], Awaitable[None]]


def _no_mark(_: str) -> None:
    pass


def should_interrupt(partial_transcript: str, min_words: int | None = None) -> bool:
    """Caller speech that should stop the agent: at least `min_words` words heard."""
    needed = settings.barge_in_min_words if min_words is None else min_words
    return len(_WORD.findall(partial_transcript)) >= max(1, needed)


class AgentSpeaker:
    """Plays one reply at a time into an rtc.AudioSource; interrupt() stops it immediately."""

    def __init__(self, source: rtc.AudioSource, stream: Stream = stream_pcm,
                 prepare: Callable[[str], str] = cartesia_transcript):
        self._source = source
        self._stream = stream
        self._prepare = prepare  # reply text -> the speech provider's own markup
        self._task: asyncio.Task | None = None

    @property
    def speaking(self) -> bool:
        return self._task is not None and not self._task.done()

    async def speak(self, text: str, mark: Mark = _no_mark, on_audio: OnAudio | None = None) -> str:
        """Say `text`. Returns "done", "interrupted" or "unavailable" (TTS down: caller reads it).
        `on_audio` is awaited once the first audio frame is captured (not before synthesis)."""
        self.interrupt()
        task = asyncio.ensure_future(self._play(text, mark, on_audio))
        self._task = task
        try:
            await asyncio.shield(task)  # our own cancellation doesn't kill playback bookkeeping
            return "done"
        except asyncio.CancelledError:
            # shield raises the same error for a barge-in (playback cancelled) and for our own cancellation;
            # both can land in one tick (shutdown stops the voice, then the worker), and ours must win.
            if task.cancelled() and not asyncio.current_task().cancelling():
                return "interrupted"
            self.interrupt()  # we were cancelled (e.g. shutdown): don't leave playback running
            raise
        except (TTSUnavailable, TTSError) as e:
            logger.warning("Agent voice unavailable: %s", type(e).__name__)
            return "unavailable"
        except Exception as e:  # e.g. capture_frame failed: keep the voice worker alive
            logger.warning("Agent voice failed: %s", type(e).__name__)
            return "unavailable"

    def interrupt(self) -> bool:
        """Stop talking now (drops audio already queued). True if something was playing."""
        task, self._task = self._task, None
        if task is None or task.done():
            return False
        task.cancel()
        self._source.clear_queue()
        return True

    async def _play(self, text: str, mark: Mark, on_audio: OnAudio | None) -> None:
        rate = self._source.sample_rate
        samples = rate * FRAME_MS // 1000
        frame_bytes = samples * 2  # 16-bit mono
        started = False

        async def capture(frame: bytes) -> None:
            nonlocal started
            # capture_frame waits while the source's queue is full, which paces us to real time.
            # ponytail: the stream is read at that pace too (TCP buffers the rest, ~6x real time);
            # drain it into a queue if Cartesia ever times out slow readers on long replies.
            await self._source.capture_frame(rtc.AudioFrame(frame, rate, 1, samples))
            if not started:
                started = True
                mark(FIRST_FRAME)
                if on_audio is not None:
                    await on_audio()

        pending = b""
        mark(TTS_REQUEST)
        async with aclosing(self._stream(self._prepare(text), rate)) as chunks:  # closed on interrupt
            async for chunk in chunks:
                mark(TTS_FIRST_BYTE)
                pending += chunk
                whole = len(pending) - len(pending) % frame_bytes
                for start in range(0, whole, frame_bytes):
                    await capture(pending[start:start + frame_bytes])
                pending = pending[whole:]
        if pending:
            await capture(pending.ljust(frame_bytes, b"\0"))
        await self._source.wait_for_playout()


def create_agent_track(sample_rate: int | None = None) -> tuple[rtc.AudioSource, rtc.LocalAudioTrack]:
    source = rtc.AudioSource(sample_rate or settings.tts_sample_rate, 1)
    return source, rtc.LocalAudioTrack.create_audio_track(TRACK_NAME, source)
