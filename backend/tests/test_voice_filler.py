"""Progress acknowledgement ("One moment.") on voice turns whose reply needs a tool round: fired at
most once per turn by ChatSession.send, spoken by the bridge before the reply, never over it."""

import asyncio
import logging
import time

import pytest

from app.core.config import settings
from app.services.tts import TTSError
from app.voice import bridge as bridge_module
from app.voice import timing as t
from app.voice.bridge import FILLERS, TOPIC_REPLY
from app.voice.speaker import AgentSpeaker
from app.voice.turns import Partial, Utterance
from tests.helpers import first_free_slot, make_session, response, text, tool_use, triaged
from tests.test_agent_speaker import FakeSource, FakeStream, pcm
from tests.test_barge_in import start, tts_states, wait_for
from tests.test_runtime import assert_valid_history, to_scheduling

REPLY = "Our clinics are open on weekdays."
LOOKUP = response(tool_use("c", "get_clinic_info"))


def counter():
    calls = []
    return calls, lambda: calls.append(1)


# ---- ChatSession.send(on_progress=...) ---------------------------------------------

def test_progress_fires_once_for_a_tool_using_turn(db):
    session, _, _ = make_session(db, [LOOKUP, response(tool_use("d", "get_clinic_info")), response(text(REPLY))])
    calls, on_progress = counter()
    assert session.send("When are you open?", on_progress=on_progress) == REPLY
    assert calls == [1]  # two tool rounds, one acknowledgement


def test_progress_never_fires_for_a_one_call_reply(db):
    session, _, _ = make_session(db, [response(text("How can I help?"))])
    calls, on_progress = counter()
    session.send("Hi", on_progress=on_progress)
    assert calls == []


def test_progress_never_fires_for_rule_or_triage_escalations(db):
    session, client, _ = make_session(db, [], [triaged(intents=["other"], needs_human=True)])
    calls, on_progress = counter()
    assert "within 1 business day" in session.send("I need a refill", on_progress=on_progress)
    assert "911" in session.send("I'm having chest pain and my left arm is numb", on_progress=on_progress)
    assert calls == [] and client.calls == []


def test_discarded_speculative_tool_call_never_fires(db):
    session, _, _ = to_scheduling(
        db, [LOOKUP, response(text("Parking is free in the main lot."))],  # speculative call, then supervisor
        [triaged(intents=["other"], topic_change=True, summary="Asks about parking.")])
    calls, on_progress = counter()
    assert session.send("Where do I park?", on_progress=on_progress) == "Parking is free in the main lot."
    assert calls == []


def test_progress_fires_once_across_a_verifier_correction(db):
    session, _, _ = to_scheduling(
        db, [LOOKUP, response(text("You're all set for Monday at 9 AM!")),  # false claim: correction round
             response(tool_use("d", "get_clinic_info")),
             response(text("Sorry, I haven't booked anything yet. Which time would you like?"))],
        [triaged(intents=["book_appointment"])])
    calls, on_progress = counter()
    assert session.send("Monday at 9 works", on_progress=on_progress).startswith("Sorry, I haven't booked")
    assert calls == [1]


def test_failing_progress_callback_never_breaks_the_turn(db):
    session, _, _ = make_session(db, [LOOKUP, response(text(REPLY))])

    def closed_loop():
        raise RuntimeError("Event loop is closed")

    assert session.send("When are you open?", on_progress=closed_loop) == REPLY
    assert_valid_history(session.agents["supervisor"])


def test_text_chat_send_is_unchanged(db):
    session, _, _ = make_session(db, [LOOKUP, response(text(REPLY))])
    assert session.send("When are you open?") == REPLY  # typed chat: no callback, no acknowledgement


# ---- bridge playback ---------------------------------------------------------------

class HeldFillerStream:
    """Cartesia stand-in: an acknowledgement plays until `release` is set (or for `hold` seconds, or
    fails with `fail_filler`, or sends no audio until `release` with `stall_filler`); replies play at
    once. Records every transcript requested."""

    def __init__(self, fail_filler=False, hold=None, stall_filler=False):
        self.release, self.fail_filler, self.hold, self.seen = asyncio.Event(), fail_filler, hold, []
        self.stall_filler = stall_filler

    async def __call__(self, transcript, rate):
        self.seen.append(transcript)
        if transcript in FILLERS and self.fail_filler:
            raise TTSError("Cartesia returned 500")
        if transcript in FILLERS and self.stall_filler:
            await self.release.wait()
        yield pcm(1)
        if transcript in FILLERS:
            await (asyncio.sleep(self.hold) if self.hold else self.release.wait())


def slow_model(client, seconds=0.1):
    """Each agent model call takes a while, as a real one does, so the acknowledgement is heard
    before the reply is ready (a reply ready sooner never waits for a silent acknowledgement)."""
    create = client.beta.messages.create

    def slowed(**kwargs):
        time.sleep(seconds)
        return create(**kwargs)

    client.beta.messages.create = slowed


def voice(session, stream):
    return start(session, AgentSpeaker(FakeSource(), stream))


def replies(published):
    return [p["reply"] for topic, p in published if topic == TOPIC_REPLY]


