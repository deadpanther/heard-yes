"""Voice turn timing (one log line per turn, no caller/reply text) and when "speaking" is published."""

import asyncio
import logging

from app.voice import timing as t
from app.voice.bridge import TOPIC_TTS, VoiceBridge
from app.voice.speaker import AgentSpeaker
from app.voice.turns import Partial, Utterance
from tests.helpers import make_session, response, text
from tests.test_agent_speaker import FakeSource, FakeStream, pcm

QUESTION = "Which dermatologists do you have?"
REPLY = "We have two dermatologists, Doctor Novak and Doctor Mendez."


def test_summary_stage_math_and_missing_marks():
    timing = t.TurnTiming(3, {t.EOT: 10.0, t.FLUSH: 10.8, t.AGENT_START: 10.801, t.AGENT_END: 12.5,
                              t.TTS_REQUEST: 12.502, t.TTS_FIRST_BYTE: 12.7, t.FIRST_FRAME: 12.701},
                          session="abcd1234")
    assert timing.summary("interrupted") == {
        "session": "abcd1234", "turn": 3, "outcome": "interrupted", "grace_ms": 800, "queue_ms": 1,
        "agent_ms": 1699, "pre_tts_ms": 2, "tts_first_byte_ms": 198, "first_frame_ms": 1,
        "filler": False, "reply_first_audio_ms": 2701, "to_first_audio_ms": 2701}  # no END mark: no playout_ms
    timing.mark(t.EOT)  # first mark wins
    assert timing.marks[t.EOT] == 10.0


def run_turn(db, stream, barge_in=False):
    session, _, _ = make_session(db, [response(text(REPLY))])
    published = []

    async def publish(topic, payload):
        published.append((topic, payload))

    async def main(barge_in):
        bridge = VoiceBridge(lambda: session, publish, AgentSpeaker(FakeSource(), stream))
        worker = asyncio.create_task(bridge.run())
        await bridge.on_event(Utterance(QUESTION))
        for _ in range(200):
            await asyncio.sleep(0.01)
            states = [p["state"] for topic, p in published if topic == TOPIC_TTS]
            if barge_in and bridge.speaker.speaking:
                await bridge.on_event(Partial("wait"))
                barge_in = False
            if states and states[-1] != "speaking":
                break
        worker.cancel()
        return session, [p["state"] for topic, p in published if topic == TOPIC_TTS]

    return asyncio.run(main(barge_in))


def test_speaking_then_done_and_one_timing_line_without_text(db, caplog):
    with caplog.at_level(logging.INFO, logger="app.voice.timing"):
        session, states = run_turn(db, FakeStream(pcm(1.5), pcm(1)))
    assert states == ["speaking", "done"]
    [record] = [r for r in caplog.records if r.name == "app.voice.timing"]
    line = record.voice_turn
    assert line["session"] == session.session_id[:8] and line["turn"] == 1 and line["outcome"] == "done"
    assert {"grace_ms", "agent_ms", "tts_first_byte_ms", "first_frame_ms", "playout_ms",
            "to_first_audio_ms"} <= set(line)
    message = record.getMessage()
    assert QUESTION not in message and REPLY not in message and "Novak" not in message


def test_interrupted_before_any_audio_never_says_speaking(db):
    _, states = run_turn(db, FakeStream(hold=asyncio.Event()), barge_in=True)  # Cartesia hasn't answered yet
    assert states == ["interrupted"]


def test_summary_includes_agent_sub_stages_when_present():
    timing = t.TurnTiming(1, {t.EOT: 1.0, t.FIRST_FRAME: 3.0})
    assert "agent_stages" not in timing.summary("done")
    timing.agent_stages = {"llm_triage": 410.0, "agents": [900.0, 650.0], "verifier": 2.0, "total": 1980.0}
    assert timing.summary("done")["agent_stages"]["agents"] == [900.0, 650.0]
