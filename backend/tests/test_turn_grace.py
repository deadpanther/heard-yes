"""End-of-turn grace: a pause mid-thought doesn't split one question into two agent turns."""

import asyncio

import pytest

from app.core.config import settings
from app.voice.bridge import TOPIC_PARTIAL, TOPIC_USER, VoiceBridge, grace_seconds
from app.voice.turns import Partial, Utterance


@pytest.fixture
def grace(monkeypatch):
    monkeypatch.setattr(settings, "turn_end_grace_ms", 150)
    monkeypatch.setattr(settings, "turn_end_grace_connector_ms", 400)


def run(script):
    """script: list of (delay_seconds_before, event). Returns published (topic, text) pairs."""
    published = []

    async def publish(topic, payload):
        published.append((topic, payload.get("text")))

    async def main():
        bridge = VoiceBridge(lambda: None, publish)
        for delay, event in script:
            await asyncio.sleep(delay)
            await bridge.on_event(event)
        await asyncio.sleep(0.6)  # let any held speech flush
        return bridge

    bridge = asyncio.run(main())
    return published, bridge


def users(published):
    return [t for topic, t in published if topic == TOPIC_USER]


@pytest.mark.parametrize("text,expected_ms", [
    ("Which doctors do you have?", 150), ("Which doctors do you have and", 400),
    ("um", 400), ("So, uh...", 400), ("Book it, thanks.", 150),
])
def test_grace_is_longer_after_a_connector(grace, text, expected_ms):
    assert grace_seconds(text) == expected_ms / 1000


def test_pause_mid_thought_becomes_one_turn(grace):
    published, bridge = run([
        (0, Utterance("Hi. Which dermatologist do you have?")),
        (0.08, Partial("and where")),  # caller resumes inside the grace window
        (0.05, Utterance("and where and when do they see patients.")),
    ])
    assert users(published) == ["Hi. Which dermatologist do you have? and where and when do they see patients."]
    assert bridge._utterances.qsize() == 1
    # The live line keeps showing the whole thing while it's held.
    assert (TOPIC_PARTIAL, "Hi. Which dermatologist do you have? and where") in published


def test_finished_turn_is_sent_after_the_grace_period(grace):
    published, bridge = run([(0, Utterance("Which dermatologists do you have?"))])
    assert users(published) == ["Which dermatologists do you have?"] and bridge._utterances.qsize() == 1


def test_separate_turns_stay_separate_after_the_window(grace):
    published, _ = run([
        (0, Utterance("Which dermatologists do you have?")),
        (0.3, Utterance("Thanks.")),  # well after the 150 ms window
    ])
    assert users(published) == ["Which dermatologists do you have?", "Thanks."]


def test_trailing_connector_waits_longer(grace):
    published, _ = run([
        (0, Utterance("I'd like to book with Doctor Mendez and")),
        (0.25, Utterance("can it be on Friday?")),  # past 150 ms, inside the 400 ms connector grace
    ])
    assert users(published) == ["I'd like to book with Doctor Mendez and can it be on Friday?"]


def test_zero_grace_sends_immediately(monkeypatch):
    published, _ = run([(0, Utterance("Hi.")), (0, Utterance("Hello?"))])
    assert users(published) == ["Hi.", "Hello?"]


def test_close_drops_held_speech(grace):
    published = []

    async def publish(topic, payload):
        published.append((topic, payload.get("text")))

    async def main():
        bridge = VoiceBridge(lambda: None, publish)
        await bridge.on_event(Utterance("Hello"))
        bridge.close()
        await asyncio.sleep(0.3)

    asyncio.run(main())
    assert users(published) == []
