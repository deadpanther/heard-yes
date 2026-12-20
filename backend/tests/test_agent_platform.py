"""User-visible request flows exercise the real runtime, policy service, and SQLite persistence."""

import pytest

from app.agent.identity import verify_patient
from app.agent.registry import BY_ID, agent_catalog, transfer_targets
from app.agent.persistence import load_session, persist_turn
from app.agent.state import SchedulingRequest
from app.agent.tools.base import ToolError
from app.agent.tools.workflows import NoInput, PrepareWorkflowInput
from app.agent.workflow_verifier import workflow_problems
from app.core.config import settings
from app.workflows.models import Actor
from app.workflows.service import WorkflowService
from tests.helpers import caller_says, make_session, response, text, tool_use, triaged


def tools_for(session, name='refills'):
    agent = session._agent(name)
    return next(t for t in agent.toolsets if hasattr(t, 'prepare_workflow_request'))


def test_all_catalog_roles_have_one_authoritative_scope():
    catalog = agent_catalog()
    assert len(catalog) == 15 and {a['id'] for a in catalog} == set(BY_ID)
    assert 'documentation' not in transfer_targets('supervisor')
    assert 'quality' not in transfer_targets('supervisor')
    assert set(transfer_targets('supervisor', workflows_enabled=False)) == {'scheduling'}
    assert BY_ID['refills'].task_kinds == ('refill',)


def test_lazy_roles_only_receive_their_workflow_tools(db):
    session, client, _ = make_session(db)
    agent = session._agent('refills')
    names = {tool['name'] for tool in agent.tools}
    assert 'prepare_workflow_request' in names and 'confirm_workflow_request' in names
    assert not names.intersection({'confirm_pending_action', 'execute', 'prescribe', 'approve'})
    definition = next(x for x in agent.tools if x['name'] == 'prepare_workflow_request')
    assert definition['input_schema']['properties']['kind']['enum'] == ['refill']
    assert set(session.agents) == {'supervisor', 'scheduling', 'refills'}
    assert client.calls == []


def test_request_needs_a_later_yes_and_is_durable_without_a_prescription(db):
    session, _, _ = make_session(db)
    verify_patient(session.session.identity, 'Maria', 'Gonzalez', '1978-03-14', db_path=db)
    tools = tools_for(session)
    args = PrepareWorkflowInput(kind='refill', payload={'medication': 'existing medication', 'pharmacy': 'patient pharmacy'})
    prepared = tools.prepare_workflow_request(args)
    assert 'no prescription' in prepared['read_back']
    with pytest.raises(ToolError, match='later turn'):
        tools.confirm_workflow_request(NoInput())
    caller_says(session.session, 'yes', confirmation='yes')
    done = tools.confirm_workflow_request(NoInput())
    assert done['recorded'] is True and done['status'] == 'submitted'
    service = WorkflowService(db)
    task = service.get(Actor(id='clinician', role='clinician'), done['task_id'])
    assert task.approval is None and task.receipt is None
    persist_turn(db, session.session, 0, SchedulingRequest(), session.clock(), ehr=session.ehr)
    restored = load_session(db, session.session_id, now=session.clock())
    assert restored.workflows.known_task_ids == [done['task_id']]


def test_patient_change_and_staff_fields_cannot_bypass_request_policy(db):
    session, _, _ = make_session(db)
    verify_patient(session.session.identity, 'Maria', 'Gonzalez', '1978-03-14', db_path=db)
    tools = tools_for(session, 'medication')
    with pytest.raises(ToolError, match='staff-only'):
        tools.prepare_workflow_request(PrepareWorkflowInput(kind='medication_review', payload={'request': 'review', 'draft': 'clinician text'}))
    tools.prepare_workflow_request(PrepareWorkflowInput(kind='medication_review', payload={'request': 'review my reported list'}))
    session.session.identity.claim(first_name='Another')
    caller_says(session.session, 'yes', confirmation='yes')
    with pytest.raises(ToolError, match='patient changed'):
        tools.confirm_workflow_request(NoInput())


