"""Safe operator evidence, deliberately excluding arbitrary provider text and identifiers."""
from typing import Literal

from pydantic import BaseModel, ConfigDict

from app.agent.provider_observations import Operation, Outcome, Provider


class DiagnosticCheck(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str
    label: str
    status: Literal['configured', 'missing_settings', 'disabled', 'scripted', 'invalid']
    evidence: Literal['configuration_only'] = 'configuration_only'
    action: str


class ModelObservation(BaseModel):
    provider: Provider
    operation: Operation
    outcome: Outcome
    observed_at: str
    matches_current_model: bool


class DiagnosticsView(BaseModel):
    checked_at: str
    revision: int
    scope: Literal['process_local', 'stored'] = 'process_local'
    process_started_at: str
    observation_limit: int = 100
    checks: list[DiagnosticCheck]
    observations: list[ModelObservation]
    limitations: str
