"""Typed per-session state, split by owner:

- ConversationState: owned by the runtime (transcript, routing, triage results, escalation).
- IdentityState:     owned by the identity module (what the caller claims vs. what is verified).
- SchedulingState:   owned by the SchedulingOrchestrator (request, doctor focus, the pending
                     action and its slot hold, the transaction ledger).
- PatientMemory:     owned by app.agent.memory (read-only view of the VERIFIED patient's
                     long-term memory; never persisted with the session).

SessionState only groups them. Components are handed to the code that owns them; everything
else reads them. app.agent.persistence saves the first three (transcript as append-only turns).
"""

from dataclasses import dataclass, field, replace
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.agent.registry import AgentName, Intent, SCHEDULING_INTENTS as SCHEDULING_INTENTS
from app.agent.configuration import AgentProfile
Urgency = Literal["routine", "urgent", "emergency"]
Weekday = Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
TimeOfDay = Literal["morning", "afternoon", "evening"]
Confirmation = Literal["yes", "no", "unclear", "not_applicable"]


class CallerDetails(BaseModel):
    """LLM-facing extraction model (update_caller_details tool input). Split by owner on write."""

    model_config = ConfigDict(extra="forbid")

    # Identity fields describe the PATIENT: the person the appointment or record is for (the
    # caller, or whoever they are calling for, e.g. their child).
    first_name: str | None = Field(None, description="Patient's first name (the person the visit is for)")
    last_name: str | None = Field(None, description="Patient's last name")
    dob: str | None = Field(None, description="Patient's date of birth as YYYY-MM-DD")
    phone: str | None = None
    intents: list[Intent] | None = Field(
        None, description="Every intent the caller has expressed; new ones are added to earlier ones")
    specialty: str | None = Field(None, description="e.g. Cardiology, Dermatology")
    doc_id: str | None = Field(None, description="Doctor ID like DOC-001, once identified")
    preferred_date: str | None = Field(None, description="YYYY-MM-DD")
    preferred_time: str | None = Field(None, description="e.g. 'morning', 'after 3pm', '10:30'")
    location: str | None = None
    reason: str | None = Field(None, description="Reason for the visit, in the caller's words")
    app_id: str | None = Field(None, description="Existing appointment ID being changed or cancelled")


# ---- conversation (owned by the runtime) ------------------------------------

@dataclass(frozen=True)
class Turn:
    speaker: str  # "caller", an AgentName, or "system" (code-written text the caller heard)
    text: str


@dataclass(frozen=True)
class Handoff:
    target: AgentName
    reason: str
    summary: str


@dataclass(frozen=True)
class TurnReceipt:
    message_digest: str
    reply: str | None = None
    verified_patient_id: str | None = None


@dataclass
class ConversationState:
    session_id: str
    active_agent: AgentName = "supervisor"
    transcript: list[Turn] = field(default_factory=list)
    turn_receipts: dict[str, TurnReceipt] = field(default_factory=dict)
    intents: list[str] = field(default_factory=list)
    turn_intents: list[str] = field(default_factory=list)  # latest message's intents (empty on a topic change)
    urgency: Urgency = "routine"
    confirmation: Confirmation = "not_applicable"  # caller's answer to the pending read-back, this turn
    pending_handoff: Handoff | None = None  # set by transfer tool, consumed by the runtime
    handoff_note: str | None = None  # delivered to the receiving agent on its next run
    escalation_ticket: str | None = None
    escalation_urgency: Urgency = "routine"  # of escalation_ticket; set only by HumanEscalationQueue.escalate
    # The number a phone call came from. Spoofable, so it is never an identity claim and never shown to
    # a model: staff tickets carry it as the callback number only.
    caller_id: str | None = None
    # A call we placed (the phone.call connector): the staff-approved purpose reaches the agent only once
    # the person who answered is verified as this patient.
    outbound_purpose: str | None = None
    outbound_patient_id: str | None = None

    @property
    def caller_turn(self) -> int:
        return sum(t.speaker == "caller" for t in self.transcript)

    def add_intents(self, intents: list[str]) -> None:
        self.intents = list(dict.fromkeys([*self.intents, *intents]))