def test_filler_plays_then_the_waiting_reply_without_cutting_it_off(db):
    session, client, _ = make_session(db, [LOOKUP, response(text(REPLY))])
    slow_model(client)

    async def main():
        stream = HeldFillerStream()
        bridge, published = voice(session, stream)
        worker = asyncio.create_task(bridge.run())
        await bridge.on_event(Utterance("When are you open?"))
        await wait_for(published, lambda p: replies(p) and "speaking" in tts_states(p))
        await asyncio.sleep(0.05)  # the reply is ready while the acknowledgement is still playing
        held = (list(stream.seen), tts_states(published))
        stream.release.set()
        await wait_for(published, lambda p: tts_states(p).count("done") == 2)
        worker.cancel()
        return held, stream, published

    (seen, states), stream, published = asyncio.run(main())
    assert seen == [FILLERS[0]] and states == ["speaking"]  # the reply waited, it didn't start
    assert stream.seen == [FILLERS[0], REPLY]
    assert tts_states(published) == ["speaking", "done", "speaking", "done"]  # filler finished, not interrupted
    assert replies(published) == [REPLY]  # the acknowledgement is not a reply...
    assert all(turn.text not in FILLERS for turn in session.session.conversation.transcript)  # ...nor in context


def test_shutdown_while_the_reply_waits_on_the_filler_stops_the_worker(db):
    session, client, _ = make_session(db, [LOOKUP, response(text(REPLY))])
    slow_model(client)

    async def main():
        bridge, published = voice(session, HeldFillerStream())
        worker = asyncio.create_task(bridge.run())
        await bridge.on_event(Utterance("When are you open?"))
        await wait_for(published, replies)  # the reply is waiting on the playing acknowledgement
        bridge.speaker.interrupt()  # as the receiver's cleanup does: stop the voice, then the worker
        worker.cancel()
        done, _ = await asyncio.wait({worker}, timeout=1)
        return worker in done and worker.cancelled()

    assert asyncio.run(main())


def test_shutdown_while_the_reply_is_speaking_stops_the_worker(db):
    session, _, _ = make_session(db, [response(text(REPLY))])

    async def main():
        bridge, published = voice(session, FakeStream(pcm(1), hold=asyncio.Event()))  # talks until stopped
        worker = asyncio.create_task(bridge.run())
        await bridge.on_event(Utterance("When are you open?"))
        await wait_for(published, lambda p: "speaking" in tts_states(p))
        bridge.close()  # the receiver's cleanup order: stop the voice, then cancel the worker
        bridge.speaker.interrupt()
        worker.cancel()
        done, _ = await asyncio.wait({worker}, timeout=1)
        return worker in done and worker.cancelled()

    assert asyncio.run(main())


def test_barge_in_during_filler_skips_the_reply_and_its_read_back_stays_unconfirmable(db):
    slot = first_free_slot(db)
    session, client, _ = make_session(db, [
        response(tool_use("a", "verify_patient", first_name="Maria", last_name="Gonzalez", dob="1978-03-14"),
                 tool_use("b", "prepare_booking", doc_id="DOC-002", start_time=slot, reason="checkup")),
        response(text("Shall I book it?")),  # code adds the read-back
        response(tool_use("c", "confirm_pending_action")),  # the caller's yes came over the acknowledgement
        response(text("Sorry, shall I book it?")),
    ], [triaged(first_name="Maria", last_name="Gonzalez", summary="Book Okafor."), triaged(confirms_pending="yes")])
    slow_model(client)

    async def main():
        stream = HeldFillerStream()
        bridge, published = voice(session, stream)
        worker = asyncio.create_task(bridge.run())
        await bridge.on_event(Utterance("Book Doctor Okafor's first opening. Maria Gonzalez, 3/14/1978."))
        await wait_for(published, lambda p: "speaking" in tts_states(p))
        await bridge.on_event(Partial("yes book"))
        await wait_for(published, lambda p: "interrupted" in tts_states(p))
        stream.release.set()
        await bridge.on_event(Utterance("Yes, book it."))
        # Both the second filler and the second reply must finish: the reply is published (and the
        # filler reports "done") a moment before the reply itself starts speaking.
        await wait_for(published, lambda p: len(replies(p)) == 2 and tts_states(p).count("done") == 2)
        worker.cancel()
        return stream, published

    stream, published = asyncio.run(main())
    assert tts_states(published) == ["speaking", "interrupted", "skipped", "speaking", "done", "speaking", "done"]
    assert "To confirm, that's Doctor James Okafor" in replies(published)[0]  # shown, never heard
    assert [s for s in stream.seen if s in FILLERS] == list(FILLERS[:2])  # consecutive fillers differ
    assert session.session.scheduling.ledger == []
    result = session.agents["scheduling"].history[-2].results[0]
    assert result.is_error and "hasn't heard the read-back" in result.content


