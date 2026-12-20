import json
from functools import lru_cache
from typing import Any

import openai
import pydantic

from app.agent.llm.base import (
    AssistantMessage, ChatModel, SchemaT, Completion, LLMError, Message, SystemNote, ToolCall,
    ToolResults, Usage, UserMessage, note_usage,
)
from app.core.config import settings
from app.agent.provider_observations import observed

MAX_COMPLETION_TOKENS = 16000
# ponytail: name-prefix check for reasoning models; make it a setting if it misfires.
REASONING_PREFIXES = ("gpt-5", "o1", "o3", "o4")
_STOP = {"stop": "end_turn", "tool_calls": "tool_use", "length": "max_tokens", "content_filter": "refusal"}


def _note_usage(model: str, response: Any) -> None:
    u = getattr(response, "usage", None)
    if u is not None:  # prompt_tokens includes the cached part, billed at the cached rate
        details = getattr(u, "prompt_tokens_details", None)
        cached = (getattr(details, "cached_tokens", 0) or 0) if details else 0
        note_usage(Usage(getattr(response, "model", None) or model, (u.prompt_tokens or 0) - cached,
                         u.completion_tokens or 0, cached))


@lru_cache
def _default_client() -> openai.OpenAI:
    key = settings.openai_api_key
    return openai.OpenAI(api_key=key.get_secret_value() if key else None)


def _parse_args(raw: str) -> Any:
    try:
        return json.loads(raw or "{}")
    except json.JSONDecodeError:
        return raw  # Toolset validation turns this into an error result for the model


class OpenAIChatModel(ChatModel):
    """OpenAI via Chat Completions with function tools."""

    provider = "openai"

    def __init__(self, model: str, client: Any = None, effort: str | None = None):
        super().__init__(model)
        self._client = client
        self.effort = effort or settings.openai_reasoning_effort or settings.agent_effort

    @staticmethod
    def _to_wire(m: Message) -> list[dict]:
        match m:
            case UserMessage(text):
                return [{"role": "user", "content": text}]
            case SystemNote(text):
                return [{"role": "system", "content": text}]
            case AssistantMessage():
                msg: dict[str, Any] = {"role": "assistant", "content": m.text or None}
                if m.tool_calls:
                    msg["tool_calls"] = [
                        {"id": c.id, "type": "function",
                         "function": {"name": c.name,
                                      "arguments": c.input if isinstance(c.input, str) else json.dumps(c.input)}}
                        for c in m.tool_calls
                    ]
                return [msg]
            case ToolResults(results):
                return [{"role": "tool", "tool_call_id": r.tool_call_id,
                         "content": f"ERROR: {r.content}" if r.is_error else r.content} for r in results]
        raise TypeError(f"Unknown message type {type(m)}")

    def _effort_kwargs(self) -> dict[str, Any]:
        return {"reasoning_effort": self.effort} if self.model.startswith(REASONING_PREFIXES) else {}

    @observed('openai', 'complete')
    def complete(self, system: str, tools: list[dict], messages: list[Message]) -> Completion:
        kwargs = self._effort_kwargs()
        try:
            response = (self._client or _default_client()).chat.completions.create(
                model=self.model,
                max_completion_tokens=MAX_COMPLETION_TOKENS,
                messages=[{"role": "system", "content": system},
                          *[w for m in messages for w in self._to_wire(m)]],
                tools=[{"type": "function", "function": {
                    "name": t["name"], "description": t["description"], "parameters": t["input_schema"],
                }} for t in tools],
                **kwargs,
            )
        except openai.OpenAIError as e:
            raise LLMError('OpenAI call failed. Ask an administrator to review provider diagnostics.') from e

        _note_usage(self.model, response)
        choice = response.choices[0]
        msg = choice.message
        if msg.refusal:
            return Completion(AssistantMessage(msg.refusal, provider=self.provider), "refusal")
        calls = tuple(
            ToolCall(c.id, c.function.name, _parse_args(c.function.arguments))
            for c in (msg.tool_calls or []) if c.type == "function"
        )
        message = AssistantMessage((msg.content or "").strip(), calls, self.provider)
        return Completion(message, _STOP.get(choice.finish_reason, "end_turn"))

    @observed('openai', 'structured')
    def structured(self, system: str, prompt: str, schema: type[SchemaT]) -> SchemaT:
        try:
            # Triage's call: one try within its deadline, so a stalled call frees its thread (SDK
            # default: 600 s and 2 retries).
            client = (self._client or _default_client()).with_options(
                timeout=settings.triage_timeout_seconds, max_retries=0)
            response = client.chat.completions.parse(
                model=self.model,
                max_completion_tokens=MAX_COMPLETION_TOKENS,
                messages=[{"role": "system", "content": system}, {"role": "user", "content": prompt}],
                response_format=schema,
                **self._effort_kwargs(),
            )
        except (openai.OpenAIError, pydantic.ValidationError) as e:
            raise LLMError('OpenAI structured call failed. Ask an administrator to review provider diagnostics.') from e
        _note_usage(self.model, response)
        message = response.choices[0].message
        if message.refusal or message.parsed is None:
            raise LLMError('No structured output was returned.')
        return message.parsed
