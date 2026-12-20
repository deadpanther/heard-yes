"""Hospitality and education starters use real booking/request paths with scripted models."""
import json
from contextlib import closing
from dataclasses import replace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.agent.identity import verify_patient
from app.agent.registry import agent_catalog, workflow_role
from app.agent.normalize import normalize_for_speech
from app.agent.state import SchedulingState, Transaction
from app.agent.verifier import check_reply
from app.agent.tools.base import ToolError
from app.business.compiler import compile_pack, default_pack
from app.business.legacy import export_catalog
from app.core.checks import ehr_errors
from app.core.config import Settings, settings
from app.api.routes import workflows
from app.db.database import bind_ehr_source, connect, init_db
from app.db.seed import seed
from app.profile_ids import ProfileId
from app.profiles import active, profiles
from app.workflows.models import Actor, WorkflowError
from app.workflows.service import WorkflowService
from app.workflows.auth import StaffIdentityStore
from tests.helpers import make_orchestrator, make_session, response, text, tool_use, triaged
from tests.profile_baseline import FIXED, pinned_clock
from tests.test_salon_profile import leaks

DOMAINS = ['restaurant', 'bar', 'school', 'university']
CONTACT = dict(first_name='Alex', last_name='Morgan', phone='4155550142')
KINDS = {'intake', 'communication', 'billing', 'knowledge', 'waitlist'}


@pytest.fixture(params=DOMAINS)
def business(request, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, 'business_profile', request.param)
    path = tmp_path / 'service.db'
    monkeypatch.setattr(settings, 'database_path', str(path))
    init_db(path, seed_mock=False)
    with closing(connect(path)) as conn:
        seed(conn, today=FIXED.date())
        conn.commit()
    with pinned_clock():
        yield path, active()


def test_domains_are_registered_and_validate_only_the_supported_booking_backend():
    assert set(profiles()) == set(ProfileId)
    for domain in DOMAINS:
        assert not ehr_errors(Settings(business_profile=domain))
        assert any('SQLite' in e for e in ehr_errors(Settings(business_profile=domain, ehr_backend='fhir')))


def assert_confirmation_succeeded(client, tool_id, action):
    results = [block for call in client.calls for message in call['messages']
               if isinstance(message.get('content'), list) for block in message['content']
               if isinstance(block, dict) and block.get('type') == 'tool_result' and block['tool_use_id'] == tool_id]
    assert results, 'The model never received the confirmation result'
    assert all(not result['is_error'] for result in results), results
    assert all(json.loads(result['content'])['done'] == action for result in results)
    return [json.loads(result['content']) for result in results]


def test_verified_contact_books_and_cancels_with_readback_and_verified_ledger(business, caplog):
    db, profile = business
    provider = profile.providers[0]
    orch, state = make_orchestrator(db, clock=lambda: FIXED)
    verify_patient(state.identity, 'Alex', 'Morgan', None, db_path=db, phone=CONTACT['phone'])
    slot = orch.next_available(doc_id=provider['doc_id'], limit=1)[0]['start_time']
    session, client, _ = make_session(db, [
        response(tool_use('v', 'verify_patient', **CONTACT),
                 tool_use('p', 'prepare_booking', doc_id=provider['doc_id'], start_time=slot, reason=provider['specialty'])),
        response(text('Shall I book it?')), response(tool_use('c', 'confirm_pending_action')),
        response(text('Done.')), response(text('Great.')),
    ], [triaged(first_name='Alex', last_name='Morgan'), triaged(confirms_pending='yes'),
        triaged(intents=['cancel_appointment']), triaged(intents=['cancel_appointment'], confirms_pending='yes')],
        clock=lambda: FIXED)
    first = session.send('Arrange the first appointment for Alex Morgan, 415 555 0142.')
    assert 'Shall I book it?' in first and provider['doc_name'] in first
    assert profile.booking_notice in first
    assert not session.session.scheduling.ledger
    booked = session.send('Yes.')
    assert profile.booking_notice in booked
    assert_confirmation_succeeded(client, 'c', 'book')
    app_id = session.session.scheduling.ledger[-1].app_id
    client.script += [response(tool_use('x', 'prepare_cancellation', app_id=app_id)), response(text('Cancel it?')),
                      response(tool_use('y', 'confirm_pending_action')), response(text('Done.')), response(text('Great.'))]
    readback = session.send('Cancel that appointment.')
    assert 'cancel' in readback.lower() and provider['doc_name'] in readback
    cancelled = session.send('Yes, cancel it.')
    assert [entry.verified for entry in session.session.scheduling.ledger] == [True, True]
    assert not any('Tool confirm_pending_action failed' in record.getMessage() for record in caplog.records)
    sent = [json.dumps({'system': c['system'], 'tools': c['tools'], 'messages': c['messages']}, default=str) for c in client.calls]
    assert leaks(first, booked, readback, cancelled, *sent) == []


