"""Caller request preparation. The model cannot approve, execute, or dispatch a workflow."""
import hashlib
import re
from dataclasses import replace
from typing import Callable
from datetime import date, timedelta
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, JsonValue

from app.agent.identity import phone_digits, verify_patient
from app.agent.registry import BY_ID, agent_catalog, available
from app.agent.state import PendingWorkflow, SessionState
from app.agent.tools.base import ToolError, Toolset, reword_schema, tool
from app.agent.verifier import spoken_when
from app.core.clock import clinic_now
from app.ehr import EhrError, EhrPort
from app.profiles import active as business
from app.workflows.models import Actor, PAYLOAD_MODELS, TaskKind, WorkflowError

class NoInput(BaseModel):
    model_config = ConfigDict(extra='forbid')

class VerifyInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    first_name: str
    last_name: str
    dob: str

class VerifyByPhoneInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    first_name: str
    last_name: str
    phone: str

class PrepareWorkflowInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    kind: TaskKind
    payload: dict[str, JsonValue]

RESERVED_CALLER_FIELDS = {'draft', 'sources', 'clinician_explanation', 'source_references', 'reconciliation'}
CHANNELS = {'sandbox.message': 'a test message that is not sent', 'smtp.email': 'email',
            'twilio.sms': 'text message', 'google.calendar': 'clinic calendar', 'microsoft.calendar': 'clinic calendar'}


def caller_actor(session: SessionState, clinic_id: str) -> Actor:
    sid = session.conversation.session_id
    actor_id = 'caller-' + hashlib.sha256(sid.encode()).hexdigest()[:24]
    return Actor(id=actor_id, clinic_id=clinic_id, role='caller', session_id=sid,
                 patient_id=session.identity.verified_patient_id)


def task_read_back(kind: str, payload: dict, patient_name: str | None, consented: bool = True) -> str:
    spec = next(a for a in BY_ID.values() if kind in a.task_kinds)
    values = ([f"channel: {CHANNELS.get(payload.get('connector_id'), payload.get('connector_id'))}"]
              if kind == 'communication' else [])
    for key, value in payload.items():
        if value is None or value == [] or value == {} or key in ('connector_id', 'consent'):
            continue
        rendered = ', '.join(f'{k}: {v}' for k, v in value.items()) if isinstance(value, dict) else (
            ', '.join(str(v) for v in value) if isinstance(value, list) else str(value))
        values.append(f"{key.replace('_', ' ')}: {rendered}")
    who = f' for {patient_name}' if patient_name else ''
    clinical = (' A clinician must review it; no prescription or treatment change has been authorized.'
                if kind in ('refill', 'medication_review', 'results', 'monitoring') else '')
    delivery = (' It will not be sent until staff approve the message.' + (
        '' if consented else ' That contact is not on file, so staff must confirm it with you before anything is sent.')
        if kind == 'communication' else '')
    return business().reword(f"To confirm, I will record this {spec.name.lower()} request{who} for staff review. "
                             + '. '.join(values) + f'.{clinical}{delivery} Shall I record this request?')


CODE_SET_FIELDS = {'waitlist': {'provider_name', 'consent', 'current_start'}}  # never taken from the model
DAY_NAMES = {'mon': 'Mondays', 'tue': 'Tuesdays', 'wed': 'Wednesdays', 'thu': 'Thursdays', 'fri': 'Fridays',
             'sat': 'Saturdays', 'sun': 'Sundays'}
WAITLIST_DEFAULT_DAYS = 30


def spoken_date(value: str) -> str:
    day = date.fromisoformat(value)
    suffix = 'th' if 11 <= day.day % 100 <= 13 else {1: 'st', 2: 'nd', 3: 'rd'}.get(day.day % 10, 'th')
    return f'{day:%A}, the {day.day}{suffix} of {day:%B}'


