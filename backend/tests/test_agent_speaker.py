"""AgentSpeaker: streams a reply into the room's audio source as it's generated; barge-in stops it
immediately (and closes the TTS stream)."""

import asyncio
import time

import pytest

from app.services.tts import TTSError, TTSUnavailable
from app.voice.speaker import FRAME_MS, AgentSpeaker, should_interrupt

RATE = 24000
FRAME_BYTES = RATE * FRAME_MS // 1000 * 2


class FakeSource:
    sample_rate = RATE

    def __init__(self, frame_delay: float = 0.0):
        self.frames, self.cleared, self.frame_delay = [], 0, frame_delay

    async def capture_frame(self, frame):
        self.frames.append(frame)
        await asyncio.sleep(self.frame_delay)

    def clear_queue(self):
        self.cleared += 1

    async def wait_for_playout(self):
        await asyncio.sleep(0)


def pcm(frames: float) -> bytes:
    return b"\x01\x00" * int(FRAME_BYTES / 2 * frames)


class FakeStream:
    """Yields `chunks`; then waits on `hold` (if set) before finishing; records closing."""

    def __init__(self, *chunks: bytes, hold: asyncio.Event | None = None, fail: Exception | None = None):
        self.chunks, self.hold, self.fail = chunks, hold, fail
        self.seen, self.finished, self.closed = [], False, False

    async def __call__(self, text, rate):
        self.seen.append((text, rate))
        try:
            for chunk in self.chunks:
                yield chunk
            if self.fail:
                raise self.fail
            if self.hold is not None:
                await self.hold.wait()
            self.finished = True
        finally:
            self.closed = True


@pytest.mark.parametrize("text,min_words,expected", [
    ("", 1, False), ("uh", 1, True), ("no wait", 2, True), ("hmm", 2, False), ("  ", 0, False),
])
def test_should_interrupt(text, min_words, expected):
    assert should_interrupt(text, min_words) is expected


def test_streams_reply_in_20ms_frames_with_markup():
    source = FakeSource()
    stream = FakeStream(pcm(0.5), pcm(1.25), pcm(0.75))  # chunk edges don't match frame edges
    marks = []
    result = asyncio.run(AgentSpeaker(source, stream).speak("Your ID is APT-00042.", marks.append))
    assert result == "done" and stream.seen == [("Your ID is <spell>APT 00042</spell>.", RATE)]
    assert len(source.frames) == 3 and all(len(bytes(f.data)) == FRAME_BYTES for f in source.frames)
    assert bytes(source.frames[-1].data).endswith(b"\0\0")  # last frame padded
    assert marks[0] == "tts_request" and marks.index("tts_first_byte") < marks.index("first_frame")


def test_first_frame_plays_and_speaking_fires_before_the_stream_ends():
    async def scenario():
        source, hold, events = FakeSource(), asyncio.Event(), []
        stream = FakeStream(pcm(2), hold=hold)

        async def on_audio():
            events.append(("speaking", len(source.frames), stream.finished))

        playing = asyncio.create_task(AgentSpeaker(source, stream).speak("Hi.", on_audio=on_audio))
        await asyncio.sleep(0.05)
        early = (len(source.frames), list(events), stream.finished)
        hold.set()
        return early, await playing

    (frames, events, finished), result = asyncio.run(scenario())
    assert frames == 2 and not finished  # audio is in the room while Cartesia is still generating
    assert events == [("speaking", 1, False)]  # exactly once, right after the first frame
    assert result == "done"


def test_barge_in_mid_stream_stops_playback_closes_stream_and_clears_queue():
    async def scenario():
        source, hold = FakeSource(frame_delay=0.01), asyncio.Event()
        stream = FakeStream(pcm(3), hold=hold)  # never finishes on its own
        speaker = AgentSpeaker(source, stream)
        playing = asyncio.create_task(speaker.speak("A long answer."))
        await asyncio.sleep(0.1)
        assert speaker.speaking and speaker.interrupt() is True
        started = time.monotonic()
        result = await playing
        return source, speaker, stream, result, time.monotonic() - started

    source, speaker, stream, result, took = asyncio.run(scenario())
    assert result == "interrupted" and took < 0.5
    assert source.cleared == 1 and stream.closed and not stream.finished
    assert not speaker.speaking and speaker.interrupt() is False  # nothing left to stop


@pytest.mark.parametrize("fail", [TTSUnavailable("not configured"), TTSError("Cartesia returned 500")])
def test_tts_down_reports_unavailable(fail):
    source, spoke = FakeSource(), []

    async def on_audio():
        spoke.append(True)

    stream = FakeStream(fail=fail)
    assert asyncio.run(AgentSpeaker(source, stream).speak("Hi.", on_audio=on_audio)) == "unavailable"
    assert source.frames == [] and spoke == []  # never claimed to be speaking


def test_stream_failing_mid_reply_reports_unavailable():
    stream = FakeStream(pcm(2), fail=TTSError("Cartesia stream ended before 'done'"))
    assert asyncio.run(AgentSpeaker(FakeSource(), stream).speak("Hi.")) == "unavailable"


def test_unexpected_playback_error_keeps_the_worker_alive():
    class BrokenSource(FakeSource):
        async def capture_frame(self, frame):
            raise RuntimeError("source closed")

    assert asyncio.run(AgentSpeaker(BrokenSource(), FakeStream(pcm(1))).speak("Hi.")) == "unavailable"


def test_new_reply_replaces_the_one_playing():
    async def scenario():
        source = FakeSource(frame_delay=0.01)
        speaker = AgentSpeaker(source, FakeStream(pcm(100)))
        first = asyncio.create_task(speaker.speak("first"))
        await asyncio.sleep(0.03)
        second = asyncio.create_task(speaker.speak("second"))
        result = await first
        second.cancel()
        return result

    assert asyncio.run(scenario()) == "interrupted"


def test_cancelling_speak_itself_stops_playback():
    async def scenario():
        source = FakeSource(frame_delay=0.01)
        speaker = AgentSpeaker(source, FakeStream(pcm(200)))
        task = asyncio.create_task(speaker.speak("bye"))
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await asyncio.sleep(0.03)
        return speaker, source

    speaker, source = asyncio.run(scenario())
    assert not speaker.speaking and source.cleared == 1


def test_interrupt_then_cancel_in_one_tick_still_cancels_the_caller():
    """The receiver's cleanup stops the voice, then cancels the worker in the same tick: the worker's
    own cancellation must propagate, not be mistaken for a barge-in and swallowed."""
    async def scenario():
        speaker = AgentSpeaker(FakeSource(), FakeStream(pcm(1), hold=asyncio.Event()))
        task = asyncio.create_task(speaker.speak("A long answer."))
        await asyncio.sleep(0.05)
        speaker.interrupt()
        task.cancel()
        await asyncio.wait({task}, timeout=1)
        return task.cancelled()

    assert asyncio.run(scenario())
