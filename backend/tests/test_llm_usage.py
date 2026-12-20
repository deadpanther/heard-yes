"""Billed tokens are captured from both providers and summed per model, so cost per passed eval case
is computable from a run's records without another model call."""

from types import SimpleNamespace

from app.agent.llm.anthropic_model import AnthropicChatModel
from app.agent.llm.base import Usage, UserMessage, take_usage
from app.agent.llm.openai_model import OpenAIChatModel
from evals.grade import usage_metrics
from evals.run_golden import Budget, Counted, Recorder
from tests.helpers import FakeClient, response, text


def claude_reply(served="claude-opus-5-5"):
    r = response(text("Hello."))
    r.model = served
    r.usage = SimpleNamespace(input_tokens=120, output_tokens=30, cache_read_input_tokens=900,
                              cache_creation_input_tokens=50)
    return r


def test_claude_usage_records_cache_reads_separately_and_the_served_model():
    model = AnthropicChatModel("claude-opus-5-5", client=FakeClient([claude_reply("claude-sonnet-5-5")]), effort="low")
    model.complete("system", [], [UserMessage("hi")])
    assert take_usage() == Usage("claude-sonnet-5-5", 120, 30, 900, 50)
    assert take_usage() is None  # read once


def test_openai_usage_splits_cached_prompt_tokens_out():
    message = SimpleNamespace(content="Hello.", refusal=None, tool_calls=None)
    reply = SimpleNamespace(model="gpt-5.5", choices=[SimpleNamespace(message=message, finish_reason="stop")],
                            usage=SimpleNamespace(prompt_tokens=1000, completion_tokens=40,
                                                  prompt_tokens_details=SimpleNamespace(cached_tokens=800)))
    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=lambda **kw: reply)))
    OpenAIChatModel("gpt-5.5", client=client).complete("system", [], [UserMessage("hi")])
    assert take_usage() == Usage("gpt-5.5", 200, 40, 800)


def test_eval_records_carry_usage_and_sum_to_tokens_per_passed_case():
    rec = Recorder(Budget(10))
    rec.begin(0)
    inner = AnthropicChatModel("claude-opus-5-5", client=FakeClient([claude_reply(), response(text("x"))]), effort="low")
    counted = Counted(inner, rec, "scheduling")
    counted.complete("system", [], [UserMessage("hi")])
    counted.complete("system", [], [UserMessage("hi")])  # a response without usage (e.g. an old SDK) is still counted
    calls = rec.buf[0]["calls"]
    assert calls[0]["usage"]["cached_input_tokens"] == 900 and calls[1]["usage"] is None
    usage = usage_metrics([{"turns": [{"calls": calls}]}], [{"passed": True}, {"passed": False}])
    assert usage["by_model"]["claude-opus-5-5"]["output_tokens"] == 30
    assert usage["tokens_per_passed_case"] == 120 + 30 + 900 + 50 and usage["calls_without_usage"] == 1
