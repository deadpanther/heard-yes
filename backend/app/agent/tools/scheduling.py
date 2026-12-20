"""LLM-facing scheduling tools: input validation + delegation to SchedulingOrchestrator.

No business logic or state lives here. Appointment changes are two-step (prepare, then confirm
after the caller says yes), enforced by the orchestrator.
"""

from collections.abc import Callable
from datetime import time
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from app.agent.identity import verify_patient
from app.agent.orchestrator import SchedulingOrchestrator, parse_date, parse_start
from app.agent.state import IdentityState, Weekday
from app.agent.tools.base import ToolError, Toolset, tool
from app.profiles import active as business

HHMM = r"^([01]\d|2[0-3]):[0-5]\d$"
ISO_SLOT = "Exact slot start from availability results, YYYY-MM-DDTHH:MM"


class _Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SearchDoctorsInput(_Input):
    specialty: str | None = Field(None, description="e.g. Cardiology, Pediatrics, Family Medicine")
    name: str | None = Field(None, description="Part of the doctor's name")
    location: str | None = Field(None, description="Part of a clinic name, e.g. Downtown")
    language: str | None = Field(None, description="Language the doctor speaks")
    insurance: str | None = Field(None, description="Only doctors accepting this plan, e.g. Aetna")
    include_next_available: bool = Field(
        False, description="Add each doctor's next open slot; use when comparing doctors")
    ignore_caller_preferences: bool = Field(
        False, description="True only if the caller dropped their earlier day/time preferences")


class AvailabilityInput(_Input):
    doc_id: str = Field(description="Doctor ID like DOC-001")
    date: str = Field(description="YYYY-MM-DD")
    ignore_caller_preferences: bool = Field(
        False, description="True only if the caller dropped their earlier day/time preferences")


class NextAvailableInput(_Input):
    doc_id: str | None = Field(None, description="Doctor ID; give this or specialty")
    specialty: str | None = Field(None, description="Specialty; give this or doc_id")
    location: str | None = Field(None, description="Only this clinic (partial name ok)")
    from_date: str | None = Field(None, description="YYYY-MM-DD; defaults to today")
    weekdays: list[Weekday] | None = Field(None, description="Only these days, e.g. ['fri']")
    earliest_time: str | None = Field(None, pattern=HHMM, description="Slot starts at or after, 24h HH:MM")
    latest_time: str | None = Field(None, pattern=HHMM, description="Slot starts at or before, 24h HH:MM")
    limit: int = Field(3, ge=1, le=10, description="How many slots; keep 3 to offer by voice")
    ignore_caller_preferences: bool = Field(
        False, description="True only if the caller dropped their earlier day/time preferences")


class VerifyPatientInput(_Input):
    first_name: str
    last_name: str
    dob: str = Field(description="YYYY-MM-DD")


class VerifyByPhoneInput(_Input):
    first_name: str
    last_name: str
    phone: str = Field(description="The phone number on file, as the caller said it")


class NoInput(_Input):
    pass


class DiscardInput(_Input):
    all: bool = Field(False, description="True to drop every prepared change, not just the one read back")


class PrepareBookingInput(_Input):
    doc_id: str
    start_time: str = Field(description=ISO_SLOT)
    reason: str | None = Field(None, description="Reason for the visit if known; optional, omit to use the "
                               "reason on file")


class PrepareRescheduleInput(_Input):
    app_id: str
    new_start_time: str = Field(description=f"{ISO_SLOT}, same doctor")


class PrepareCancelInput(_Input):
    app_id: str


