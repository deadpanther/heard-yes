from functools import lru_cache
from typing import Any

import pydantic

import anthropic

from app.agent.llm.base import (
    AssistantMessage, ChatModel, SchemaT, Completion, LLMError, Message, SystemNote, ToolCall,
    ToolResults, Usage, UserMessage, note_usage,
)
from app.core.config import settings
from app.agent.provider_observations import observed

MAX_TOKENS = 16000
FALLBACK_BETA = "server-side-fallback-2026-07-01"
# Models that accept server-side refusal fallbacks (fallbacks="default").
FALLBACK_MODELS = {"claude-fable-5-1", "claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5"}
_STOP = {"end_turn": "end_turn", "tool_use": "tool_use", "max_tokens": "max_tokens", "refusal": "refusal"}


def _note_usage(model: str, response: Any) -> None:
    u = getattr(response, "usage", None)
    if u is not None:  # the served model, which a server-side fallback may change
        note_usage(Usage(getattr(response, "model", None) or model, u.input_tokens or 0, u.output_tokens or 0,
                         getattr(u, "cache_read_input_tokens", 0) or 0, getattr(u, "cache_creation_input_tokens", 0) or 0))


@lru_cache
def _default_client() -> anthropic.Anthropic:
    key = settings.anthropic_api_key
    return anthropic.Anthropic(api_key=key.get_secret_value() if key else None)


class AnthropicChatModel(ChatModel):
    """Claude via the Messages API. SystemNote -> mid-conversation system message
    (supported on current Claude models, e.g. Opus 5.5, Sonnet 5.5, Haiku 5.5)."""

    provider = "anthropic"

    def __init__(self, model: str, client: Any = None, effort: str | None = None):
        super().__init__(model)
        self._client = client
        self.effort = effort or settings.agent_effort

    def _to_wire(self, m: Message) -> dict:
        match m:
            case UserMessage(text):
                return {"role": "user", "content": text}
            case SystemNote(text):
                return {"role": "system", "content": text}
            case AssistantMessage() if m.provider == self.provider and m.raw is not None:
                return {"role": "assistant", "content": m.raw}
            case AssistantMessage():
                blocks = [{"type": "text", "text": m.text}] if m.text else []
                blocks += [{"type": "tool_use", "id": c.id, "name": c.name, "input": c.input}
                           for c in m.tool_calls]
                return {"role": "assistant", "content": blocks}
            case ToolResults(results):
                return {"role": "user", "content": [
                    {"type": "tool_result", "tool_use_id": r.tool_call_id, "content": r.content,
                     "is_error": r.is_error} for r in results
                ]}
        raise TypeError(f"Unknown message type {type(m)}")

    @observed('anthropic', 'complete')
    def complete(self, system: str, tools: list[dict], messages: list[Message]) -> Completion:
        kwargs: dict[str, Any] = {}
        if self.model in FALLBACK_MODELS:
            kwargs = {"betas": [FALLBACK_BETA], "fallbacks": "default"}
        try:
            response = (self._client or _default_client()).beta.messages.create(
                model=self.model,
                max_tokens=MAX_TOKENS,
                system=system,
                tools=tools,
                messages=[self._to_wire(m) for m in messages],
                output_config={"effort": self.effort},
                cache_control={"type": "ephemeral"},
                **kwargs,
            )
        except anthropic.AnthropicError as e:
            raise LLMError('Anthropic call failed. Ask an administrator to review provider diagnostics.') from e
        except TypeError as e:  # raised by the SDK when no credentials can be resolved
            raise LLMError('Anthropic client settings are invalid. Ask an administrator to review provider diagnostics.') from e

        _note_usage(self.model, response)
        text = " ".join(b.text for b in response.content if b.type == "text" and b.text.strip())
        calls = tuple(ToolCall(b.id, b.name, b.input) for b in response.content if b.type == "tool_use")
        message = AssistantMessage(text, calls, self.provider, raw=response.content)
        return Completion(message, _STOP.get(response.stop_reason, "end_turn"))

    @observed('anthropic', 'structured')
    def structured(self, system: str, prompt: str, schema: type[SchemaT]) -> SchemaT:
        try:
            # Triage's call: one try within its deadline, so a stalled call frees its thread (SDK
            # default: 600 s and 2 retries).
            client = (self._client or _default_client()).with_options(
                timeout=settings.triage_timeout_seconds, max_retries=0)
            response = client.messages.parse(
                model=self.model,
                max_tokens=MAX_TOKENS,
                system=system,
                messages=[{"role": "user", "content": prompt}],
                output_format=schema,
                output_config={"effort": self.effort},
            )
        except (anthropic.AnthropicError, pydantic.ValidationError) as e:
            raise LLMError('Anthropic structured call failed. Ask an administrator to review provider diagnostics.') from e
        except TypeError as e:
            raise LLMError('Anthropic client settings are invalid. Ask an administrator to review provider diagnostics.') from e
        _note_usage(self.model, response)
        if response.stop_reason == "refusal" or response.parsed_output is None:
            raise LLMError('No structured output was returned.')
        return response.parsed_output
