"""Private metadata worker. Started in a fresh process by legacy.export_catalog()."""
import argparse
import hashlib
import json
import os
import socket
from pathlib import Path
from unittest.mock import patch


class NoEffects:
    def __getattr__(self, name):
        raise RuntimeError('Offline metadata capture forbids service/model execution.')


def capture(profile_id: str) -> dict:
    # The launcher supplies a new cwd and an environment built from nothing, before imports.
    from app.core.config import settings
    if settings.business_profile != profile_id or settings.database_url or settings.integration_plugin_modules:
        raise RuntimeError('Offline metadata configuration mismatch.')
    from app.agent.agents import RegisteredAgent
    from app.agent.escalation import HumanEscalationQueue
    from app.agent.registry import AGENTS, available, role_prompt
    from app.agent.runtime import ChatSession
    from app.agent.tools.workflows import WorkflowTools
    from app.agent.triage import triage_prompt
    from app.profiles import active
    from app.workflows.models import CLINICAL_KINDS, PAYLOAD_MODELS
    from app.business.compiler import digest

    profile = active()
    queue = HumanEscalationQueue(persist=False)
    inert = NoEffects()
    session = ChatSession(lambda role: inert, ehr=inert, escalation_queue=queue, persist=False)
    session._workflow_service = inert
    role_catalog = []
    agent_views = {}
    caller_kinds = set()
    allowed_kinds = set()
    schemas, capabilities = {}, {}
    allowed = profile.roles | {'supervisor', 'scheduling'}
    for spec in AGENTS:
        if spec.id not in allowed:
            continue
        allowed_kinds.update(spec.task_kinds)
        role_catalog.append({'id': spec.id, 'name': profile.reword(spec.name), 'audience': spec.audience,
                             'intents': sorted(spec.intents), 'task_kinds': list(spec.task_kinds)})
        if spec.id in session.agents:
            agent = session.agents[spec.id]
        elif available(spec.id):
            agent = session._agent(spec.id)
        else:
            # Staff-only roles have no caller tool instance. Preserve only their registered prompt.
            agent = RegisteredAgent(spec, [], inert)
        agent_views[spec.id] = {'system_prompt': agent.system_prompt, 'tools': agent.tools}
        if spec.audience != 'staff':
            caller_kinds.update(spec.task_kinds)
    for kind, model in PAYLOAD_MODELS.items():
        if kind not in allowed_kinds:
            continue
        privacy = 'sensitive' if kind in CLINICAL_KINDS else 'private'
        schemas['staff.' + kind] = {'audience': 'staff', 'privacy': privacy, 'json_schema': model.model_json_schema()}
        if kind not in caller_kinds:
            continue
        tools = WorkflowTools(session.session, inert, inert, (kind,)).definitions()
        schema = next(t['input_schema']['properties']['payload'] for t in tools if t['name'] == 'prepare_workflow_request')
        schemas['caller.' + kind] = {'audience': 'caller', 'privacy': privacy, 'json_schema': schema}
        capabilities['request.' + kind] = {
            'input_schema': 'caller.' + kind, 'effect': 'record_request',
            'protocol': 'host.caller_request_confirmation', 'audiences': ['caller'],
            'actor_roles': ['caller'], 'binding_contract': None,
            'meaning': 'Collect and confirm a request; not clinical approval or external dispatch.'}
    # Staff communication is metadata for the existing exact-message approval protocol, not an executor.
    capabilities['communication.send'] = {
        'input_schema': 'staff.communication', 'effect': 'communication',
        'protocol': 'host.staff_approved_exact_message', 'audiences': ['staff'],
        'actor_roles': ['operator', 'nurse', 'clinician', 'admin'] if profile.clinical else ['operator', 'admin'],
        'binding_contract': 'communication.legacy_v1'}
    app = Path(__file__).resolve().parents[1]
    backend = app.parent
    files = [*app.rglob('*.py'), *(backend / 'connector_sdk' / 'src').rglob('*.py'), backend / 'uv.lock']
    source = hashlib.sha256()
    for file in sorted(files):
        source.update(str(file.relative_to(backend)).encode() + b'\0' + file.read_bytes() + b'\0')
    legacy = {'triage_prompt': triage_prompt(profile),
              'role_prompts': {spec.id: role_prompt(spec) for spec in AGENTS},
              'agent_views': agent_views}
    if Path(settings.database_path).exists():
        raise RuntimeError('Metadata capture unexpectedly created a database.')
    return {'format': 'offline-catalog/1', 'profile': profile.id,
            'source_digest': 'sha256:' + source.hexdigest(), 'legacy_content_digest': digest(legacy),
            'legacy_reference': legacy, 'role_catalog': role_catalog,
            'caller_kinds': sorted(caller_kinds), 'schemas': schemas, 'capabilities': capabilities,
            'binding_contracts': ['communication.legacy_v1']}


def main() -> int:
    from app.profile_ids import ProfileId
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('profile', choices=[p.value for p in ProfileId])
    args = parser.parse_args()
    expected = os.environ.get('BUSINESS_EXPORT_WORKDIR')
    if not expected or Path(expected).resolve() != Path.cwd().resolve() or any(Path.cwd().iterdir()):
        raise RuntimeError('Use the isolated offline exporter.')
    def deny(*args, **kwargs):
        raise RuntimeError('Offline metadata capture forbids network access.')
    with patch.object(socket.socket, 'connect', deny), patch.object(socket.socket, 'connect_ex', deny):
        print(json.dumps(capture(args.profile), sort_keys=True, ensure_ascii=False, allow_nan=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
