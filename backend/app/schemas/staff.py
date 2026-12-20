from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class TicketSearch(BaseModel):
    model_config = ConfigDict(extra='forbid')
    status: Literal['open', 'resolved', 'all'] = 'open'
    urgency: Literal['all', 'priority', 'emergency', 'urgent', 'routine'] = 'all'
    ownership: Literal['all', 'unacknowledged', 'acknowledged', 'assigned', 'unassigned'] = 'all'
    query: str = Field(default='', max_length=200, strict=True)
    page: int = Field(default=1, ge=1, le=1_000_000, strict=True)
    page_size: int = Field(default=25, ge=1, le=100, strict=True)

    @field_validator('query')
    @classmethod
    def safe_query(cls, value: str) -> str:
        if any(ord(character) < 32 and not character.isspace() for character in value):
            raise ValueError('Search cannot contain control characters.')
        return value.strip()


class TicketRevision(BaseModel):
    model_config = ConfigDict(extra='forbid')
    revision: int = Field(ge=1, le=2_147_483_647, strict=True)


class TicketHandover(TicketRevision):
    assignee_id: str = Field(min_length=1, max_length=200, strict=True)
    reason: str = Field(min_length=1, max_length=1000, strict=True)

    @field_validator('assignee_id', 'reason')
    @classmethod
    def meaningful(cls, value: str) -> str:
        if not value.strip() or any(ord(character) < 32 and not character.isspace() for character in value):
            raise ValueError('A value without control characters is required.')
        return value.strip()


class StaffTicket(BaseModel):
    ticket_id: str
    status: Literal["open", "resolved"]
    urgency: Literal["routine", "urgent", "emergency"]
    callback_eta: str
    reason: str
    caller: dict[str, str]  # details collected before the escalation (name, DOB, phone, request...)
    verified_patient_id: str | None
    requested_action: str | None  # read-back of the change the caller was making, for staff to finish
    created_at: str
    resolved_at: str | None
    acknowledged_at: str | None = None
    acknowledged_by: str | None = None
    revision: int = Field(ge=1)
    assigned_to: str | None = None
    assigned_at: str | None = None
    assigned_by: str | None = None


class TicketList(BaseModel):
    tickets: list[StaffTicket]


class TicketSearchResult(TicketList):
    total: int
    page: int
    page_size: int
    pages: int
    has_previous: bool
    has_next: bool


class StaffRosterMember(BaseModel):
    id: str
    role: Literal['operator', 'nurse', 'clinician', 'admin']


class QueueIdentity(StaffRosterMember):
    personal: bool


class StaffRoster(BaseModel):
    actor: QueueIdentity
    members: list[StaffRosterMember]


class TranscriptLine(BaseModel):
    speaker: str  # "caller", an agent name, or "system" (code-written text the caller heard)
    text: str


class StaffTicketDetail(StaffTicket):
    transcript: list[TranscriptLine]  # no session id: it is the caller's credential
