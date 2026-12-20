"""Real Anthropic SDK against a mocked HTTP transport: checks the request shape the SDK builds
and that real response blocks round-trip into the next request. Does NOT prove the live API accepts it."""

import json

import anthropic
import httpx2

from app.agent.escalation import HumanEscalationQueue
from app.agent.llm.anthropic_model import AnthropicChatModel
from app.agent.runtime import ChatSession
from tests.helpers import StubTriage
from app.db.database import init_db


def _message(content, stop_reason):
    return {"id": "msg_1", "type": "message", "role": "assistant", "model": "claude-opus-5-5",
            "content": content, "stop_reason": stop_reason, "stop_sequence": None,
            "usage": {"input_tokens": 10, "output_tokens": 5}}


def test_request_shape_and_block_round_trip(tmp_path):
    init_db(tmp_path / "ehr.db")
    replies = [
        _message([{"type": "thinking", "thinking": "", "signature": "sig"},
                  {"type": "tool_use", "id": "toolu_1", "name": "update_caller_details",
                   "input": {"first_name": "Maria", "intents": ["other"]}}], "tool_use"),
        _message([{"type": "text", "text": "Got it, Maria."}], "end_turn"),
    ]
    requests = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        requests.append((request, json.loads(request.content)))
        return httpx2.Response(200, json=replies.pop(0))

    client = anthropic.Anthropic(
        api_key="test", max_retries=0,
        http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(handler)),
    )
    model = lambda name: StubTriage() if name == "triage" else AnthropicChatModel("claude-opus-5-5", client=client, effort="low")
    session = ChatSession(model, db_path=tmp_path / "ehr.db", escalation_queue=HumanEscalationQueue())
    session.greet()
    assert session.send("I'm Maria") == "Got it, Maria."

    first_req, first = requests[0]
    assert "server-side-fallback-2026-07-01" in first_req.headers["anthropic-beta"]
    assert first["fallbacks"] == "default"
    assert first["cache_control"] == {"type": "ephemeral"}
    assert first["output_config"] == {"effort": "low"}
    assert [m["role"] for m in first["messages"]] == ["user", "system"]

    _, second = requests[1]
    assert [m["role"] for m in second["messages"]] == ["user", "system", "assistant", "user"]
    assert second["messages"][2]["content"][0] == {"type": "thinking", "thinking": "", "signature": "sig"}
    assert second["messages"][3]["content"][0]["tool_use_id"] == "toolu_1"
    assert session.session.identity.claims.first_name == "Maria"
