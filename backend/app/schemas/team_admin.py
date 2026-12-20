"""Explicit projections: private identity-store columns never cross the API boundary."""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

StaffRole = Literal['operator', 'nurse', 'clinician', 'admin', 'auditor']


class TeamInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


class EnrollStaff(TeamInput):
    staff_id: str = Field(min_length=1, max_length=80, pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]*$')
    role: StaffRole


class ChangeMember(TeamInput):
    # Existing CLI identities may contain spaces; the target stays in the JSON body.
    staff_id: str = Field(min_length=1, max_length=200)
    revision: int = Field(ge=1)


class TeamMember(BaseModel):
    id: str
    role: StaffRole
    active: bool
    auth_method: Literal['local_token', 'oidc']
    revision: int
    created_at: str


class IdentityEvent(BaseModel):
    id: int
    staff_id: str
    actor_id: str | None
    action: Literal['created', 'revoked', 'token_rotated']
    created_at: str


class TeamView(BaseModel):
    clinic_id: str
    actor_id: str
    allowed_roles: list[StaffRole]
    members: list[TeamMember]
    history: list[IdentityEvent]
    history_limit: int


class MemberChange(BaseModel):
    member: TeamMember
    event: IdentityEvent


class IssuedAccess(MemberChange):
    issued_token: str = Field(repr=False)