# ---- identity (owned by app.agent.identity) -----------------------------------

@dataclass(frozen=True)
class Claims:
    """What the caller says about themselves. Never trusted for record access."""

    first_name: str | None = None
    last_name: str | None = None
    dob: str | None = None
    phone: str | None = None


@dataclass(frozen=True)
class CallerIdentity:
    """Name lookup result: who is probably calling. Not verification."""

    status: Literal["matched", "ambiguous", "not_found"]
    first_name: str
    last_name: str
    patient_id: str | None = None  # only when exactly one patient matches


@dataclass
class IdentityState:
    claims: Claims = field(default_factory=Claims)
    lookup: CallerIdentity | None = None
    verified_patient_id: str | None = None  # set only by identity.verify_patient
    failed_verifications: int = 0  # set only by identity.verify_patient; persisted; never reset
    last_failed_turn: int | None = None  # caller turn of failed_attempts
    failed_attempts: tuple[str, ...] = ()  # that turn's failed name+DOB tries; cleared by a success

    def claim(self, **fields: str | None) -> None:
        """Record caller-stated identity details. A changed name ("it's for my daughter")
        drops verification and the stale lookup, and the previous patient's date of birth."""
        given = {k: v for k, v in fields.items() if v}
        old = self.claims
        new = replace(old, **given)
        had_name = bool(old.first_name or old.last_name)
        renamed = ((new.first_name or "").lower(), (new.last_name or "").lower()) != (
            (old.first_name or "").lower(), (old.last_name or "").lower())
        if had_name and renamed:
            self.verified_patient_id = None
            self.lookup = None
        switched = any(getattr(old, k) and given.get(k, getattr(old, k)).lower() != getattr(old, k).lower()
                       for k in ("first_name", "last_name"))
        if switched and "dob" not in given:
            new = replace(new, dob=None)
        self.claims = new


# ---- scheduling (owned by SchedulingOrchestrator) -----------------------------

@dataclass(frozen=True)
class SchedulingRequest:
    """Working memory for the visit being scheduled. Filled every turn from triage (and from
    update_caller_details); the latest stated value wins, and None never erases, except that a
    newly stated time or date range replaces the old one whole (orchestrator.merge_request). Strings only."""

    specialty: str | None = None
    doc_id: str | None = None
    preferred_date: str | None = None
    preferred_time: str | None = None
    location: str | None = None
    reason: str | None = None
    app_id: str | None = None
    language: str | None = None
    preferred_days: str | None = None  # weekday codes, e.g. "tue, thu"
    time_of_day: str | None = None  # TimeOfDay
    earliest_time: str | None = None  # HH:MM
    latest_time: str | None = None  # HH:MM
    earliest_date: str | None = None  # YYYY-MM-DD, e.g. "next week" -> its Monday
    latest_date: str | None = None  # YYYY-MM-DD


@dataclass(frozen=True)
class DoctorRef:
    doc_id: str
    name: str
    specialty: str


ActionKind = Literal["book", "reschedule", "cancel"]


@dataclass(frozen=True)
class PendingAction:
    """A change prepared in one turn, executed only after the caller says yes in a later one."""

    kind: ActionKind
    doc_id: str
    doctor_name: str
    start_time: str  # ISO; for cancel, the appointment being cancelled
    end_time: str
    location: str
    created_turn: int
    read_back: str  # code-written sentence the caller must hear
    reason: str | None = None
    app_id: str | None = None  # existing appointment (reschedule/cancel)
    hold_id: str | None = None  # slot hold (book/reschedule)
    hold_expires_at: str | None = None
    patient_id: str | None = None  # verified patient at prepare time; confirm refuses another one
    specialty: str | None = None  # the doctor's, so a yes naming another change's specialty isn't this one's
    declined: bool = False  # the caller said no to its read-back: never confirmable, the next prepare replaces it
    slot_id: str | None = None
    original_start_time: str | None = None
    original_end_time: str | None = None
    # Last caller turn on which the caller was told the read_back word for word (None: the turn it was
    # prepared). A yes counts only on the very next turn: after an intervening exchange it may answer
    # something else ("Would you like a Spanish-speaking doctor instead?" -> "Yes").
    heard_turn: int | None = None
    original_location: str | None = None


