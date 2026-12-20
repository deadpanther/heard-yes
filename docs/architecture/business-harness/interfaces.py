"""PROPOSED CONTRACTS ONLY. Not imported by the application; no engine is implemented.

Illustrative domain-facing signatures. Boundary adapters parse HTTP/JSON into validated records;
the eventual implementation still validates scoped references and current authority. Python
constructors, annotations and frozen dataclasses are not a sandbox or an authorization mechanism.
All explicit methods intentionally raise NotImplementedError.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal, NewType, Protocol

BusinessId = NewType('BusinessId', str)
ReleaseId = NewType('ReleaseId', str)
Digest = NewType('Digest', str)
SchemaId = NewType('SchemaId', str)       # registered namespaced ID, not a closed domain enum
CapabilityId = NewType('CapabilityId', str)
RecipeId = NewType('RecipeId', str)
EventTypeId = NewType('EventTypeId', str)
ProofRef = NewType('ProofRef', str)       # host-issued and scoped; never a persisted bearer token
ReviewId = NewType('ReviewId', str)
ReportId = NewType('ReportId', str)
Scalar = str | int | bool | None         # decimal/currency use registered canonical unit types
Channel = Literal['chat', 'phone', 'staff', 'background']


@dataclass(frozen=True)
class FieldValue:
    name: str
    value: Scalar | Record | tuple[Record, ...]


@dataclass(frozen=True)
class Record:
    schema: SchemaId
    fields: tuple[FieldValue, ...]


@dataclass(frozen=True)
class ActorRef:
    business: BusinessId
    id: str


@dataclass(frozen=True)
class Anonymous:
    session_ref: str                    # host creates the scoped anonymous session identity


@dataclass(frozen=True)
class VerifiedParty:
    actor: ActorRef
    party_ref: str
    proof: ProofRef                     # current assurance/expiry and subject access are checked


@dataclass(frozen=True)
class Staff:
    actor: ActorRef
    proof: ProofRef                     # resolve CURRENT enrollment; no supplied Role claim


@dataclass(frozen=True)
class Delegated:
    initiator: ActorRef
    delegation: ProofRef                # revocable, action-bound, expiring; not an old login token


Identity = Anonymous | VerifiedParty | Staff | Delegated


@dataclass(frozen=True)
class RunContext:
    business: BusinessId
    release: ReleaseId
    identity: Identity
    run_ref: str
    channel: Channel
    correlation_ref: str
    # No secrets, clients, cached grants or mutable global plan. Runtime owns those privately.


@dataclass(frozen=True)
class CodeLock:
    runtime_image_digest: Digest        # complete old-code wrappers, not only a wrapper module
    capability_catalog_digest: Digest
    schema_graph_digest: Digest
    artifact_digests: tuple[Digest, ...] # exact verified installed artifacts, no version-only proof


@dataclass(frozen=True)
class BindingIdentity:
    business: BusinessId
    provider_principal: str
    source_ref: str
    environment: Literal['synthetic', 'sandbox', 'production']
    semantic_config_digest: Digest
    implementation_digest: Digest
    attestation: ProofRef
    # PRIVATE operator plane. Secret refs/values stay in the private binding resolver.


@dataclass(frozen=True)
class ReleaseRef:
    business: BusinessId
    id: ReleaseId
    pack_digest: Digest
    semantic_digest: Digest
    code: CodeLock
    # Immutable bytes; publication, deployment and revocation have separate live records.


@dataclass(frozen=True)
class Diagnostic:
    path: str
    code: str
    severity: Literal['error', 'warning']
    message: str


@dataclass(frozen=True)
class Review:
    id: ReviewId
    business: BusinessId
    source_revision: int
    review_digest: Digest
    diagnostics: tuple[Diagnostic, ...]
    proposed_release: ReleaseRef | None
    # Contains derived form/tool/prompt previews and semantic diff projections privately.


@dataclass(frozen=True)
class ScenarioReport:
    id: ReportId
    review_digest: Digest
    result: Literal['passed', 'failed', 'not_run']
    evidence_digest: Digest
    synthetic_only: Literal[True] = True


class Studio:
    def compile(self, source: Path, owner: Staff) -> Review:
        """Strict parsing, trusted catalog resolution, floor checks, lock and all projections.

        Input may narrow installed schemas/privacy; unknown IDs or executable content fail.
        Effect relevance is derived from dataflow and mandatory policy, never authored as a flag.
        """
        raise NotImplementedError

    def rehearse(self, review: ReviewId, owner: Staff) -> ScenarioReport:
        """Synthetic identities/fake ports only; no production bindings or provider credentials."""
        raise NotImplementedError

    def publish(self, review: ReviewId, report: ReportId, owner: Staff, *,
                expected_draft_revision: int) -> ReleaseRef:
        """Authorize fresh publication; report and approval bind the same immutable review.

        Creates an eligible artifact, not a running deployment or a new permission grant.
        """
        raise NotImplementedError


class Deployment:
    def activate(self, release: ReleaseRef, operator: Staff, *,
                 expected_current: ReleaseId | None) -> str:
        """CAS desired release, quiesce/drain/restart/attest; only one runtime per business.

        Refuse unpublished/revoked releases or mismatched image/catalog/bindings. No hot code load.
        Actual active state is reported only after startup attestation; failed activation is visible.
        """
        raise NotImplementedError


@dataclass(frozen=True)
class Command:
    id: str                             # deduplication key; same ID/different content is a conflict
    expected_run_revision: int
    event_type: EventTypeId              # registered event; not a core literal for quote/findings
    value: Record
    proof: ProofRef | None               # host binds later confirmation/decision to the action


@dataclass(frozen=True)
class WorkResult:
    run_ref: str
    revision: int
    state: Literal['collecting', 'waiting_identity', 'waiting_confirmation', 'waiting_staff',
                   'waiting_approval', 'completed', 'refused', 'failed', 'handoff',
                   'uncertain', 'blocked_incompatible']
    evidence: tuple[ProofRef, ...]
    public_summary: str                  # must reflect receipt level, not overclaim fulfillment


class Runtime:
    @classmethod
    def open(cls, business: BusinessId, attested_boot: ProofRef) -> Runtime:
        """Private dependencies: current image/catalog, release store, policy and bindings.

        Load active and retained DATA plans only when compatible with this actual runtime.
        Never install code or infer historical executors from current package names.
        """
        raise NotImplementedError

    def start(self, entry: Identity, channel: Channel) -> RunContext:
        """Allow anonymous/public steps; block protected actions until their required proof exists."""
        raise NotImplementedError

    def identify(self, ctx: RunContext, proof: ProofRef) -> RunContext:
        """Return a new immutable context after host identity/relationship verification."""
        raise NotImplementedError

    def respond(self, ctx: RunContext, utterance: str) -> WorkResult:
        """Triage, tools and verifier receive ctx explicitly, including model worker threads."""
        raise NotImplementedError

    def apply(self, ctx: RunContext, command: Command) -> WorkResult:
        """One deep transition boundary: scope/current policy, exact prepared snapshot,
        proof/approval, CAS claim, external I/O, verify, record. No public Proceed(effect) API.
        Invalid/stale/missing proof refuses; unknown writes become uncertain, never auto-replayed.
        """
        raise NotImplementedError

    def open_work(self, entry: Staff, run_ref: str) -> RunContext:
        """Fresh staff context on the original release; do not mutate the caller identity."""
        raise NotImplementedError

    def resume(self, job_ref: str) -> RunContext:
        """Rehydrate pin and action-bound delegation; recheck current rights and expiry.
        Expired interactive evidence requires re-authentication, not frozen authority.
        """
        raise NotImplementedError


# Future capability SDK 0.x. Executable extensions are operator-reviewed trusted Python code.
# Host policies/classification and exact artifact verification are outside owner-authored data.
class ReadBlock(Protocol):
    def read(self, ctx: RunContext, inputs: Record) -> Record:
        raise NotImplementedError


class ComputeBlock(Protocol):
    def compute(self, inputs: Record) -> Record:
        """Pure deterministic computation; cannot grant consent, approval or identity."""
        raise NotImplementedError


class ActionBlock(Protocol):
    def prepare(self, ctx: RunContext, inputs: Record) -> Record:
        """Proposal only; host stamps resolved action/source/binding digest and required protocol."""
        raise NotImplementedError

    def execute(self, ctx: RunContext, prepared_ref: str, host_claim: ProofRef) -> Record:
        """Called only by the host with a live ledger-backed one-use claim; private binding lookup."""
        raise NotImplementedError

    def verify(self, ctx: RunContext, receipt: Record) -> Record:
        """No resend. Preserve sandboxed/accepted/delivered and domain outcome distinctions."""
        raise NotImplementedError


@dataclass(frozen=True)
class CapabilityDescriptor:
    id: CapabilityId
    input_schema: SchemaId
    output_schema: SchemaId
    effect: Literal['read', 'compute', 'internal_record', 'booking', 'communication', 'clinical']
    authority_floor: str                 # host-reviewed reference, never a grant from pack data
    allowed_protocols: tuple[str, ...]
    artifact_digest: Digest


@dataclass(frozen=True)
class ReviewedExtension:
    descriptor: CapabilityDescriptor
    implementation: ReadBlock | ComputeBlock | ActionBlock
    conformance_scenarios: tuple[str, ...]


class BlockCatalog:
    @classmethod
    def install_at_startup(cls, extensions: tuple[ReviewedExtension, ...], operator: Staff,
                           installation_attestation: ProofRef) -> BlockCatalog:
        """Operator-reviewed code only; verify artifacts, schemas and protected classifications.
        Data definitions/model tools cannot call this. No hot loading or sandbox claim.
        """
        raise NotImplementedError
