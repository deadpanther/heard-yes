"""Selected design sketch, never imported by the app. Behavior is intentionally unimplemented."""
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.agent.llm.base import ChatModel
    from app.workflows.models import Actor


@dataclass(frozen=True)
class AgentTuning:
    greeting: str | None
    agent_model: str
    cartesia_voice_id: str
    voice_idle_timeout_seconds: float
    voice_filler: bool
    turn_end_grace_ms: int
    turn_end_grace_connector_ms: int
    deepgram_eot_threshold: float | None
    deepgram_eot_timeout_ms: int | None


@dataclass(frozen=True)
class RoleModel:
    role: str
    spec: str


@dataclass(frozen=True)
class AgentProfile:
    revision: int
    configuration: AgentTuning
    models: tuple[RoleModel, ...]


class AgentConfigStore:
    def view(self, actor: 'Actor') -> dict:
        raise NotImplementedError

    def save(self, actor: 'Actor', *, base_revision: int, configuration: AgentTuning) -> dict:
        raise NotImplementedError

    def capture(self) -> AgentProfile:
        raise NotImplementedError


def environment_profile() -> AgentProfile:
    raise NotImplementedError


def model_for_agent(name: str, profile: AgentProfile | None = None) -> 'ChatModel':
    raise NotImplementedError
