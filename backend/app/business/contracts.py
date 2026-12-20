"""Phase-one data contracts. Importing these does not load application settings or plugins."""
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt
from app.profile_ids import ProfileId

Id = Annotated[str, Field(min_length=1, max_length=100, pattern=r'^[a-z][a-z0-9_.-]*$')]
Digest = Annotated[str, Field(pattern=r'^sha256:[0-9a-f]{64}$')]
ActorRole = Literal['caller', 'operator', 'nurse', 'clinician', 'admin', 'auditor']


class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True)


class FieldRestriction(Strict):
    field: Id
    required: StrictBool | None = None
    privacy: Literal['private', 'sensitive'] | None = None
    max_length: StrictInt | None = Field(None, ge=1, le=100000)
    minimum: StrictInt | None = None
    maximum: StrictInt | None = None


class Form(Strict):
    id: Id
    schema_ref: Id
    restrictions: tuple[FieldRestriction, ...] = Field(default=(), max_length=50)


class BindingSlot(Strict):
    id: Id
    business_id: Id
    contract: Id


class Restriction(Strict):
    capability: Id
    allowed_actor_roles: tuple[ActorRole, ...] = Field(min_length=1, max_length=6)


class Collect(Strict):
    id: Id
    kind: Literal['collect']
    form: Id


class Action(Strict):
    id: Id
    kind: Literal['action']
    capability: Id
    protocol: Id
    form: Id
    binding_slot: Id | None = None


class Terminal(Strict):
    id: Id
    kind: Literal['terminal']
    outcome: Literal['completed', 'refused', 'handoff']


Node = Annotated[Collect | Action | Terminal, Field(discriminator='kind')]


class Edge(Strict):
    source: Id
    target: Id
    on: Literal['valid', 'authorized', 'declined', 'failed']


class Recipe(Strict):
    id: Id
    audience: Literal['caller', 'staff']
    entry: Id
    nodes: tuple[Node, ...] = Field(min_length=1, max_length=16)
    edges: tuple[Edge, ...] = Field(max_length=48)
    max_collect_reasks: StrictInt = Field(3, ge=1, le=3)


class Pack(Strict):
    format: Literal['business-pack.offline/1']
    business_id: Id
    profile: ProfileId
    catalog_digest: Digest
    forms: tuple[Form, ...] = Field(default=(), max_length=50)
    recipes: tuple[Recipe, ...] = Field(default=(), max_length=50)
    binding_slots: tuple[BindingSlot, ...] = Field(default=(), max_length=30)
    restrictions: tuple[Restriction, ...] = Field(default=(), max_length=50)
