"""Safety and robustness from the adversarial review: crisis and emergency rules run on every turn
(also after a ticket exists), any emergency gets 911 advice, an LLM-triaged emergency never waits
for speculative agent work, stalled triage calls can't starve later turns, held voice is never
stranded, and scheduling clocks can run on the clinic's own time zone."""

import asyncio
import itertools
import logging
import threading
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import anthropic
import httpx2
import openai
import pytest

from app.agent.escalation import HumanEscalationQueue
from app.agent.llm.anthropic_model import AnthropicChatModel
from app.agent.llm.base import LLMError
from app.agent.llm.openai_model import OpenAIChatModel
from app.agent.orchestrator import SchedulingOrchestrator
from app.agent.runtime import ChatSession
from app.agent.state import SessionState
from app.agent.triage import TriageResult, rule_triage
from app.api.routes.tts import latest_reply
from app.core.checks import config_errors
from app.core.config import settings
from app.voice import bridge as voice_bridge
from app.voice.bridge import TOPIC_USER, VoiceBridge
from app.voice.turns import Partial, Utterance
from tests.helpers import Clock, StubTriage, make_session, response, text, tool_use, triaged
from tests.test_barge_in import FakeSpeaker, start, tts_states, wait_for

LLM_ONLY_EMERGENCY = "Something is really wrong with my dad, he's turning blue"  # no keyword rule matches
EMERGENCY = dict(intents=["other"], urgency="emergency", crisis_type="medical", needs_human=True,
                 summary="Possible medical emergency.")


def tickets(session):
    return session.escalation_queue.tickets


# ---- keyword rules: recall first ----------------------------------------------------------------

MEDICAL = [
    "My dad has crushing chest pain right now", "I have chest pains", "my chest hurts", "chest tightness",
    "there's pressure in my chest", "I think I'm having a heart attack",
    "I can't breathe", "I can not breathe", "she cannot breathe", "he's having trouble breathing",
    "I'm short of breath", "she's not breathing",
    "I think he's having a stroke", "her face is drooping", "his speech is slurred, slurred speech",
    "My dad is having seizures", "he had a seizure", "she passed out", "he's unconscious", "she's unresponsive",
    "there's severe bleeding", "it won't stop bleeding", "he's bleeding heavily",
    "I think she overdosed", "he took an overdose", "I took too many pills",
    "my throat is closing", "I think it's anaphylaxis",
]
CRISIS = [
    "I want to kill myself", "Honestly I want to kill myself", "I've been thinking about suicide",
    "I feel suicidal", "I want to end it all", "I want to end my life", "I don't want to live anymore",
    "I just want to die", "I've been hurting myself", "I want to hurt myself", "I keep thinking about self-harm",
    "I want to take my own life",
]
# Reported false positives: staff requests are still escalated on purpose (recall over precision);
# they must just not lock the caller out afterwards.
FALSE_POSITIVES = [
    ("I'd like to speak with someone about booking an appointment", None),
    ("Can I talk to someone about rescheduling?", None),
]
# No longer crisis keywords (round 2): "end my" alone isn't one, and ambiguous "hurt myself" adds the
# 988 line to an ordinary turn (test_false_positive_escalation_does_not_lock_the_call); LLM triage
# still judges both.
NOT_CRISIS = ["I hurt myself skiing, can I book an orthopedist?", "Can we end my appointment a bit early?"]


@pytest.mark.parametrize("phrase", MEDICAL)
def test_medical_emergency_phrasings_trigger(phrase):
    r = rule_triage(phrase)
    assert r is not None and (r.urgency, r.crisis_type) == ("emergency", "medical")


@pytest.mark.parametrize("phrase", CRISIS)
def test_crisis_phrasings_trigger(phrase):
    r = rule_triage(phrase)
    assert r is not None and (r.urgency, r.crisis_type) == ("emergency", "mental_health")


@pytest.mark.parametrize("phrase,crisis", FALSE_POSITIVES)
def test_reported_false_positives_still_trigger(phrase, crisis):
    r = rule_triage(phrase)
    assert r is not None and r.crisis_type == crisis


@pytest.mark.parametrize("phrase", NOT_CRISIS)
def test_reported_crisis_false_positives_no_longer_trigger(phrase):
    assert rule_triage(phrase) is None


def test_llm_only_phrase_is_not_keyword_caught():
    assert rule_triage(LLM_ONLY_EMERGENCY) is None  # the tests below rely on LLM triage for it


# ---- escalation-lock-swallows-crisis / keyword-false-positive-crisis-lock ----------------------

