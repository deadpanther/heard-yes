"""Real ChatSession/tools over disposable records, with Demo-only model ports.

All resource dependencies are explicit. Never change shared settings, call capture(),
select an EHR from environment settings, or install a temporary global model factory.
"""
import json
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from app.agent.configuration import AgentConfigStore, AgentProfile, AgentTuning
from app.agent.escalation import HumanEscalationQueue
from app.agent.llm.base import AssistantMessage, Completion, ToolResults
from app.agent.llm.demo_model import DemoChatModel
from app.agent.llm.factory import parse_spec
from app.agent.normalize import normalize_for_speech
from app.agent.runtime import ChatSession
from app.db.database import connect, init_db
from app.ehr.sqlite import SqliteEhr
from app.schemas.config_preview import ConfigurationPreview, PreviewLine, PreviewScenario
from app.workflows.models import Actor

LIMITATIONS = ('Scripted synthetic preview only. These are Demo replies through real conversation tools, '
    'not a live model evaluation. It does not validate live models or credit, voice, connector delivery, '
    'vendor EHR integration or clinical safety. Openings and callback tickets exist only in disposable '
    'synthetic records. No settings are published and existing conversations are unchanged.')


class PreviewDemoModel(DemoChatModel):
    """Demo's public-information script reads candidate facts from the real tool result."""

    def _info(self, turn) -> Completion:
        info = turn.ok('get_clinic_info')
        if info is None:
            return super()._info(turn)  # invokes get_clinic_info through the normal agent loop
        organization = info.get('organization', {})
        text = (f"{organization.get('name', 'This business')}. "
                f"Public hours: {organization.get('hours') or 'Not provided; ask staff.'} "
                f"Location: {organization.get('address') or 'Not provided; ask staff.'}")
        return Completion(AssistantMessage(text, provider='demo'), 'end_turn')


def _clock() -> datetime:
    return datetime(2030, 1, 7, 8)  # Monday, synthetic local wall time


def _seed(path: Path) -> None:
    init_db(path, seed_mock=False)
    with closing(connect(path)) as conn, conn:
        conn.execute('INSERT INTO doctors (doc_id, doc_name, credentials, specialty, npi, languages, locations, '
            'doctor_time, slot_minutes, accepted_insurance) VALUES (?,?,?,?,?,?,?,?,?,?)',
            ('PREVIEW-001', 'Preview Morgan', 'Synthetic', 'Preview service', '0000000000', '["English"]',
             '["Synthetic Preview Desk"]', json.dumps([{'day': 'mon', 'start': '09:00', 'end': '12:00',
                                                         'location': 'Synthetic Preview Desk'}]), 30, '[]'))
        conn.execute('INSERT INTO patients (patient_id, first_name, last_name, dob, phone) VALUES (?,?,?,?,?)',
                     ('PREVIEW-001', 'Preview', 'Visitor', '1990-01-01', '2025550100'))


def _tools(chat: ChatSession) -> tuple[list[str], bool, dict]:
    names, errors, calls, outputs = [], False, {}, {}
    for agent in chat.agents.values():
        for message in agent.history:
            if isinstance(message, AssistantMessage):
                names.extend(call.name for call in message.tool_calls)
                calls.update({call.id: call.name for call in message.tool_calls})
            elif isinstance(message, ToolResults):
                errors = errors or any(result.is_error for result in message.results)
                for result in message.results:
                    if not result.is_error:
                        outputs[calls[result.tool_call_id]] = json.loads(result.content)
    return list(dict.fromkeys(names)), errors, outputs


def _scenario(id: str, label: str, prompt: str, profile: AgentProfile, path: Path) -> PreviewScenario:
    ehr = SqliteEhr(path, clock=_clock)
    queue = HumanEscalationQueue(path)
    chat = ChatSession(model_factory=lambda _: PreviewDemoModel('scripted-preview'), db_path=path,
                       escalation_queue=queue, clock=_clock, ehr=ehr, profile=profile, persist=False)
    try:
        reply = chat.send(prompt)
        tools, tool_errors, outputs = _tools(chat)
        workspace = profile.configuration.workspace
        if id == 'public_information':
            complete = bool(workspace.hours and workspace.address)
            passed = complete and 'get_clinic_info' in tools and all(
                normalize_for_speech(fact).rstrip('.!?') in reply for fact in (workspace.hours, workspace.address))
            if not complete:
                summary, action = 'Public hours or location are missing from this draft.', 'Add public hours and address in Business details, then run the preview again.'
            elif not passed:
                summary, action = 'The scripted answer did not return the candidate public facts.', 'Review the transcript and public facts. Ask your operator to inspect the public-information path.'
            else:
                summary, action = 'Read the candidate public hours and location through the conversation tool.', 'Review the scripted answer below against your published public facts.'
        elif id == 'opening':
            slots = outputs.get('find_next_available', {}).get('slots', [])
            passed = bool(slots) and any(slot['location'] in reply for slot in slots)
            summary = 'Offered an opening from the seeded synthetic schedule.' if passed else 'The script did not produce an opening from the synthetic schedule.'
            action = 'This is sample availability. Verify your actual booking source separately.' if passed else 'Review the booking use case and ask your operator to inspect the synthetic scheduling path.'
        else:
            ticket = chat.session.conversation.escalation_ticket
            passed = bool(ticket and queue.tickets and ticket in reply)
            summary = 'Recorded a callback in the disposable staff queue.' if passed else 'No synthetic callback was recorded.'
            action = 'A local ticket is not staff acceptance or external delivery.' if passed else 'Ask your operator to inspect the staff handoff path before publishing.'
        passed = passed and not tool_errors
        if tool_errors:
            summary, action = 'A synthetic conversation tool could not complete.', 'Ask your operator to inspect the synthetic tool path, then rerun the preview.'
        return PreviewScenario(id=id, label=label, status='passed' if passed else 'needs_attention',
            summary=summary, action=action, tools=tools,
            transcript=[PreviewLine(speaker=t.speaker, text=t.text) for t in chat.session.conversation.transcript])
    finally:
        ehr.close()


def preview_configuration(actor: Actor, store: AgentConfigStore, *, base_revision: int,
                          configuration: AgentTuning) -> ConfigurationPreview:
    profile = store.candidate(actor, base_revision=base_revision, configuration=configuration)
    warnings = []
    view = store.view(actor)
    if any(not view['providers'][parse_spec(model.spec)[0]] for model in profile.models):
        warnings.append('A selected live model provider is missing settings. Scripted preview can still run; live conversations may not start.')
    with TemporaryDirectory(prefix='front-desk-preview-') as directory:
        path = Path(directory) / 'synthetic.sqlite'
        _seed(path)
        greeting = ChatSession(model_factory=lambda _: PreviewDemoModel('scripted-preview'), db_path=path,
            escalation_queue=HumanEscalationQueue(path), clock=_clock, ehr=SqliteEhr(path, clock=_clock),
            profile=profile, persist=False).greet()
        scenarios = [_scenario(id, label, prompt, profile, path) for id, label, prompt in (
            ('public_information', 'Public hours and location', 'What are your public hours and address?'),
            ('opening', 'Find an opening', 'Find the next opening with Preview Morgan.'),
            ('staff_handoff', 'Ask for staff', 'I would like to speak to a person, please.'))]
    # A concurrently published revision must not make this result look current.
    store.candidate(actor, base_revision=base_revision, configuration=configuration)
    return ConfigurationPreview(base_revision=base_revision, checked_at=datetime.now(UTC).isoformat(),
        greeting=greeting, scenarios=scenarios, warnings=warnings, limitations=LIMITATIONS)