class SchedulingTools(Toolset):
    def __init__(self, orchestrator: SchedulingOrchestrator, identity: IdentityState,
                 db_path: str | Path | None = None, recall: Callable[[], str | None] | None = None,
                 pending_workflow: Callable[[], bool] | None = None):
        """recall: loads the just-verified patient's memory from previous calls (None: no memory)."""
        self.orchestrator = orchestrator
        self.identity = identity
        self.db_path = db_path
        self.recall = recall
        self.pending_workflow = pending_workflow

    def _input_model(self, name: str, model: type[BaseModel]) -> type[BaseModel]:
        if name == "verify_patient" and business().identity_factor == "phone":
            return VerifyByPhoneInput
        return model

    @tool("Search the clinic's doctors. All filters optional and case-insensitive; omit all to "
          "list everyone. Returns specialty, bio, locations, languages, weekly hours, accepted "
          "insurance and whether they take new patients. Use it for discovery, comparisons and "
          "questions like 'does she take Aetna?'.")
    def search_doctors(self, args: SearchDoctorsInput) -> list[dict]:
        kw = args.model_dump()
        return self.orchestrator.search_doctors(ignore_preferences=kw.pop("ignore_caller_preferences"), **kw)

    @tool("A doctor's free time on one date: free windows plus exact bookable slot start times. "
          "Past times, slots other callers are holding, and times the verified patient is already "
          "booked are excluded. The caller's stated time-of-day preference is applied.")
    def get_availability(self, args: AvailabilityInput) -> dict:
        return self.orchestrator.availability(args.doc_id, parse_date(args.date), args.ignore_caller_preferences)

    @tool("Earliest open slots for a doctor (doc_id) or any doctor in a specialty, up to 30 days "
          "ahead. Filter by weekdays and time of day for requests like 'Fridays only' or 'I can "
          "only do 3 PM or later'. The caller's stated day, time and date preferences apply "
          "automatically when you leave those filters out.")
    def find_next_available(self, args: NextAvailableInput) -> dict:
        return self.orchestrator.find_slots(
            doc_id=args.doc_id, specialty=args.specialty, location=args.location,
            from_date=parse_date(args.from_date) if args.from_date else None,
            weekdays=args.weekdays,
            earliest=time.fromisoformat(args.earliest_time) if args.earliest_time else None,
            latest=time.fromisoformat(args.latest_time) if args.latest_time else None,
            limit=args.limit, ignore_preferences=args.ignore_caller_preferences,
        )

    @tool("Verify the caller's identity by first name, last name and date of birth. Required "
          "before listing appointments or confirming any change.")
    def verify_patient(self, args: VerifyPatientInput) -> dict:
        result = verify_patient(self.identity, args.first_name, args.last_name, getattr(args, "dob", None),
                                self.db_path, turn=self.orchestrator.conversation.caller_turn, ehr=self.orchestrator.ehr,
                                phone=getattr(args, "phone", None))
        if plan := self.orchestrator.patient_plan():  # verified now: verify_patient raises otherwise
            result = {**result, "insurance_on_file": plan}
        memory = self.recall() if self.recall else None
        if memory:  # only reached once verified: verify_patient raises otherwise
            result = {**result, "patient_memory": memory,
                      "note": business().reword("From this patient's previous calls: offer it, don't assume it.")}
        return result

    @tool("List the verified patient's upcoming scheduled appointments.")
    def list_appointments(self, args: NoInput) -> list[dict]:
        return self.orchestrator.list_appointments()

    @tool("Step 1 of booking, once the caller has picked ONE time: holds the slot for a few minutes "
          "and returns a read_back sentence. Say it and wait for the caller's yes before "
          "confirm_pending_action. Works before verification; confirming requires it. For several "
          "bookings, prepare each; they are read back one at a time.")
    def prepare_booking(self, args: PrepareBookingInput) -> dict:
        if self.pending_workflow and self.pending_workflow():
            raise ToolError("A workflow request is awaiting its own confirmation. Finish or discard that request before preparing an appointment change.")
        return self.orchestrator.prepare_booking(args.doc_id, parse_start(args.start_time), args.reason)

    @tool("Step 1 of moving one of the verified patient's appointments to a new slot with the same "
          "doctor: holds the new slot and returns a read_back. Confirm only after the caller's yes.")
    def prepare_reschedule(self, args: PrepareRescheduleInput) -> dict:
        if self.pending_workflow and self.pending_workflow():
            raise ToolError("A workflow request is awaiting its own confirmation. Finish or discard that request before preparing an appointment change.")
        return self.orchestrator.prepare_reschedule(args.app_id, parse_start(args.new_start_time))

    @tool("Step 1 of cancelling one of the verified patient's appointments: returns a read_back. "
          "Confirm only after the caller's yes.")
    def prepare_cancellation(self, args: PrepareCancelInput) -> dict:
        if self.pending_workflow and self.pending_workflow():
            raise ToolError("A workflow request is awaiting its own confirmation. Finish or discard that request before preparing an appointment change.")
        return self.orchestrator.prepare_cancellation(args.app_id)

    @tool("Step 2: execute the prepared booking, change or cancellation. Only after the caller "
          "heard the read_back and said yes in a later message. Returns the confirmation sentence "
          "to say exactly.")
    def confirm_pending_action(self, args: NoInput) -> dict:
        return self.orchestrator.confirm()

    @tool("Drop the prepared action that was read back and release its slot hold (caller said no or "
          "chose something else). all=true drops every prepared change.")
    def discard_pending_action(self, args: DiscardInput) -> dict:
        return self.orchestrator.discard_pending(head_only=not args.all)