@dataclass(frozen=True)
class Transaction:
    """A committed change, as the orchestrator believes it happened. The verifier re-reads
    the database and sets `verified`."""

    kind: ActionKind
    app_id: str  # appointment created (book/reschedule) or cancelled
    patient_id: str
    doc_id: str
    start_time: str
    location: str
    expected_status: Literal["scheduled", "cancelled"]
    turn: int
    confirmation: str  # code-written sentence describing the change
    old_app_id: str | None = None  # reschedule: the appointment that was cancelled
    verified: bool | None = None
    end_time: str | None = None


@dataclass
class SchedulingState:
    ehr_change_uncertain: bool = False  # a remote write may have succeeded; staff must reconcile it
    request: SchedulingRequest = field(default_factory=SchedulingRequest)
    discussed_doctors: dict[str, DoctorRef] = field(default_factory=dict)
    focus_doc_id: str | None = None
    pending: PendingAction | None = None  # the action read back to the caller, awaiting their yes
    queued: list[PendingAction] = field(default_factory=list)  # prepared too; read back one at a time
    ledger: list[Transaction] = field(default_factory=list)
    known_app_ids: set[str] = field(default_factory=set)  # IDs the caller was shown via tools
    listed: dict[str, tuple[str, str]] = field(default_factory=dict)  # list_appointments: app_id -> (start, doctor)
    known_times: set[str] = field(default_factory=set)  # HH:MM from tool results or the caller's words


# ---- patient memory (owned by app.agent.memory) ----------------------------------

@dataclass(frozen=True)
class PatientMemory:
    """What earlier calls left for a VERIFIED patient. Loaded only for
    IdentityState.verified_patient_id; the patient_* tables are the source of truth."""

    patient_id: str
    preferences: tuple[tuple[str, str], ...] = ()  # (whitelisted key, display value)
    past_calls: tuple[str, ...] = ()  # code-written outcomes, newest first


# ---- workflow requests (caller-provided facts; approval/execution is separate) -----------------

@dataclass(frozen=True)
class PendingWorkflow:
    kind: str
    payload: dict
    read_back: str
    created_turn: int
    patient_id: str | None
    idempotency_key: str
    declined: bool = False
    heard_turn: int | None = None  # as PendingAction.heard_turn

@dataclass
class WorkflowState:
    pending: PendingWorkflow | None = None
    known_task_ids: list[str] = field(default_factory=list)
    confirmations: list[tuple[int, str]] = field(default_factory=list)

# ---- container ----------------------------------------------------------------

@dataclass
class SessionState:
    conversation: ConversationState
    identity: IdentityState = field(default_factory=IdentityState)
    scheduling: SchedulingState = field(default_factory=SchedulingState)
    memory: PatientMemory | None = None
    workflows: WorkflowState = field(default_factory=WorkflowState)
    agent_profile: 'AgentProfile | None' = None

    @classmethod
    def new(cls, session_id: str) -> "SessionState":
        return cls(conversation=ConversationState(session_id=session_id))

    def caller_details(self) -> dict[str, str]:
        """Flat view of everything collected, for prompts and the API (strings only)."""
        claims = {k: v for k, v in vars(self.identity.claims).items() if v}
        request = {k: v for k, v in vars(self.scheduling.request).items() if v}
        intents = {"intents": ", ".join(self.conversation.intents)} if self.conversation.intents else {}
        return {**claims, **request, **intents}
