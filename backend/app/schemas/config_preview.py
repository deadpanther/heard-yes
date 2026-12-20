from typing import Literal

from pydantic import BaseModel


class PreviewLine(BaseModel):
    speaker: str
    text: str


class PreviewScenario(BaseModel):
    id: Literal['public_information', 'opening', 'staff_handoff']
    label: str
    status: Literal['passed', 'needs_attention']
    summary: str
    action: str
    transcript: list[PreviewLine]
    tools: list[str]


class ConfigurationPreview(BaseModel):
    mode: Literal['scripted_synthetic'] = 'scripted_synthetic'
    base_revision: int
    checked_at: str
    greeting: str
    scenarios: list[PreviewScenario]
    warnings: list[str]
    limitations: str
