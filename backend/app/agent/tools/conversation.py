"""Conversation-control tools: detail extraction, agent handoff, human escalation.

update_caller_details splits what the caller said by owner: identity claims -> IdentityState,
intents -> ConversationState, scheduling preferences -> SchedulingOrchestrator.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.agent.clinic import clinic_info, hour_times
from app.agent.escalation import HumanEscalationQueue
from app.agent.orchestrator import SchedulingOrchestrator
from app.agent.state import SCHEDULING_INTENTS, AgentName, CallerDetails, Handoff, SessionState
from app.profiles import active as business
from app.agent.tools.base import ToolError, Toolset, tool


class TransferInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target: AgentName = Field(description="Agent to hand the conversation to")
    reason: str = Field(description="Why you're transferring, one sentence")
    summary: str = Field(description="What the caller wants and what's been done so far")


class EscalateInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(description="Why a human is needed")
    urgency: Literal["routine", "urgent", "emergency"] = "routine"


class ClinicInfoInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    location: str | None = Field(None, description="Part of a clinic name, e.g. Westlake; omit for every location")


class EmptyInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ConversationTools(Toolset):
    def __init__(
        self,
        session: SessionState,
        orchestrator: SchedulingOrchestrator,
        transfer_targets: dict[AgentName, str] | None = None,
        escalation_queue: HumanEscalationQueue | None = None,
    ):
        """transfer_targets maps agent name -> when to use it. No queue = no escalate tool."""
        self.session = session
        self.orchestrator = orchestrator
        self.transfer_targets = transfer_targets or {}
        self.escalation_queue = escalation_queue

    def _enabled(self, name: str) -> bool:
        if name == "transfer_to_agent":
            return bool(self.transfer_targets)
        if name == "escalate_to_human":
            return self.escalation_queue is not None
        return True

    def definitions(self) -> list[dict]:
        # Spell out allowed targets in the transfer tool's description.
        definitions = super().definitions()
        profile = business()
        targets = profile.reword("; ".join(f"'{k}': {v}" for k, v in self.transfer_targets.items()))
        for d in definitions:
            if d["name"] == "transfer_to_agent":
                d["description"] += f" Allowed targets — {targets}."
                target = d["input_schema"]["properties"]["target"]  # only roles this business has
                target["enum"] = [r for r in target["enum"] if r in profile.roles or r in ("supervisor", "scheduling")]
        return definitions

    @tool("Record details the caller has stated (name, date of birth, phone, intents, specialty, "
          "doctor, preferred date/time/location, reason, appointment ID). Call it whenever the "
          "caller gives new information, alongside your other actions. Only include fields "
          "the caller actually said.")
    def update_caller_details(self, args: CallerDetails) -> dict:
        self.session.identity.claim(first_name=args.first_name, last_name=args.last_name,
                                    dob=args.dob, phone=args.phone)
        if args.intents:
            self.session.conversation.add_intents(args.intents)
        self.orchestrator.update_request(args)
        return {"recorded": args.model_dump(exclude_none=True)}

    @tool("Clinic facts: each location's address, phone, opening hours, parking, transit and accessibility, "
          "how telehealth visits work, and policies (what to bring, arrival, late arrival, cancellation, new "
          "patients, insurance). Use it for any question about these instead of escalating; state only what "
          "it returns.")
    def get_clinic_info(self, args: ClinicInfoInput) -> dict:
        info = clinic_info(args.location)
        profile = self.session.agent_profile
        workspace = profile.configuration.workspace if profile else None
        if workspace is not None:
            info['organization'] = workspace.model_dump(mode='json')
            info['organization']['availability_note'] = 'Public business information does not change the record system’s bookable times or appointment venues.'
            from app.core.config import settings
            if settings.ehr_backend == 'sqlite':
                info['record_information_note'] = 'Locations and policies below are sample booking data. They are not the configured organization’s public contacts or service descriptions; missing organization facts are unknown.'
            self.orchestrator.note_times(workspace.hours)
        # The caller may now hear these hours. ponytail: known_times is a flat HH:MM set (as with doctors'
        # weekly_hours), so an invented slot at an opening hour passes the offer check; key by day if that bites.
        self.orchestrator.note_times(" ".join(hour_times(info)))
        return info

    @tool("Discard an unsubmitted workflow request when the caller changes their mind. Does not cancel an already recorded task or an appointment.")
    def discard_workflow_request(self, args: EmptyInput) -> dict:
        had_pending = self.session.workflows.pending is not None
        self.session.workflows.pending = None
        return {"discarded": had_pending}

    @tool("Hand the conversation to another agent who will reply to the caller next.")
    def transfer_to_agent(self, args: TransferInput) -> dict:
        if args.target not in self.transfer_targets:
            raise ToolError(f"Can't transfer to '{args.target}'. Allowed: {list(self.transfer_targets)}")
        conversation = self.session.conversation
        if args.target == "supervisor" and conversation.urgency == "routine" and \
                SCHEDULING_INTENTS & set(conversation.turn_intents):
            # Escalating ends the automated call, so the scheduling request would be dropped.
            raise ToolError("Not now: the caller's latest message includes a scheduling request. Handle that "
                            "first and tell the caller staff will help with the rest afterwards; transfer on a "
                            "later turn, once scheduling is done or if they ask again.")
        self.session.conversation.pending_handoff = Handoff(args.target, args.reason, args.summary)
        return {"transferred_to": args.target, "note": "The other agent replies next. Say nothing more."}

    @tool("Escalate to a human staff member (mocked queue). Use when the caller asks for a person, "
          "for billing/records/prescriptions/clinical questions, emergencies, or when you can't help.")
    def escalate_to_human(self, args: EscalateInput) -> dict:
        ticket = self.escalation_queue.escalate(self.session, args.reason, args.urgency)
        self.orchestrator.discard_pending()  # staff take over; don't keep a slot held
        return ticket
