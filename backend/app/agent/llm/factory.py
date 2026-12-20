"""Model factory: build a ChatModel from a "provider:model" spec, e.g.
"anthropic:claude-opus-5-5" or "openai:gpt-5". A bare "claude-*" / "gpt-*" / "o*" name
infers the provider.
"""

from app.agent.llm.anthropic_model import AnthropicChatModel
from app.agent.llm.base import ChatModel
from app.agent.llm.demo_model import DemoChatModel
from app.agent.llm.openai_model import OpenAIChatModel
from typing import TYPE_CHECKING

from app.core.config import Settings, settings

if TYPE_CHECKING:
    from app.agent.configuration import AgentProfile

PROVIDERS: dict[str, type[ChatModel]] = {
    "anthropic": AnthropicChatModel,
    "openai": OpenAIChatModel,
    "demo": DemoChatModel,  # AGENT_MODEL=demo: rule-based replies, no provider key (never in production)
}
_INFER = {"claude": "anthropic", "gpt": "openai", "o1": "openai", "o3": "openai", "o4": "openai", "demo": "demo"}


def parse_spec(spec: str) -> tuple[str, str]:
    spec = spec.strip()
    if ":" in spec:
        provider, model = (part.strip() for part in spec.split(":", 1))
    else:
        model = spec
        provider = next((p for prefix, p in _INFER.items() if spec.startswith(prefix)), "")
    if provider not in PROVIDERS or not model:
        raise ValueError(f"Bad model spec '{spec}'. Use 'provider:model' with provider in {list(PROVIDERS)}.")
    return provider, model


def create_chat_model(spec: str) -> ChatModel:
    provider, model = parse_spec(spec)
    return PROVIDERS[provider](model)


def model_override(agent_name: str, *, config: Settings = settings) -> str | None:
    """Server-owned role routing, shared by capture and the admin provenance display."""
    return config.agent_role_models.get(agent_name) or {
        "supervisor": config.supervisor_model,
        "scheduling": config.scheduling_model,
        "triage": config.triage_model,
    }.get(agent_name)


def spec_for_agent(agent_name: str, *, config: Settings = settings, default_model: str | None = None) -> str:
    return model_override(agent_name, config=config) or default_model or config.agent_model


def model_for_agent(agent_name: str, profile: 'AgentProfile | None' = None) -> ChatModel:
    if profile is None:
        return create_chat_model(spec_for_agent(agent_name))
    for model in profile.models:
        if model.role == agent_name:
            return create_chat_model(model.spec)
    raise ValueError('Unknown conversation model role.')