def test_booking_and_reschedule_return_successful_tool_results_and_visit_preparation(business, caplog):
    db, profile = business
    provider = profile.providers[0]
    orch, state = make_orchestrator(db, clock=lambda: FIXED)
    verify_patient(state.identity, 'Alex', 'Morgan', None, db_path=db, phone=CONTACT['phone'])
    slot = orch.next_available(doc_id=provider['doc_id'], limit=1)[0]['start_time']
    session, client, triage = make_session(db, [
        response(tool_use('v', 'verify_patient', **CONTACT), tool_use('p', 'prepare_booking',
                 doc_id=provider['doc_id'], start_time=slot)), response(text('Shall I book it?')),
        response(tool_use('book-confirm', 'confirm_pending_action')), response(text('Done.')), response(text('Great.')),
    ], [triaged(first_name='Alex', last_name='Morgan'), triaged(confirms_pending='yes')], clock=lambda: FIXED)
    session.send('Arrange the first appointment for Alex Morgan, 415 555 0142.')
    session.send('Yes.')
    app_id = session.session.scheduling.ledger[-1].app_id
    later = session.orchestrator.next_available(doc_id=provider['doc_id'], limit=1)[0]['start_time']
    client.script = [response(tool_use('move', 'prepare_reschedule', app_id=app_id, new_start_time=later)),
                     response(text('Shall I move it?')), response(tool_use('move-confirm', 'confirm_pending_action')),
                     response(text('Done.')), response(text('Great.'))]
    triage.results = [triaged(intents=['modify_appointment']), triaged(intents=['modify_appointment'], confirms_pending='yes')]
    readback = session.send('Move that appointment to ' + later)
    assert profile.booking_notice in readback
    reply = session.send('Yes, move it.')
    assert profile.booking_notice in reply
    for tool_id, action in [('book-confirm', 'book'), ('move-confirm', 'reschedule')]:
        results = assert_confirmation_succeeded(client, tool_id, action)
        assert all(profile.locations[next(iter(profile.locations))]['address'] in r['visit_prep'] for r in results)
    assert [entry.verified for entry in session.session.scheduling.ledger] == [True, True]
    assert not any('Tool confirm_pending_action failed' in record.getMessage() for record in caplog.records)


def test_incomplete_visit_preparation_is_rejected_before_a_profile_can_run(business):
    _, profile = business
    with pytest.raises(ValueError, match='visit preparation'):
        replace(profile, policies={})


def test_school_visitor_name_is_not_mistaken_for_a_second_staff_member():
    profile = profiles()['school']
    first = profile.providers[0]
    confirmation = f"You're booked with {first['doc_name']} on 2026-11-10T09:00. Your appointment ID is APT-10001."
    state = SchedulingState(known_times={'09:00'}, ledger=[Transaction(kind='book', app_id='APT-10001', patient_id='SCHOOL-CUS-1',
        doc_id=first['doc_id'], start_time='2026-11-10T09:00', location=next(iter(profile.locations)),
        expected_status='scheduled', turn=1, confirmation=confirmation, verified=True)])
    assert check_reply(normalize_for_speech('Sam Rivera, ' + confirmation), state, 1,
                       tuple(p['doc_name'] for p in profile.providers)) == []
    assert check_reply(normalize_for_speech('Alex Morgan, ' + confirmation), state, 1,
                       tuple(p['doc_name'] for p in profile.providers)) == []


def test_intake_records_contact_details_after_a_later_confirmation(business):
    db, profile = business
    details = {'party_size': '4', 'preferred_time': 'Saturday evening'} if profile.id in {'restaurant', 'bar'} else {'purpose': 'Public campus tour', 'accessibility': 'Step-free route'}
    session, _, _ = make_session(db, [
        response(tool_use('v', 'verify_patient', **CONTACT), tool_use('p', 'prepare_workflow_request',
                 kind='intake', payload={'reason': 'Visit request', 'answers': details})),
        response(text('Shall I record it?')), response(tool_use('c', 'confirm_workflow_request')),
        response(text('Anything else?')),
    ], [triaged(intents=['intake'], first_name='Alex', last_name='Morgan'), triaged(intents=['intake'], confirms_pending='yes')], clock=lambda: FIXED)
    first = session.send('This is Alex Morgan, 415 555 0142. Record these visit details: ' + json.dumps(details))
    assert 'confirm' in first.lower() or 'record' in first.lower()
    actor = Actor(id='staff', role='operator')
    service = WorkflowService(db)
    assert not service.list(actor)
    session.send('Yes, record it.')
    tasks = service.list(actor)
    assert len(tasks) == 1 and tasks[0].payload['answers'] == details and tasks[0].approval is None


