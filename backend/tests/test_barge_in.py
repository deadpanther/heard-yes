"""Bridge + agent voice: replies are spoken, and caller speech interrupts the agent (barge-in)."""

import asyncio

from app.core.config import settings
from app.voice.bridge import TOPIC_REPLY, TOPIC_TTS, TOPIC_USER, VoiceBridge
from app.voice.turns import Partial, Utterance
from tests.helpers import make_session, response, text


class FakeSpeaker:
    """Talks until interrupted (or until `finish` is set)."""

    def __init__(self):
        self.spoken, self.finish, self._stop = [], asyncio.Event(), None

    @property
    def speaking(self):
        return self._stop is not None and not self._stop.is_set()

    async def speak(self, text_, mark=None, on_audio=None):
        self.spoken.append(text_)
        if on_audio is not None:
            await on_audio()  # audio starts at once
        self._stop = asyncio.Event()
        stop, finish = asyncio.create_task(self._stop.wait()), asyncio.create_task(self.finish.wait())
        done, pending = await asyncio.wait({stop, finish}, return_when=asyncio.FIRST_COMPLETED)
        for t in pending:
            t.cancel()
        interrupted = stop in done
        self._stop.set()
        return "interrupted" if interrupted else "done"

    def interrupt(self):
        if not self.speaking:
            return False
        self._stop.set()
        return True


async def wait_for(published, predicate, timeout=5):
    for _ in range(int(timeout / 0.01)):
        if predicate(published):
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"timed out; published={published}")


def tts_states(published):
    return [p["state"] for t, p in published if t == TOPIC_TTS]


def start(session, speaker):
    published = []

    async def publish(topic, payload):
        published.append((topic, payload))

    bridge = VoiceBridge(lambda: session, publish, speaker)
    return bridge, published


def test_reply_is_spoken_then_done(db):
    session, _, _ = make_session(db, [response(text("We have two dermatologists."))])

    async def main():
        speaker = FakeSpeaker()
        bridge, published = start(session, speaker)
        worker = asyncio.create_task(bridge.run())
        await bridge.on_event(Utterance("Which dermatologists do you have?"))
        await wait_for(published, lambda p: "speaking" in tts_states(p))
        speaker.finish.set()
        await wait_for(published, lambda p: tts_states(p)[-1] == "done")
        worker.cancel()
        return speaker, published

    speaker, published = asyncio.run(main())
    assert speaker.spoken == ["We have two dermatologists."]
    topics = [t for t, _ in published]
    assert topics.index(TOPIC_REPLY) < topics.index(TOPIC_TTS)  # text first, then voice


def test_caller_speech_interrupts_and_becomes_the_next_turn(db):
    session, llm, _ = make_session(db, [response(text("Doctor Novak works Monday, Wednesday and Friday.")),
                                        response(text("Doctor Mendez works Tuesday and Thursday."))])

    async def main():
        speaker = FakeSpeaker()
        bridge, published = start(session, speaker)
        worker = asyncio.create_task(bridge.run())
        await bridge.on_event(Utterance("When does Doctor Novak work?"))
        await wait_for(published, lambda p: "speaking" in tts_states(p))
        await bridge.on_event(Partial("actually what about"))  # caller cuts in mid-sentence
        await wait_for(published, lambda p: "interrupted" in tts_states(p))
        assert not speaker.speaking
        await bridge.on_event(Utterance("Actually, what about Doctor Mendez?"))
        await wait_for(published, lambda p: tts_states(p).count("speaking") == 2)
        speaker.finish.set()
        await wait_for(published, lambda p: tts_states(p)[-1] == "done")
        worker.cancel()
        return published

    published = asyncio.run(main())
    assert tts_states(published) == ["speaking", "interrupted", "speaking", "done"]
    assert [p["text"] for t, p in published if t == TOPIC_USER] == [
        "When does Doctor Novak work?", "Actually, what about Doctor Mendez?"]
    assert len(llm.calls) == 2  # the interrupting words were answered


def test_short_noise_below_threshold_does_not_interrupt(db, monkeypatch):
    monkeypatch.setattr(settings, "barge_in_min_words", 2)
    session, _, _ = make_session(db, [response(text("Here are your options."))])

    async def main():
        speaker = FakeSpeaker()
        bridge, published = start(session, speaker)
        worker = asyncio.create_task(bridge.run())
        await bridge.on_event(Utterance("What are my options?"))
        await wait_for(published, lambda p: "speaking" in tts_states(p))
        await bridge.on_event(Partial("uh"))  # one word: not enough
        await asyncio.sleep(0.05)
        still = speaker.speaking
        speaker.finish.set()
        await wait_for(published, lambda p: tts_states(p)[-1] == "done")
        worker.cancel()
        return still

    assert asyncio.run(main()) is True


def test_reply_skipped_when_caller_moved_on_while_agent_was_thinking(db):
    session, _, _ = make_session(db, [response(text("First answer.")), response(text("Second answer."))])

    async def main():
        speaker = FakeSpeaker()
        bridge, published = start(session, speaker)
        await bridge.on_event(Utterance("First question."))
        await bridge.on_event(Partial("and also"))  # caller keeps talking before the reply exists
        await bridge.on_event(Utterance("And also a second question."))
        worker = asyncio.create_task(bridge.run())
        await wait_for(published, lambda p: "speaking" in tts_states(p))
        speaker.finish.set()
        await wait_for(published, lambda p: tts_states(p)[-1] == "done")
        worker.cancel()
        return speaker, published

    speaker, published = asyncio.run(main())
    assert tts_states(published) == ["skipped", "speaking", "done"]
    assert speaker.spoken == ["Second answer."]  # the stale first reply is shown, not spoken
    assert [p["reply"] for t, p in published if t == TOPIC_REPLY] == ["First answer.", "Second answer."]


def test_no_agent_voice_asks_browser_to_speak(db):
    session, _, _ = make_session(db, [response(text("Hello there."))])

    async def main():
        bridge, published = start(session, None)
        worker = asyncio.create_task(bridge.run())
        await bridge.on_event(Utterance("Hi"))
        await wait_for(published, lambda p: "unavailable" in tts_states(p))
        worker.cancel()
        return published

    published = asyncio.run(main())
    assert [p for t, p in published if t == TOPIC_TTS] == [{"state": "unavailable", "text": "Hello there."}]


def test_typing_interrupts_the_agent_voice_from_another_thread(db):
    """The typed-message route runs in a worker thread; interrupt_agent hops onto the voice loop."""
    import threading
    from types import SimpleNamespace

    from app.voice import receiver as voice

    async def main():
        speaker = FakeSpeaker()
        bridge, published = start(None, speaker)
        speaking = asyncio.create_task(speaker.speak("A long answer."))
        await asyncio.sleep(0.01)
        done_task = asyncio.get_running_loop().create_future()  # stands in for receiver.task
        voice._receivers["s-typed"] = SimpleNamespace(loop=asyncio.get_running_loop(), bridge=bridge,
                                                       task=done_task)
        try:
            thread = threading.Thread(target=voice.interrupt_agent, args=("s-typed",))
            thread.start()
            thread.join()
            result = await asyncio.wait_for(speaking, 2)
        finally:
            voice._receivers.pop("s-typed", None)
        return result, bridge

    result, bridge = asyncio.run(main())
    assert result == "interrupted" and bridge._caller_spoke is True
    voice.interrupt_agent("no-such-session")  # no voice running: no-op
