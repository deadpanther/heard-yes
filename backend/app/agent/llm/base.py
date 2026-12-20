"""Provider-neutral chat model interface.

Agents keep history as these neutral messages; each provider adapter converts them to its
own wire format. AssistantMessage.raw keeps the provider's original content so blocks that
must be echoed unchanged (e.g. Anthropic thinking blocks) survive the round trip.
"""

import threading
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Literal, TypeVar

from pydantic import BaseModel


class LLMError(Exception):
    """A provider call failed (network, auth, rate limit, bad request)."""


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    input: Any  # parsed JSON args; raw string if the model sent invalid JSON


@dataclass(frozen=True)
class ToolResult:
    tool_call_id: str
    content: str
    is_error: bool = False


@dataclass(frozen=True)
class UserMessage:
    text: str


@dataclass(frozen=True)
class SystemNote:
    """Operator note injected mid-conversation (time, handoff info). Never caller text."""

    text: str


@dataclass(frozen=True)
class AssistantMessage:
    text: str
    tool_calls: tuple[ToolCall, ...] = ()
    provider: str | None = None
    raw: Any = None  # provider-native content, reused when sent back to the same provider


@dataclass(frozen=True)
class ToolResults:
    results: tuple[ToolResult, ...]


Message = UserMessage | SystemNote | AssistantMessage | ToolResults
StopReason = Literal["end_turn", "tool_use", "max_tokens", "refusal"]


@dataclass(frozen=True)
class Completion:
    message: AssistantMessage
    stop_reason: StopReason


@dataclass(frozen=True)
class Usage:
    """Billed tokens of one provider call, for cost reporting. input_tokens excludes prompt-cache
    reads and writes, which providers bill at their own rates."""

    model: str
    input_tokens: int
    output_tokens: int
    cached_input_tokens: int = 0
    cache_write_tokens: int = 0


_usage = threading.local()


def note_usage(usage: Usage) -> None:
    """Adapters call this after each successful call; it holds the usage for the calling thread."""
    _usage.last = usage


def take_usage() -> Usage | None:
    """The usage of the last call made on this thread, once. Read by the eval runner's counting
    wrapper (same thread as the call), so complete() and structured() keep their return types."""
    usage, _usage.last = getattr(_usage, "last", None), None
    return usage


SchemaT = TypeVar("SchemaT", bound=BaseModel)


class ChatModel(ABC):
    provider: str

    def __init__(self, model: str):
        self.model = model

    @abstractmethod
    def complete(self, system: str, tools: list[dict], messages: list[Message]) -> Completion:
        """One model call. tools use {name, description, input_schema}. Raises LLMError."""

    @abstractmethod
    def structured(self, system: str, prompt: str, schema: type[SchemaT]) -> SchemaT:
        """One call constrained to `schema` (no tools). Raises LLMError on failure or refusal."""