def waitlist_read_back(payload: dict, patient_name: str | None, textable: bool) -> str:
    days = ' on ' + ', '.join(DAY_NAMES[d] for d in payload['preferred_days']) if payload.get('preferred_days') else ''
    part = f", {payload['time_of_day']}s" if payload.get('time_of_day') else ''
    contact = ('If an earlier time opens, our staff may text you at the number on file.' if textable else
               'If an earlier time opens, our staff may call you.')
    earlier = (f", for a time earlier than your appointment on {spoken_when(payload['current_start'])}"
               if payload.get('current_start') else '')
    return business().reword(
        f"To confirm, I'll add {patient_name or 'you'} to the waitlist for Doctor {payload['provider_name']} between "
        f"{spoken_date(payload['earliest_date'])} and {spoken_date(payload['latest_date'])}{days}{part}{earlier}. {contact} "
        "Joining the waitlist doesn't change or hold any appointment. Shall I add you to the waitlist?")


class WorkflowTools(Toolset):
    def __init__(self, session: SessionState, ehr: EhrPort, service, allowed_kinds: tuple[str, ...],
                 note_times: Callable[[str], None] | None = None):
        self.session, self.ehr, self.service = session, ehr, service
        self.allowed_kinds, self.note_times = allowed_kinds, note_times

    def definitions(self) -> list[dict]:
        definitions = super().definitions()
        for definition in definitions:
            if definition['name'] == 'prepare_workflow_request':
                schema = definition['input_schema']
                schema['properties']['kind']['enum'] = list(self.allowed_kinds)
                if len(self.allowed_kinds) == 1:
                    payload_schema = PAYLOAD_MODELS[self.allowed_kinds[0]].model_json_schema()
                    hidden = RESERVED_CALLER_FIELDS | business().hidden_fields | CODE_SET_FIELDS.get(self.allowed_kinds[0], set())
                    payload_schema['properties'] = {key: value for key, value in payload_schema['properties'].items()
                                                    if key not in hidden}
                    if self.allowed_kinds[0] == 'waitlist':  # code fills every field from the call when omitted
                        payload_schema.pop('required', None)
                    reword_schema(payload_schema, business())
                    schema['properties']['payload'] = payload_schema
        return definitions

    @tool("Available roles and their bounded capabilities; this is a catalog, not permission to execute a tool.")
    def available_agents(self, args: NoInput) -> list[dict]:
        return [{**a, 'name': business().reword(a['name']), 'description': business().reword(a['description'])}
                for a in agent_catalog() if available(a['id'])]

    def _input_model(self, name: str, model: type[BaseModel]) -> type[BaseModel]:
        return VerifyByPhoneInput if name == 'verify_patient' and business().identity_factor == 'phone' else model

    @tool("Verify this patient's name and date of birth before binding their request. This is record matching, not clinical authorization.")
    def verify_patient(self, args: VerifyInput) -> dict:
        return verify_patient(self.session.identity, args.first_name, args.last_name, getattr(args, 'dob', None),
                              turn=self.session.conversation.caller_turn, ehr=self.ehr, phone=getattr(args, 'phone', None))

    @tool("Prepare a request using facts the caller supplied. Returns a read_back to say exactly; wait for a later yes. Does not send messages, prescribe, approve, or change an EHR.")
    def prepare_workflow_request(self, args: PrepareWorkflowInput) -> dict:
        if self.session.scheduling.pending is not None:
            raise ToolError('An appointment read-back is awaiting an answer. Finish or discard it before preparing another request.')
        if args.kind not in self.allowed_kinds:
            raise ToolError('This role cannot prepare that request. Transfer to an appropriate role.')
        if args.kind in ('documentation', 'quality') or RESERVED_CALLER_FIELDS.intersection(args.payload):
            raise ToolError('This request contains staff-only content. Clinic staff must author it in the workbench.')
        patient_id = self.session.identity.verified_patient_id
        if not patient_id and args.kind not in ('intake', 'knowledge'):
            raise ToolError('Verify the patient before recording this personal request.')
        raw = ({'subject': business().reword('Clinic notification'), **args.payload} if args.kind == 'communication'
               else self._waitlist_payload(args.payload) if args.kind == 'waitlist'
               else args.payload)  # the default subject, in this business's words
        payload = PAYLOAD_MODELS[args.kind].model_validate(raw).model_dump(mode='json', exclude_none=True)
        existing = self.session.workflows.pending
        if existing and (existing.kind != args.kind or existing.payload != payload or existing.patient_id != patient_id) and not existing.declined:
            raise ToolError('Another request is awaiting its own confirmation. Discard it or finish it before preparing this one.')
        if existing and existing.kind == args.kind and existing.payload == payload and existing.patient_id == patient_id and not existing.declined:
            return {'prepared': args.kind, 'read_back': existing.read_back, 'next_step': 'Wait for a later caller yes.'}
        name = (f'{self.session.identity.claims.first_name} {self.session.identity.claims.last_name}' if patient_id else None)
        read_back = (waitlist_read_back(payload, name, self._textable()) if args.kind == 'waitlist' else
                     task_read_back(args.kind, payload, name, self._consented(payload)))
        self.session.workflows.pending = PendingWorkflow(args.kind, payload, read_back,
            self.session.conversation.caller_turn, patient_id, uuid4().hex)
        if self.note_times:
            self.note_times(read_back)
        return {'prepared': args.kind, 'read_back': read_back, 'next_step': 'Say the read_back exactly and wait for a later yes. This has not been submitted yet.'}

    @tool("Record only the request whose exact read_back the caller heard and confirmed in a later turn. This creates a staff task, never an external action or clinical approval.")
    def confirm_workflow_request(self, args: NoInput) -> dict:
        pending = self.session.workflows.pending
        conversation = self.session.conversation
        if pending is None:
            raise ToolError('No workflow request is pending. Prepare it first.')
        if pending.kind not in self.allowed_kinds:
            raise ToolError('Transfer to the role that prepared this request before confirming it.')
        if pending.declined:
            raise ToolError('The caller declined this request. Discard it and prepare their new choice.')
        if conversation.caller_turn <= pending.created_turn:
            raise ToolError('The caller must hear the read-back and confirm in a later turn.')
        heard = pending.heard_turn if pending.heard_turn is not None else pending.created_turn
        if conversation.caller_turn != heard + 1:
            raise ToolError('The conversation moved on since the caller last heard this read-back, so their yes may '
                            f'answer something else. Say this read_back again and wait: "{pending.read_back}"')
        if pending.patient_id != self.session.identity.verified_patient_id:
            raise ToolError('The patient changed. Discard and read back a new request for the correct patient.')
        said = next((t.text for t in reversed(conversation.transcript) if t.speaker == 'caller'), '')
        # The runtime sets conversation.confirmation from triage for this read-back (strict keywords
        # when triage is down), exactly as for appointments. A hedge in the same message still blocks.
        if conversation.confirmation != 'yes' or re.search(r'\b(?:instead|except|but|change|different|another)\b', said, re.I):
            raise ToolError('The caller has not unambiguously confirmed this exact request. Read it back again.')
        payload = dict(pending.payload)
        if pending.kind == 'communication':  # always code-derived; a model-supplied value never stands
            payload['consent'] = self._consented(payload)
        if pending.kind == 'waitlist':  # texts about openings, only to a textable number on file
            payload['consent'] = self._textable()
        try:
            task = self.service.submit(caller_actor(self.session, self.service.clinic_id), pending.kind, payload,
                session_id=conversation.session_id, patient_id=pending.patient_id, idempotency_key=pending.idempotency_key)
        except WorkflowError as error:
            raise ToolError(str(error)) from None
        profile = business()
        confirmation = profile.reword(
            f"You're on the waitlist, reference {task.id}. Our staff will contact you if an earlier time opens; "
            'until then your appointments stay as they are.' if pending.kind == 'waitlist' else
            f'Your request {task.id} is recorded for clinic staff review. '
            'No medicine has been prescribed and no external message has been sent.'
            if pending.kind in ('refill', 'medication_review') or (pending.kind == 'communication' and profile.clinical) else
            f'Your request {task.id} is recorded for clinic staff review. No external message has been sent.'
            if pending.kind == 'communication' else
            f'Your request {task.id} is recorded for clinic staff review.')
        self.session.workflows.known_task_ids = [*self.session.workflows.known_task_ids, task.id]
        self.session.workflows.confirmations = [*self.session.workflows.confirmations, (conversation.caller_turn, confirmation)]
        self.session.workflows.pending = None
        return {'recorded': True, 'task_id': task.id, 'status': task.status, 'confirmation': confirmation,
                'next_step': 'Say the code-written confirmation. Recording is not approval or completion.'}

    def _waitlist_payload(self, given: dict) -> dict:
        """The waitlist entry, built by code: the provider is a real directory entry (by doc_id, else the
        one the caller discussed with scheduling), dates and times default to what the caller already
        said, and the window is bounded. The model can't set the provider's name or consent."""
        request, scheduling = self.session.scheduling.request, self.session.scheduling
        doc_id = given.get('provider_id') or request.doc_id or scheduling.focus_doc_id
        try:
            doctor = self.ehr.practitioner(str(doc_id)) if doc_id else None
        except EhrError:
            doctor = None
        if doctor is None:
            raise ToolError('Use a provider ID (doc_id) from search results, or transfer to scheduling to find one.')
        today = clinic_now().date()
        earliest = str(given.get('earliest_date') or request.earliest_date or today.isoformat())
        try:
            start = date.fromisoformat(earliest)
        except ValueError:
            raise ToolError('earliest_date must be YYYY-MM-DD.') from None
        if start < today:
            raise ToolError('The waitlist starts today or later.')
        latest = str(given.get('latest_date') or request.latest_date or (start + timedelta(days=WAITLIST_DEFAULT_DAYS)))
        days = given.get('preferred_days') or [d.strip() for d in (request.preferred_days or '').split(',') if d.strip()]
        patient_id = self.session.identity.verified_patient_id
        try:
            mine = sorted(a.start for a in self.ehr.appointments(patient_id, clinic_now())
                          if a.practitioner_id == doctor.id) if patient_id else []
        except EhrError:
            raise ToolError("I couldn't check the caller's appointments. Try again or offer staff help.") from None
        return {'provider_id': doctor.id, 'provider_name': doctor.name, 'earliest_date': earliest, 'latest_date': latest,
                'preferred_days': days, 'time_of_day': given.get('time_of_day') or request.time_of_day, 'consent': False,
                'current_start': mine[0].isoformat(timespec='minutes') if mine else None}

    def _textable(self) -> bool:
        """The verified patient has a 10-digit phone number on file to text."""
        patient_id = self.session.identity.verified_patient_id
        try:
            patient = self.ehr.patient(patient_id) if patient_id else None
        except EhrError:
            return False
        return bool(patient and phone_digits(patient.phone))

    def _consented(self, payload: dict) -> bool:
        """A caller's yes is consent only for a test message, or a text to the phone on file. Any other
        contact (an email, another number) is recorded without consent for staff to confirm."""
        if payload.get('connector_id') == 'sandbox.message':
            return True
        if payload.get('connector_id') != 'twilio.sms' or not self.session.identity.verified_patient_id:
            return False
        try:
            patient = self.ehr.patient(self.session.identity.verified_patient_id)
        except EhrError:
            return False
        on_file = phone_digits(patient.phone if patient else None)
        return bool(on_file) and phone_digits(payload.get('recipient')) == on_file

    @tool("List this conversation's own recorded requests and their safe statuses; cannot read clinical chart data or another caller's tasks.")
    def list_my_requests(self, args: NoInput) -> list[dict]:
        tasks = self.service.list(caller_actor(self.session, self.service.clinic_id))
        return [{'task_id': t.id, 'kind': t.kind, 'status': t.status,
                 'meaning': 'A recorded request; clinical decisions and external delivery require staff review.'} for t in tasks]

    def note_declined(self) -> None:
        if self.session.workflows.pending:
            self.session.workflows.pending = replace(self.session.workflows.pending, declined=True)
