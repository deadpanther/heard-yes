"""Model factory + OpenAI adapter (real SDK over a mocked HTTP transport, no network)."""

import json

import httpx2 as httpx  # openai 3.x uses httpx2
import openai
import pytest

from app.agent.escalation import HumanEscalationQueue
from app.agent.llm.anthropic_model import AnthropicChatModel
from app.agent.llm.base import AssistantMessage, LLMError, SystemNote, ToolCall, ToolResult, ToolResults, UserMessage
from app.agent.llm.factory import create_chat_model, parse_spec
from app.agent.llm.openai_model import OpenAIChatModel
from app.agent.runtime import ChatSession
from tests.helpers import StubTriage
from app.db.database import init_db


@pytest.mark.parametrize("spec,expected", [
    ("anthropic:claude-opus-5-5", ("anthropic", "claude-opus-5-5")),
    ("openai:gpt-5", ("openai", "gpt-5")),
    ("claude-sonnet-5-5", ("anthropic", "claude-sonnet-5-5")),
    ("gpt-4.1", ("openai", "gpt-4.1")),
    (" openai : o3 ", ("openai", "o3")),
])
def test_parse_spec(spec, expected):
    assert parse_spec(spec) == expected


@pytest.mark.parametrize("spec", ["mistral:large", "llama-3", "openai:", ""])
def test_parse_spec_rejects(spec):
    with pytest.raises(ValueError):
        parse_spec(spec)


def test_create_chat_model_types():
    assert isinstance(create_chat_model("anthropic:claude-opus-5-5"), AnthropicChatModel)
    assert isinstance(create_chat_model("openai:gpt-5"), OpenAIChatModel)


def test_cross_provider_history_rebuilds_assistant_turns():
    # An Anthropic-produced turn replayed to OpenAI is rebuilt from text + tool calls, not raw.
    msg = AssistantMessage("ok", (ToolCall("t1", "search_doctors", {"specialty": "x"}),),
                           provider="anthropic", raw=[object()])
    wire = OpenAIChatModel._to_wire(msg)[0]
    assert wire["tool_calls"][0]["function"] == {"name": "search_doctors", "arguments": '{"specialty": "x"}'}
    assert AnthropicChatModel("claude-opus-5-5")._to_wire(
        AssistantMessage("hi", provider="openai"))["content"] == [{"type": "text", "text": "hi"}]


def _openai_client(handler):
    return openai.OpenAI(api_key="test", max_retries=0,
                         http_client=openai.DefaultHttpxClient(transport=httpx.MockTransport(handler)))


def _completion(message, finish_reason):
    return {"id": "c1", "object": "chat.completion", "created": 0, "model": "gpt-5",
            "choices": [{"index": 0, "message": {"role": "assistant", **message},
                         "finish_reason": finish_reason}]}


def test_openai_tool_round_trip_through_session(tmp_path):
    init_db(tmp_path / "ehr.db")
    replies = [
        _completion({"content": None, "tool_calls": [{
            "id": "call_1", "type": "function",
            "function": {"name": "update_caller_details", "arguments": '{"first_name": "Maria"}'}}]},
            "tool_calls"),
        _completion({"content": "Thanks Maria, how can I help?"}, "stop"),
    ]
    bodies = []

    def handler(request):
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json=replies.pop(0))

    client = _openai_client(handler)
    session = ChatSession(lambda name: StubTriage() if name == "triage" else OpenAIChatModel("gpt-5", client=client, effort="low"),
                          db_path=tmp_path / "ehr.db", escalation_queue=HumanEscalationQueue())
    session.greet()
    assert session.send("This is Maria") == "Thanks Maria, how can I help?"
    assert session.session.identity.claims.first_name == "Maria"

    first, second = bodies
    assert first["reasoning_effort"] == "low" and first["max_completion_tokens"] == 16000
    assert [m["role"] for m in first["messages"]] == ["system", "user", "system"]
    assert first["tools"][0]["type"] == "function" and "parameters" in first["tools"][0]["function"]
    assert [m["role"] for m in second["messages"]] == ["system", "user", "system", "assistant", "tool"]
    assert second["messages"][4]["tool_call_id"] == "call_1"


def test_openai_non_reasoning_model_omits_effort_and_marks_errors():
    bodies = []

    def handler(request):
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json=_completion({"content": "hi"}, "stop"))

    model = OpenAIChatModel("gpt-4.1", client=_openai_client(handler))
    model.complete("sys", [], [UserMessage("u"), SystemNote("n"),
                               AssistantMessage("", (ToolCall("c", "x", "not json"),)),
                               ToolResults((ToolResult("c", "boom", is_error=True),))])
    assert "reasoning_effort" not in bodies[0]
    assert bodies[0]["messages"][3]["tool_calls"][0]["function"]["arguments"] == "not json"
    assert bodies[0]["messages"][4]["content"] == "ERROR: boom"


def test_openai_refusal_and_http_errors():
    refusal = lambda r: httpx.Response(200, json=_completion({"content": None, "refusal": "nope"}, "stop"))
    assert OpenAIChatModel("gpt-5", client=_openai_client(refusal)).complete("s", [], [UserMessage("u")]).stop_reason == "refusal"
    failing = lambda r: httpx.Response(401, json={"error": {"message": "bad key"}})
    with pytest.raises(LLMError):
        OpenAIChatModel("gpt-5", client=_openai_client(failing)).complete("s", [], [UserMessage("u")])
