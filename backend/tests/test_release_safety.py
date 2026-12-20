"""Public deployment must not turn offline fixtures into real writes or unbounded paid turns."""

import asyncio
from types import SimpleNamespace

import pytest

from app.agent.state import SessionState
from app.core.config import settings
from app.voice import timing
from app.voice.bridge import TOPIC_ERROR, TOPIC_REPLY, VoiceBridge


def test_voice_turns_share_the_text_session_message_budget(monkeypatch):
    monkeypatch.setattr(settings, "rate_limit_messages_per_minute", 2)
    calls, messages = [], []
    state = SessionState.new("voice-rate-test")

    def send(text, **kwargs):
        calls.append(text)
        return "Hello."

    chat = SimpleNamespace(session=state, session_id=state.conversation.session_id,
                           last_turn_timing={}, send=send)

    async def publish(topic, payload):
        messages.append((topic, payload))

    async def exercise():
        bridge = VoiceBridge(lambda: chat, publish)
        results = [await bridge._turn("hello", timing.TurnTiming(i, {})) for i in range(3)]
        assert results[-1] == "rate_limited"

    asyncio.run(exercise())
    assert len(calls) == 2
    assert len([m for m in messages if m[0] == TOPIC_REPLY]) == 2
    assert any(topic == TOPIC_ERROR and "Too many messages" in body["message"] for topic, body in messages)


def test_voice_budget_wait_keeps_event_loop_responsive_and_failure_allows_next_turn(monkeypatch):
    from threading import Event
    from fastapi import HTTPException
    from app.voice.bridge import buckets, TURN_FAILED
    calls, messages = [], []
    state = SessionState.new('voice-store-failure')
    chat = SimpleNamespace(session=state, session_id=state.conversation.session_id,
        last_turn_timing={}, send=lambda text, **kwargs: (calls.append(text), 'Hello.')[1])
    async def publish(topic, payload):
        messages.append((topic, payload))
    async def exercise():
        loop = asyncio.get_running_loop()
        released = Event()
        def unavailable(keys, limit):
            loop.call_soon_threadsafe(released.set)
            assert released.wait(2), 'Budget storage blocked the voice event loop'
            raise HTTPException(503, 'private storage details')
        monkeypatch.setattr(buckets, 'take', unavailable)
        bridge = VoiceBridge(lambda: chat, publish)
        assert await bridge._turn('first', timing.TurnTiming(1, {})) == 'budget_unavailable'
        assert calls == []
        monkeypatch.setattr(buckets, 'take', lambda *args: 0)
        await bridge._turn('second', timing.TurnTiming(2, {}))
        assert calls == ['second']
    asyncio.run(exercise())
    assert any(topic == TOPIC_ERROR and body['message'] == TURN_FAILED for topic, body in messages)
    assert 'private storage details' not in str(messages)


def test_cancelled_voice_turn_drains_synchronous_effect_before_shutdown(monkeypatch):
    from threading import Event
    entered, release, finished = Event(), Event(), Event()
    state = SessionState.new('voice-shutdown')
    def send(*args, **kwargs):
        entered.set()
        assert release.wait(3)
        finished.set()  # represents the final durable write or external effect in this turn
        return 'Hello.'
    chat = SimpleNamespace(session=state, session_id=state.conversation.session_id,
                           last_turn_timing={}, send=send)
    async def publish(*args):
        pass
    async def exercise():
        bridge = VoiceBridge(lambda: chat, publish)
        turn = asyncio.create_task(bridge._turn('synthetic', timing.TurnTiming(1, {})))
        try:
            assert await asyncio.to_thread(entered.wait, 2)
            turn.cancel()
            await asyncio.sleep(0)
            turn.cancel()  # repeated shutdown cancellation must also wait for the thread
            await asyncio.sleep(0)
            assert not turn.done() and not finished.is_set()
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError):
            await turn
        assert finished.is_set()
    asyncio.run(exercise())


def test_live_eval_refuses_real_ehr_before_loading_fixtures(monkeypatch):
    from evals import run_golden

    monkeypatch.setattr(settings, "ehr_backend", "fhir")
    with pytest.raises(SystemExit, match="Never run them against a real EHR"):
        run_golden.run(SimpleNamespace())


def test_production_exception_logs_keep_locations_without_sensitive_exception_values():
    import json
    import logging
    import sys

    from app.core.logging_config import JsonFormatter

    try:
        raise RuntimeError("caller patient details and credentials must stay out of logs")
    except RuntimeError:
        record = logging.getLogger("app.test").makeRecord(
            "app.test", logging.ERROR, __file__, 1, "Provider failed", (), sys.exc_info())
    formatted = JsonFormatter(exception_details=False).format(record)
    assert "patient details" not in formatted and "credentials must" not in formatted
    exception = json.loads(formatted)["exc"]
    assert exception["type"] == "RuntimeError" and exception["frames"]