def test_roles_identity_and_staff_workflows_stay_nonclinical(business):
    db, profile = business
    assert profile.workflow_kinds == KINDS
    assert workflow_role(['refill_request']) is None
    assert {row['id'] for row in agent_catalog()} == {'supervisor', 'scheduling', *profile.roles}
    session, _, _ = make_session(db, clock=lambda: FIXED)
    assert not leaks(session.agents['supervisor'].system_prompt)
    assert 'exploring (' not in session.agents['scheduling'].system_prompt
    tool = next(t for t in session.agents['scheduling'].tools if t['name'] == 'verify_patient')
    assert set(tool['input_schema']['properties']) == {'first_name', 'last_name', 'phone'}
    _, state = make_orchestrator(db, clock=lambda: FIXED)
    with pytest.raises(ToolError, match='No record matches'):
        verify_patient(state.identity, 'Alex', 'Morgan', None, db_path=db, phone='4155550199')
    service = WorkflowService(db)
    for kind in ['refill', 'records', 'documentation', 'medication_review', 'results', 'monitoring', 'referral', 'quality']:
        with pytest.raises(WorkflowError) as error:
            service.submit(Actor(id='admin', role='admin'), kind, {})
        assert error.value.status_code == 403


def test_authenticated_platform_and_direct_api_enforce_profile_scope(business, monkeypatch):
    db, _ = business
    monkeypatch.setattr(settings, 'clinic_id', 'default')
    monkeypatch.setattr(settings, 'medication_workbench_enabled', True)
    token = StaffIdentityStore(db).create_user('profile-admin', 'admin', 'default')[1]
    app = FastAPI()
    app.include_router(workflows.router)
    app.state.workflows = WorkflowService(db)
    h = {'Authorization': 'Bearer ' + token}
    with TestClient(app) as client:
        platform = client.get('/staff/platform', headers=h)
        assert platform.status_code == 200
        data = platform.json()
        assert set(data['task_kinds']) == KINDS
        assert data['features']['medication_workbench'] is False
        assert len(data['agents']) == 7
        response = client.post('/staff/workflows', headers=h, json={'kind': 'refill', 'payload': {'medication': 'x', 'pharmacy': 'y'}})
        assert response.status_code == 403
        assert client.get('/staff/clinical/contact', headers=h).status_code == 404


@pytest.mark.parametrize('domain', DOMAINS)
def test_offline_export_includes_the_same_domain_and_only_enabled_request_kinds(domain):
    catalog = export_catalog(domain)
    data = catalog.as_dict()
    assert data['profile'] == domain and set(data['caller_kinds']) == KINDS
    plan = compile_pack(default_pack(catalog), catalog).as_dict()
    assert not plan['executable'] and plan['profile'] == domain
    assert len(plan['views']['recipes']) == 5
    assert data['capabilities']['communication.send']['actor_roles'] == ['operator', 'admin']


def test_disabled_preexisting_work_cannot_be_listed_read_or_executed(db, monkeypatch):
    actor = Actor(id='clinician', role='clinician')
    task = WorkflowService(db).submit(actor, 'refill', {'medication': 'synthetic', 'pharmacy': 'synthetic'})
    monkeypatch.setattr(settings, 'business_profile', 'school')
    service = WorkflowService(db)
    assert not service.list(actor)
    for operation in [lambda: service.get(actor, task.id), lambda: service.execute(actor, task.id, 1)]:
        with pytest.raises(WorkflowError) as error:
            operation()
        assert error.value.status_code == 404


def test_new_domain_store_cannot_be_rebound_to_another_business(business):
    db, profile = business
    empty = db.with_name('bound.db')
    init_db(empty, seed_mock=False)
    bind_ehr_source('sqlite|' + profile.id, empty)
    with pytest.raises(RuntimeError, match='another EHR source'):
        bind_ehr_source('sqlite|salon', empty)