def test_crisis_after_a_routine_ticket_gets_988_and_an_emergency_ticket(db):
    s, _, _ = make_session(db, [], [triaged(intents=["other"], needs_human=True, summary="Refill.")])
    s.send("I need a refill of my blood pressure meds")
    reply = s.send("Honestly I want to kill myself")
    queue = tickets(s)
    assert "988" in reply
    assert [t["urgency"] for t in queue] == ["routine", "emergency"]  # staff paged at emergency urgency
    assert s.session.conversation.escalation_ticket == queue[-1]["ticket_id"] and queue[-1]["ticket_id"] in reply
    transcript = s.session.conversation.transcript
    assert any(t.speaker == "caller" and "kill myself" in t.text for t in transcript)  # staff can read it
    assert latest_reply(transcript) == reply  # /tts voices this reply, not the previous one


def test_medical_emergency_after_a_routine_ticket_gets_911(db):
    s, _, _ = make_session(db, [], [triaged(intents=["other"], needs_human=True, summary="Billing.")])
    s.send("I have a question about a charge on my bill")
    reply = s.send("Wait, my chest hurts really bad")
    assert "911" in reply and [t["urgency"] for t in tickets(s)] == ["routine", "emergency"]


def test_repeated_crisis_keeps_one_ticket_and_still_gives_988(db):
    s, _, _ = make_session(db)
    s.send("I want to end my life")
    again = s.send("I really don't want to live anymore")
    assert "988" in again and "ESC-0001" in again and len(tickets(s)) == 1


def test_repeated_staff_request_reuses_the_ticket(db):
    s, _, _ = make_session(db, [], [triaged(intents=["other"], needs_human=True, summary="Billing."),
                                    triaged(intents=["other"], needs_human=True, summary="Billing, call back.")])
    s.send("I have a question about a charge on my bill")
    again = s.send("Can somebody call me back about the bill today?")
    assert "ESC-0001" in again and len(tickets(s)) == 1


def test_false_positive_escalation_does_not_lock_the_call(db):
    s, client, stub = make_session(db, [response(text("Sure, which day works for you?"))] * 2,
                                   [triaged(intents=["book_appointment"], specialty="Orthopedics")])
    first = s.send("I hurt myself skiing, can I book an orthopedist?")
    assert first.startswith("Sure, which day works for you?") and "988" in first  # booking goes on, 988 added
    second = s.send("I just need a knee appointment please")
    assert second == "Sure, which day works for you?"  # handled by the scheduling agent
    assert stub.calls == 2 and len(client.calls) == 2
    assert s.session.conversation.escalation_ticket is None and tickets(s) == []


def test_escalate_tool_after_a_ticket_reuses_it(db):
    s, _, _ = make_session(db, [response(tool_use("e", "escalate_to_human", reason="Wants a callback.")),
                                response(text("Staff will call you back."))], [triaged(intents=["other"])])
    s.send("I want to speak to a person")
    s.send("Thanks, please have them call me back")
    assert len(tickets(s)) == 1 and s.session.conversation.escalation_ticket == "ESC-0001"


def test_urgency_does_not_drop_after_an_emergency_ticket(db):
    s, _, _ = make_session(db, [response(text("Please take care."))], [triaged(intents=["greeting"])])
    s.send("My chest hurts")
    s.send("Okay, thank you")
    assert s.session.conversation.urgency == "emergency"


# ---- emergency-no-crisis-type-no-911 ------------------------------------------------------------

def test_llm_emergency_without_crisis_type_gets_911(db):
    phrase = "My toddler just swallowed some bleach"
    assert rule_triage(phrase) is None
    s, _, _ = make_session(db, [], [triaged(**{**EMERGENCY, "crisis_type": None})])
    reply = s.send(phrase)
    assert "911" in reply and tickets(s)[0]["urgency"] == "emergency"


def test_emergency_escalation_by_the_agent_always_says_911(db):
    s, _, _ = make_session(db, [response(tool_use("e", "escalate_to_human", reason="Dad turning blue.",
                                                  urgency="emergency")),
                                response(text("I've alerted our staff."))])  # triage down; model forgot 911
    reply = s.send(LLM_ONLY_EMERGENCY)
    assert "911" in reply and tickets(s)[0]["urgency"] == "emergency"


# ---- keyword-emergency-gaps-delayed: an LLM emergency preempts the speculative call -------------

