"""Scripted model ports for the rehearsal: the real runtime calls them through the ChatModel interface.

Each caller turn is planned in advance: an optional triage result and the agent steps it expects.
A step reads the tool results the real tools returned (it reacts, like a model would), so slots and
appointment IDs come from the application, never from the script. An unplanned call fails as a
provider error would, and `assert_consumed` turns an unexpected route into a failed gate.
"""
import json
from collections import deque
from collections.abc import Callable
from threading import Lock

from pydantic import BaseModel

from app.agent.llm.base import (
    AssistantMessage, ChatModel, Completion, LLMError, Message, ToolCall, ToolResults,
)

PROVIDER = 'pilot-scripted'
Step = Callable[[list[Message]], AssistantMessage]


def say(text: str) -> AssistantMessage:
    return AssistantMessage(text=text, provider=PROVIDER)


def call(*calls: tuple[str, dict]) -> AssistantMessage:
    return AssistantMessage(text='', provider=PROVIDER, tool_calls=tuple(
        ToolCall(id=f'pilot-{index}-{name}', name=name, input=arguments) for index, (name, arguments) in enumerate(calls)))


def tool_result(messages: list[Message], name: str) -> dict:
    """The parsed result of the named tool in the latest tool round. Raises if it failed."""
    last = messages[-1] if messages else None
    if not isinstance(last, ToolResults):
        raise LLMError('No tool results to read.')
    for result in last.results:
        if result.tool_call_id.endswith('-' + name):
            if result.is_error:
                raise LLMError(f'The {name} tool failed.')
            return json.loads(result.content)
    raise LLMError(f'No {name} result.')


class PilotScript:
    """Per-turn plans shared by every scripted model of every runtime instance in one rehearsal."""

    def __init__(self):
        self._lock = Lock()
        self._triage: deque[BaseModel] = deque()
        self._steps: dict[str, deque[Step]] = {}
        self.calls: dict[str, int] = {}

    def plan(self, *, triage: BaseModel | None = None, **steps: list[Step]) -> None:
        with self._lock:
            self._triage = deque([triage] if triage else [])
            self._steps = {agent: deque(planned) for agent, planned in steps.items()}

    def assert_consumed(self) -> None:
        with self._lock:
            left = [agent for agent, planned in self._steps.items() if planned]
            if self._triage or left:
                raise AssertionError('The runtime did not take the planned route (unused scripted '
                                     f'{"triage" if self._triage else "steps"}).')

    def model(self, agent: str) -> ChatModel:
        return _ScriptedModel(self, agent)

    def _next(self, agent: str) -> Step | BaseModel:
        with self._lock:
            self.calls[agent] = self.calls.get(agent, 0) + 1
            planned = self._triage if agent == 'triage' else self._steps.get(agent)
            if not planned:
                raise LLMError(f'No scripted {agent} call was planned.')
            return planned.popleft()


class _ScriptedModel(ChatModel):
    provider = PROVIDER

    def __init__(self, script: PilotScript, agent: str):
        super().__init__(f'scripted-{agent}')
        self.script, self.agent = script, agent

    def complete(self, system: str, tools: list[dict], messages: list[Message]) -> Completion:
        message = self.script._next(self.agent)(messages)
        return Completion(message, 'tool_use' if message.tool_calls else 'end_turn')

    def structured(self, system: str, prompt: str, schema: type[BaseModel]) -> BaseModel:
        result = self.script._next('triage')
        if not isinstance(result, schema):
            raise LLMError('Scripted triage has the wrong schema.')
        return result
