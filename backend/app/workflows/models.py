"""Domain records shared by workflow storage, policy, integrations, and API boundaries."""
from typing import Annotated, Literal
from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator
from voice_connector_sdk import CommunicationPayload

Role = Literal['caller', 'operator', 'nurse', 'clinician', 'admin', 'auditor']
TaskKind = Literal['intake', 'communication', 'refill', 'records', 'referral', 'billing', 'documentation', 'waitlist',
                   'medication_review', 'results', 'monitoring', 'knowledge', 'quality']
TaskStatus = Literal['submitted', 'in_review', 'approved', 'rejected', 'running', 'completed', 'failed', 'uncertain', 'cancelled']
Text = Annotated[str, Field(min_length=1, max_length=4000)]
Short = Annotated[str, Field(min_length=1, max_length=200)]

class StrictModel(BaseModel):
    model_config = ConfigDict(extra='forbid')

class Actor(StrictModel):
    id: str
    clinic_id: str = 'default'
    role: Role
    session_id: str | None = None
    patient_id: str | None = None

class IntakePayload(StrictModel):
    reason: Text
    answers: dict[Short, Text] = Field(default_factory=dict, max_length=30)
    language: Short | None = None
    accessibility: Text | None = None

class RefillPayload(StrictModel):
    medication: Short
    pharmacy: Short
    remaining_supply: Short | None = None
    concerns: Text | None = None

class RecordsPayload(StrictModel):
    request: Text
    record_types: list[Short] = Field(default_factory=list, max_length=20)

class ReferralPayload(StrictModel):
    specialty: Short
    reason: Text
    destination: Short | None = None

class BillingPayload(StrictModel):
    question: Text
    insurance_plan: Short | None = None
    claim_reference: Short | None = None

class DocumentationPayload(StrictModel):
    encounter_reference: Short
    draft: Text
    sources: list[Short] = Field(default_factory=list, max_length=30)

class MedicationSourceReview(StrictModel):
    source_reference: str = Field(min_length=1, max_length=300)
    disposition: Literal['taking_as_listed', 'reports_not_taking', 'needs_clarification']
    patient_report: Text | None = None

class MedicationReconciliation(StrictModel):
    snapshot_id: str = Field(pattern=r'^MDS-[a-f0-9]{32}$')
    reviews: list[MedicationSourceReview] = Field(default_factory=list, max_length=100)
    reported_additions: list[Short] = Field(default_factory=list, max_length=50)
    allergies_reviewed: bool = False
    note: Text | None = None

class MedicationReviewPayload(StrictModel):
    request: Text
    medication: Short | None = None
    current_medications: list[Short] = Field(default_factory=list, max_length=50)
    reported_allergies: list[Short] = Field(default_factory=list, max_length=50)
    draft: Text | None = None
    sources: list[Short] = Field(default_factory=list, max_length=30)
    missing_information: list[Short] = Field(default_factory=list, max_length=30)
    reconciliation: MedicationReconciliation | None = None

class ResultsPayload(StrictModel):
    request: Text
    result_reference: Short | None = None
    clinician_explanation: Text | None = None

class MonitoringPayload(StrictModel):
    measurement: Short
    value: Short
    recorded_at: Short | None = None
    care_plan_reference: Short | None = None
    reported_symptoms: Text | None = None

class KnowledgePayload(StrictModel):
    question: Text
    source_references: list[Short] = Field(default_factory=list, max_length=30)

WAITLIST_MAX_DAYS = 60


class WaitlistPayload(StrictModel):
    """An earlier-opening request. Code resolves the provider and sets consent; the window is bounded."""
    provider_id: Short = Field(description='doc_id from search results; defaults to the provider discussed')
    provider_name: Short
    earliest_date: date = Field(description='YYYY-MM-DD, today or later; defaults to the dates the caller gave')
    latest_date: date = Field(description='YYYY-MM-DD, at most 60 days after earliest_date')
    preferred_days: list[Literal['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun']] = Field(default_factory=list, max_length=7)
    time_of_day: Literal['morning', 'afternoon', 'evening'] | None = None
    consent: bool = False  # texts to the number on file about openings; set by code at confirmation
    # The patient's next appointment with this provider when they joined (code-set): only earlier
    # openings are offered, and holding an earlier one closes the entry.
    current_start: datetime | None = None

    @model_validator(mode='after')
    def _window(self):
        if self.latest_date < self.earliest_date:
            raise ValueError('latest_date must be on or after earliest_date')
        if (self.latest_date - self.earliest_date).days > WAITLIST_MAX_DAYS:
            raise ValueError(f'A waitlist window is at most {WAITLIST_MAX_DAYS} days')
        return self


class QualityPayload(StrictModel):
    concern: Text
    workflow_reference: Short | None = None

PAYLOAD_MODELS: dict[str, type[BaseModel]] = {
    'intake': IntakePayload, 'communication': CommunicationPayload, 'refill': RefillPayload,
    'records': RecordsPayload, 'referral': ReferralPayload, 'billing': BillingPayload,
    'documentation': DocumentationPayload, 'medication_review': MedicationReviewPayload,
    'results': ResultsPayload, 'monitoring': MonitoringPayload, 'knowledge': KnowledgePayload, 'quality': QualityPayload,
    'waitlist': WaitlistPayload,
}
CLINICAL_KINDS = frozenset({'refill', 'documentation', 'medication_review', 'results', 'monitoring'})

class Approval(StrictModel):
    actor_id: str
    role: Role
    revision: int
    content_hash: str
    decided_at: str
    note: str = ''

class Task(StrictModel):
    id: str
    clinic_id: str
    session_id: str | None = Field(default=None, exclude=True)
    patient_id: str | None = None
    kind: TaskKind
    title: str
    payload: dict[str, JsonValue]
    status: TaskStatus
    revision: int
    content_hash: str
    assigned_to: str | None = None
    created_by: str
    created_at: str
    updated_at: str
    approval: Approval | None = None
    receipt: dict[str, JsonValue] | None = None

class Event(StrictModel):
    id: int
    task_id: str
    actor_id: str
    action: str
    revision: int
    created_at: str
    note: str = ''

class TaskDetail(Task):
    events: list[Event] = Field(default_factory=list)

class WorkflowError(Exception):
    def __init__(self, message: str, status_code: int = 409):
        super().__init__(message)
        self.status_code = status_code