def test_llm_emergency_mid_task_does_not_wait_for_the_speculative_call(db):
    s, client, _ = make_session(db, [response(text("Which specialty?")), response(text("SPECULATIVE"))],
                                [triaged(intents=["discover_doctors"]), triaged(**EMERGENCY)])
    s.send("Which doctors do you have?")
    assert s.session.conversation.active_agent == "scheduling"
    release, scripted = threading.Event(), client._create

    def stalled(**kw):
        release.wait(5)
        return scripted(**kw)

    client.beta.messages.create = stalled
    agent = s.agents["scheduling"]
    history = len(agent.history)
    started = time.perf_counter()
    try:
        reply = s.send(LLM_ONLY_EMERGENCY)
        took = time.perf_counter() - started
    finally:
        release.set()
    assert "911" in reply and took < 1.0
    time.sleep(0.1)  # the abandoned call returns: nothing of it is committed
    assert len(agent.history) == history
    assert not any("SPECULATIVE" in t.text for t in s.session.conversation.transcript)


# ---- triage-pool-saturation ---------------------------------------------------------------------

def test_stalled_triage_calls_never_starve_later_turns(db, monkeypatch):
    monkeypatch.setattr(settings, "triage_timeout_seconds", 0.05)
    stalls, release, count = 10, threading.Event(), itertools.count(1)  # more than any fixed pool
    s, _, stub = make_session(db, [response(text("Hello!")) for _ in range(stalls + 1)])

    def structured(system, prompt, schema):
        if next(count) <= stalls:
            release.wait(5)
            raise LLMError("stalled")
        return triaged(**EMERGENCY)

    stub.structured = structured
    try:
        for _ in range(stalls):
            s.send("Hello there")  # each triage call stalls; the turn goes on without it
        reply = s.send(LLM_ONLY_EMERGENCY)
    finally:
        release.set()
    assert "911" in reply and s.session.conversation.escalation_ticket


def _sdk_model(provider, handler):
    transport = httpx2.MockTransport(handler)
    if provider == "openai":  # SDK default retries (2) left on: structured() must turn them off
        client = openai.OpenAI(api_key="t", http_client=openai.DefaultHttpxClient(transport=transport))
        return OpenAIChatModel("gpt-5.4-mini", client=client, effort="none")
    client = anthropic.Anthropic(api_key="t", http_client=anthropic.DefaultHttpxClient(transport=transport))
    return AnthropicChatModel("claude-opus-5-5", client=client, effort="low")


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
def test_triage_call_is_one_attempt_within_the_triage_deadline(provider, monkeypatch):
    monkeypatch.setattr(settings, "triage_timeout_seconds", 1.5)
    timeouts = []

    def handler(request):
        timeouts.append(request.extensions.get("timeout", {}).get("read"))
        return httpx2.Response(500, json={"error": {"message": "down", "type": "server_error"}})

    with pytest.raises(LLMError):
        _sdk_model(provider, handler).structured("sys", "msg", TriageResult)
    assert timeouts == [1.5]  # one try, and a stalled one gives its thread back at the deadline


# ---- voice-partial-dead-air ---------------------------------------------------------------------

def test_held_utterance_flushed_when_a_partial_is_never_finalized(monkeypatch):
    monkeypatch.setattr(settings, "turn_end_grace_ms", 100)
    monkeypatch.setattr(voice_bridge, "partial_timeout_seconds", lambda configuration=None: 0.2, raising=False)
    published = []

    async def publish(topic, payload):
        published.append((topic, payload.get("text")))

    async def main():
        bridge = VoiceBridge(lambda: None, publish)
        await bridge.on_event(Utterance("I'd like to book with Doctor Chen."))
        await asyncio.sleep(0.03)
        await bridge.on_event(Partial("uh"))  # no EndOfTurn follows (e.g. a Deepgram reconnect)
        await asyncio.sleep(0.6)
        return bridge

    bridge = asyncio.run(main())
    assert [t for topic, t in published if topic == TOPIC_USER] == ["I'd like to book with Doctor Chen."]
    assert not bridge._held


def _slow_session(db, replies, delay=0.3):
    s, client, _ = make_session(db, [response(text(r)) for r in replies],
                                [triaged(intents=["discover_doctors"]) for _ in replies])
    scripted = client._create

    def slow(**kw):
        time.sleep(delay)
        return scripted(**kw)

    client.beta.messages.create = slow
    return s