def test_no_filler_while_the_caller_is_still_talking(db):
    session, client, _ = make_session(db, [LOOKUP, response(text("First answer.")), response(text("Second answer."))])
    slow_model(client)

    async def main():
        stream = HeldFillerStream()
        bridge, published = voice(session, stream)
        await bridge.on_event(Utterance("When are you open?"))
        await bridge.on_event(Partial("and where"))  # the caller keeps talking while the agent works
        worker = asyncio.create_task(bridge.run())
        await wait_for(published, lambda p: len(replies(p)) == 1)
        await asyncio.sleep(0.05)
        await bridge.on_event(Utterance("And where do I park?"))
        await wait_for(published, lambda p: tts_states(p)[-1:] == ["done"])
        worker.cancel()
        return stream, published

    stream, published = asyncio.run(main())
    assert stream.seen == ["Second answer."] and tts_states(published) == ["skipped", "speaking", "done"]


def run_tool_turn(db, speaker_stream):
    """One tool-using voice turn; returns what was published. speaker_stream None: no agent voice."""
    session, client, _ = make_session(db, [LOOKUP, response(text(REPLY))])
    slow_model(client)

    async def main():
        bridge, published = (voice(session, speaker_stream) if speaker_stream is not None
                             else start(session, None))
        worker = asyncio.create_task(bridge.run())
        await bridge.on_event(Utterance("When are you open?"))
        await wait_for(published, lambda p: tts_states(p) and tts_states(p)[-1] in ("done", "unavailable"))
        worker.cancel()
        return published

    return asyncio.run(main())


def test_no_agent_voice_means_no_filler(db):
    published = run_tool_turn(db, None)
    assert [p for topic, p in published if topic == "voice.tts"] == [{"state": "unavailable", "text": REPLY}]


def test_setting_off_means_no_filler(db, monkeypatch):
    monkeypatch.setattr(settings, "voice_filler", False)
    stream = HeldFillerStream()
    published = run_tool_turn(db, stream)
    assert stream.seen == [REPLY] and tts_states(published) == ["speaking", "done"]


def test_filler_tts_failure_still_plays_the_reply(db):
    stream = HeldFillerStream(fail_filler=True)
    published = run_tool_turn(db, stream)
    assert stream.seen == [FILLERS[0], REPLY] and tts_states(published) == ["speaking", "done"]


def test_silent_filler_never_holds_up_a_ready_reply(db):
    stream = HeldFillerStream(stall_filler=True)  # Cartesia hasn't sent the acknowledgement's audio yet
    published = run_tool_turn(db, stream)
    assert stream.seen == [FILLERS[0], REPLY] and tts_states(published) == ["speaking", "done"]


def test_stalled_filler_never_holds_the_ready_reply_past_the_cap(db, monkeypatch):
    monkeypatch.setattr(bridge_module, "FILLER_MAX_SECONDS", 0.2)
    stream = HeldFillerStream()  # first audio, then the stream stalls (production: 15 s httpx read timeout)
    published = run_tool_turn(db, stream)
    assert stream.seen == [FILLERS[0], REPLY]
    assert tts_states(published) == ["speaking", "interrupted", "speaking", "done"]


def test_late_progress_after_voice_stopped_starts_no_filler(db):
    session, client, _ = make_session(db, [LOOKUP, response(text(REPLY))])
    slow_model(client, 0.3)

    async def main():
        stream = HeldFillerStream()
        bridge, published = voice(session, stream)
        worker = asyncio.create_task(bridge.run())
        await bridge.on_event(Utterance("When are you open?"))
        await asyncio.sleep(0.1)  # send is inside its first model call
        bridge.close()  # the receiver's cleanup order; send's thread keeps running after the cancel
        bridge.speaker.interrupt()
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)
        stopped = len(published)
        await asyncio.sleep(0.5)  # the first model call asks for tools after voice stopped
        return stream.seen, published[stopped:]

    assert asyncio.run(main()) == ([], [])


# ---- timing ------------------------------------------------------------------------

def test_timing_record_has_filler_and_reply_first_audio(db, caplog):
    with caplog.at_level(logging.INFO, logger="app.voice.timing"):
        run_tool_turn(db, HeldFillerStream(hold=0.15))  # the acknowledgement plays for 150 ms
    [record] = [r.voice_turn for r in caplog.records if r.name == "app.voice.timing"]
    assert record["filler"] is True and record["outcome"] == "done"
    assert record["reply_first_audio_ms"] - record["to_first_audio_ms"] >= 100  # first audio: the filler
    assert record["pre_tts_ms"] >= 0  # reply stages time the reply, not the acknowledgement


@pytest.mark.parametrize("marks,expected", [
    ({t.EOT: 10.0, t.FILLER: 11.2, t.FIRST_FRAME: 12.0},
     {"filler": True, "to_first_audio_ms": 1200, "reply_first_audio_ms": 2000}),
    ({t.EOT: 10.0, t.FIRST_FRAME: 12.0}, {"filler": False, "to_first_audio_ms": 2000, "reply_first_audio_ms": 2000}),
    ({t.EOT: 10.0, t.FILLER: 11.2}, {"filler": True, "to_first_audio_ms": 1200, "reply_first_audio_ms": None}),
])
def test_first_audio_is_the_filler_or_the_reply(marks, expected):
    summary = t.TurnTiming(1, marks).summary("done")
    assert {k: summary.get(k) for k in expected} == expected
