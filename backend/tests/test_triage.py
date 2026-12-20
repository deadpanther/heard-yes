import json

import anthropic
import httpx2
import openai
import pytest

from app.agent.llm.anthropic_model import AnthropicChatModel
from app.agent.llm.openai_model import OpenAIChatModel
from app.agent.state import Turn
from app.agent.triage import TriageResult, fallback_confirmation, rule_triage, triage_input
from tests.helpers import triaged


@pytest.mark.parametrize("msg,urgency,crisis", [
    ("My dad has crushing chest pain right now", "emergency", "medical"),
    ("she can't breathe", "emergency", "medical"),
    ("my chest hurts really bad right now", "emergency", "medical"),
    ("there's pressure in my chest", "emergency", "medical"),
    ("I want to end my life", "emergency", "mental_health"),
    ("Can I talk to a real person please", "routine", None),
    ("get me a representative", "routine", None),
])
def test_rules_hit(msg, urgency, crisis):
    r = rule_triage(msg)
    assert (r.urgency, r.crisis_type, r.intents, r.needs_human) == (urgency, crisis, ["other"], True)


@pytest.mark.parametrize("msg", ["I'd like to book a cardiology visit", "Hi there", "Can Doctor Kim see me Monday?"])
def test_rules_miss(msg):
    assert rule_triage(msg) is None


@pytest.mark.parametrize("msg,expected", [
    ("Yes", "yes"), ("yeah, book it", "yes"), ("That's right.", "yes"), ("go ahead please", "yes"),
    ("no", "no"), ("yes but actually the 3:40 one", "no"), ("not that one", "no"),
    ("hmm let me think", "unclear"), ("what about Friday?", "unclear"),
])
def test_fallback_confirmation(msg, expected):
    assert fallback_confirmation(msg) == expected


def test_triage_input_includes_route_and_pending(db):
    from tests.helpers import make_orchestrator
    from datetime import datetime
    orch, state = make_orchestrator(db)
    state.conversation.active_agent = "scheduling"
    state.conversation.transcript = [Turn("supervisor", "Hi"), Turn("caller", "book Okafor")]
    orch.prepare_booking("DOC-002", datetime.fromisoformat(
        orch.next_available(doc_id="DOC-002", limit=1)[0]["start_time"]), "x")
    prompt = triage_input(state)
    assert "Current assistant: scheduling" in prompt and "Pending action: To confirm" in prompt
    assert "<call>" in prompt and "Caller: book Okafor" in prompt


# ---- structured output, real SDKs over mocked HTTP ------------------------

PAYLOAD = triaged(first_name="Maria", last_name=None).model_dump()


def test_openai_structured():
    bodies = []

    def handler(request):
        bodies.append(json.loads(request.content))
        return httpx2.Response(200, json={
            "id": "c", "object": "chat.completion", "created": 0, "model": "gpt-5.4-mini",
            "choices": [{"index": 0, "finish_reason": "stop",
                         "message": {"role": "assistant", "content": json.dumps(PAYLOAD)}}]})

    client = openai.OpenAI(api_key="t", max_retries=0,
                           http_client=openai.DefaultHttpxClient(transport=httpx2.MockTransport(handler)))
    result = OpenAIChatModel("gpt-5.4-mini", client=client, effort="none").structured("sys", "msg", TriageResult)
    assert result == triaged(first_name="Maria")
    fmt = bodies[0]["response_format"]
    assert fmt["type"] == "json_schema" and fmt["json_schema"]["strict"] is True
    assert bodies[0]["reasoning_effort"] == "none"


def test_anthropic_structured():
    bodies = []

    def handler(request):
        bodies.append(json.loads(request.content))
        return httpx2.Response(200, json={
            "id": "m", "type": "message", "role": "assistant", "model": "claude-opus-5-5",
            "content": [{"type": "text", "text": json.dumps(PAYLOAD)}], "stop_reason": "end_turn",
            "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 1}})

    client = anthropic.Anthropic(api_key="t", max_retries=0,
                                 http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(handler)))
    result = AnthropicChatModel("claude-opus-5-5", client=client, effort="low").structured("sys", "msg", TriageResult)
    assert result.first_name == "Maria"
    cfg = bodies[0]["output_config"]
    assert cfg["effort"] == "low" and cfg["format"]["type"] == "json_schema"