def test_unheard_voice_read_back_and_ambiguous_yes_do_not_submit(db):
    session, _, _ = make_session(db)
    tools = tools_for(session, 'intake')
    tools.prepare_workflow_request(PrepareWorkflowInput(kind='intake', payload={'reason': 'routine visit'}))
    session.read_back_unheard()
    caller_says(session.session, 'yes', confirmation='yes')
    with pytest.raises(ToolError, match='later turn'):
        tools.confirm_workflow_request(NoInput())
    caller_says(session.session, 'yes but change it', confirmation='yes')
    with pytest.raises(ToolError, match='unambiguously'):
        tools.confirm_workflow_request(NoInput())
    assert WorkflowService(db).list(Actor(id='staff', role='operator')) == []


def test_runtime_routes_refill_intake_and_speaks_recorded_not_prescribed(db):
    session, _, _ = make_session(db, agent_script=[
        response(tool_use('prepare', 'prepare_workflow_request', kind='refill',
                          payload={'medication': 'my existing medicine', 'pharmacy': 'my pharmacy'})),
        response(text('Please confirm your request.')),
        response(tool_use('confirm', 'confirm_workflow_request')),
        response(text('Your request is recorded for staff review.')),
    ], triage_results=[triaged(intents=['refill_request'], first_name='Maria', last_name='Gonzalez', dob='1978-03-14'),
                       triaged(intents=['refill_request'], confirms_pending='yes')])
    first = session.send("I'm Maria Gonzalez, born March 14, 1978. Please request my existing refill.")
    assert session.session.conversation.active_agent == 'refills' and 'Shall I record' in first
    reply = session.send('Yes, please record it.')
    assert 'TSK-' in reply and 'No medicine has been prescribed' in reply
    tasks = WorkflowService(db).list(Actor(id='staff', role='operator'))
    assert len(tasks) == 1 and tasks[0].status == 'submitted'


def test_workflow_claims_and_unknown_ids_are_rejected(db):
    session, _, _ = make_session(db)
    assert workflow_problems('I have sent your message.', session.session)
    assert workflow_problems('Your prescription has been approved.', session.session)
    assert workflow_problems('Your task is TSK-fake.', session.session)
    assert workflow_problems('No prescription has been approved.', session.session) == []


def test_emergency_clears_a_prepared_request_and_captures_it_for_staff(db):
    session, _, _ = make_session(db)
    tools_for(session, 'intake').prepare_workflow_request(PrepareWorkflowInput(kind='intake', payload={'reason': 'routine'}))
    reply = session.send('I have severe chest pain and cannot breathe.')
    assert '911' in reply and session.session.workflows.pending is None
    assert session.escalation_queue.tickets[0]['requested_action']


def test_workflow_feature_can_be_disabled_without_exposing_new_transfer_tools(db, monkeypatch):
    monkeypatch.setattr(settings, 'workflow_enabled', False)
    session, _, _ = make_session(db)
    schema = next(t for t in session.agents['supervisor'].tools if t['name'] == 'transfer_to_agent')
    assert 'refill' not in schema['description'].lower()
    assert session._agent('medication').name == 'supervisor'


def test_tools_after_handoff_are_skipped(db):
    session, _, _ = make_session(db, agent_script=[
        response(tool_use('route', 'transfer_to_agent', target='scheduling', reason='booking', summary='Appointment'),
                 tool_use('later', 'update_caller_details', first_name='ShouldNotRun')),
    ])
    outgoing = session.agents['supervisor']
    outgoing.respond(session.session)
    assert session.session.conversation.pending_handoff.target == 'scheduling'
    assert session.session.identity.claims.first_name is None
    results = outgoing.history[-1].results
    assert [(result.tool_call_id, result.is_error) for result in results] == [('route', False), ('later', True)]
