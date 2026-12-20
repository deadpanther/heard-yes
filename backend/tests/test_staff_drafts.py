from contextlib import closing

import pytest

from app.db.database import connect
from app.workflows.drafts import ReviewPacket, StaffDraftService
from app.workflows.models import Actor, WorkflowError
from app.workflows.service import WorkflowService


class Model:
    def __init__(self, factory):
        self.factory = factory
        self.calls = []

    def structured(self, system, prompt, schema):
        self.calls.append((system, prompt))
        return self.factory(prompt)


def test_staff_packet_is_cited_unsaved_and_cannot_approve_task(db):
    service = WorkflowService(db)
    operator = Actor(id='operator', role='operator')
    task = service.submit(operator, 'intake', {'reason': 'annual visit'})
    source = f'workflow:{task.id}@{task.revision}'
    model = Model(lambda _: ReviewPacket(summary='The caller requests an annual visit.', source_references=[source],
                                        suggested_next_step='Review the intake facts.'))
    packet = StaffDraftService(service, None, lambda _: model).prepare(operator, task.id, task.revision)
    assert packet['persisted'] is False and packet['agent_id'] == 'intake'
    unchanged = service.get(operator, task.id)
    assert unchanged.revision == task.revision and unchanged.approval is None and unchanged.status == 'submitted'
    with closing(connect(db)) as conn:
        row = conn.execute('SELECT outcome,actor_id FROM workflow_agent_runs').fetchone()
        assert tuple(row) == ('draft_prepared', 'operator')


def test_unsupported_citation_and_stale_revision_fail(db):
    service = WorkflowService(db)
    actor = Actor(id='op', role='operator')
    task = service.submit(actor, 'intake', {'reason': 'visit'})
    model = Model(lambda _: ReviewPacket(summary='Summary.', source_references=['fake-source'], suggested_next_step='Review.'))
    with pytest.raises(WorkflowError, match='unsupported source'):
        StaffDraftService(service, None, lambda _: model).prepare(actor, task.id, task.revision)
    with pytest.raises(WorkflowError, match='Refresh'):
        StaffDraftService(service, None, lambda _: model).prepare(actor, task.id, task.revision + 1)


def test_patient_and_legacy_operator_cannot_draft_clinical_review(db):
    service = WorkflowService(db)
    clinician = Actor(id='doctor', role='clinician')
    task = service.submit(clinician, 'medication_review', {'request': 'review patient-reported list'})
    drafts = StaffDraftService(service, None, lambda _: pytest.fail('must not call model'))
    for actor in (Actor(id='caller', role='caller', session_id='s'), Actor(id='legacy-operator', role='operator')):
        with pytest.raises(WorkflowError) as rejected:
            drafts.prepare(actor, task.id, task.revision)
        assert rejected.value.status_code == 403


def test_missing_chart_is_explicit_in_clinician_packet(db):
    service = WorkflowService(db)
    doctor = Actor(id='doctor', role='clinician')
    task = service.submit(doctor, 'medication_review', {'request': 'review list'}, patient_id='PAT-1001')
    model = Model(lambda _: ReviewPacket(summary='The medication request needs clinician review.', suggested_next_step='Obtain the source chart.'))
    packet = StaffDraftService(service, None, lambda _: model).prepare(doctor, task.id, task.revision)
    assert any('unavailable' in x for x in packet['missing_information'])
    assert 'no medicine' not in packet['summary'].lower()


def test_workflow_changed_during_generation_rejects_packet(db):
    service = WorkflowService(db)
    actor = Actor(id='op', role='operator')
    task = service.submit(actor, 'intake', {'reason': 'visit'})

    def change(_):
        service.revise(actor, task.id, task.revision, {'reason': 'different visit'})
        return ReviewPacket(summary='Stale draft.', suggested_next_step='Review.')

    with pytest.raises(WorkflowError, match='changed while'):
        StaffDraftService(service, None, lambda _: Model(change)).prepare(actor, task.id, task.revision)


def test_app_database_cannot_be_rebound_to_another_clinic(db):
    from app.workflows.bootstrap import bind_clinic
    bind_clinic('default', db)
    bind_clinic('default', db)
    with pytest.raises(RuntimeError, match='another clinic'):
        bind_clinic('another', db)