def test_reply_spoken_when_a_partial_during_processing_is_never_finalized(db, monkeypatch):
    monkeypatch.setattr(voice_bridge, "partial_timeout_seconds", lambda configuration=None: 0.2, raising=False)
    s = _slow_session(db, ["We have Doctor Novak."])

    async def main():
        speaker = FakeSpeaker()
        speaker.finish.set()
        bridge, published = start(s, speaker)
        worker = asyncio.create_task(bridge.run())
        await bridge.on_event(Utterance("Which dermatologists do you have?"))
        await asyncio.sleep(0.1)
        await bridge.on_event(Partial("uh"))  # never finalized
        await wait_for(published, lambda p: bool(tts_states(p)) and tts_states(p)[-1] != "speaking")
        worker.cancel()
        return speaker, published

    speaker, published = asyncio.run(main())
    assert tts_states(published) == ["speaking", "done"] and speaker.spoken == ["We have Doctor Novak."]


def test_reply_still_skipped_when_the_partial_becomes_a_new_turn(db, monkeypatch):
    monkeypatch.setattr(voice_bridge, "partial_timeout_seconds", lambda configuration=None: 5, raising=False)
    s = _slow_session(db, ["First answer.", "Second answer."])

    async def main():
        speaker = FakeSpeaker()
        speaker.finish.set()
        bridge, published = start(s, speaker)
        worker = asyncio.create_task(bridge.run())
        await bridge.on_event(Utterance("First question."))
        await asyncio.sleep(0.1)
        await bridge.on_event(Partial("and also"))
        await asyncio.sleep(0.4)  # the first reply is ready while the caller is still talking
        await bridge.on_event(Utterance("And also a second question."))
        await wait_for(published, lambda p: tts_states(p)[-1:] == ["done"])
        worker.cancel()
        return speaker, published

    speaker, published = asyncio.run(main())
    assert tts_states(published) == ["skipped", "speaking", "done"] and speaker.spoken == ["Second answer."]


# ---- naive-local-clock-utc-container ------------------------------------------------------------

def _far_zone() -> str:
    """A zone whose wall clock differs from this machine's by many hours, whatever it is."""
    local = datetime.now()
    return max(("Pacific/Kiritimati", "Etc/GMT+12"),
               key=lambda tz: abs(datetime.now(ZoneInfo(tz)).replace(tzinfo=None) - local))


def _close(a: datetime, b: datetime) -> bool:
    return abs(a - b) < timedelta(minutes=2)


def test_clinic_timezone_drives_the_default_scheduling_clocks(db, monkeypatch):
    tz = _far_zone()
    monkeypatch.setattr(settings, "clinic_timezone", tz, raising=False)
    clinic = datetime.now(ZoneInfo(tz)).replace(tzinfo=None)
    state = SessionState.new("tz")
    orchestrator = SchedulingOrchestrator(state.scheduling, state.identity, state.conversation, db)
    stub = StubTriage([triaged(intents=["greeting"])])
    session = ChatSession(lambda name: stub, db_path=db, escalation_queue=HumanEscalationQueue())
    assert _close(orchestrator.clock(), clinic) and _close(session.clock(), clinic)


def test_agent_time_note_uses_clinic_time(db, monkeypatch):
    tz = _far_zone()
    monkeypatch.setattr(settings, "clinic_timezone", tz, raising=False)
    s, client, _ = make_session(db, [response(text("Hello!"))], [triaged(intents=["greeting"])])
    s.send("Hi")
    note = next(m["content"] for m in client.calls[0]["messages"]
                if m["role"] == "system" and "Current time:" in m["content"])
    said = datetime.strptime(note.split("Current time: ")[1].splitlines()[0], "%A %Y-%m-%d %H:%M")
    assert _close(said, datetime.now(ZoneInfo(tz)).replace(tzinfo=None))


def test_triage_calendar_follows_the_session_clock(db):
    s, _, stub = make_session(db, [response(text("Hello!"))], [triaged(intents=["greeting"])],
                              clock=Clock(datetime(2027, 3, 3, 10, 0)))
    s.send("Hi")
    assert "Today: Wednesday 2027-03-03" in stub.last_prompt


def test_unset_clinic_timezone_warns_at_startup_and_a_bad_one_is_refused(monkeypatch, tmp_path, caplog):
    from app.main import check_startup

    monkeypatch.setattr(settings, "database_path", str(tmp_path / "ehr.db"))
    monkeypatch.delenv("WEB_CONCURRENCY", raising=False)
    monkeypatch.setattr("sys.argv", ["uvicorn", "app.main:app"])
    monkeypatch.setattr(settings, "clinic_timezone", None, raising=False)
    with caplog.at_level(logging.WARNING, logger="app.main"):
        check_startup()
    assert sum("CLINIC_TIMEZONE" in r.getMessage() for r in caplog.records) == 1
    monkeypatch.setattr(settings, "clinic_timezone", "Mars/Olympus_Mons")
    assert any("CLINIC_TIMEZONE" in e for e in config_errors(settings))
