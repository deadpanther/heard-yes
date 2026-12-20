"""Behavioral proof for durable requests, immutable approvals, and external write recovery."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime, timedelta
from threading import Event

import pytest

from app.db.database import connect
from app.workflows.models import Actor, WorkflowError
from app.workflows.service import WorkflowService


class Hub:
    def __init__(self):
        self.calls = []

    def dispatch(self, connector_id, payload, idempotency_key):
        self.calls.append((connector_id, payload, idempotency_key))
        return {'provider': 'test', 'external_id': 'receipt-1', 'status': 'sandboxed', 'summary': 'No message sent.'}


def actor(role, clinic='clinic-a', session=None, patient=None):
    return Actor(id=role + '-person', clinic_id=clinic, role=role, session_id=session, patient_id=patient)


@pytest.fixture
def service(db):
    return WorkflowService(db, clinic_id='clinic-a', hub=Hub())


def communication(service, owner=None, consent=True):
    return service.submit(owner or actor('operator'), 'communication',
                          {'recipient': 'synthetic@example.test', 'body': 'Visit reminder', 'consent': consent})


def test_submit_persist_reopen_and_hide_session_bearer(service, db):
    caller = actor('caller', session='private-session-token', patient='patient-a')
    task = service.submit(caller, 'intake', {'reason': 'Annual visit'}, idempotency_key='turn-1')
    reopened = WorkflowService(db, clinic_id='clinic-a')
    restored = reopened.get(caller, task.id)
    assert restored.payload['reason'] == 'Annual visit'
    assert restored.session_id == 'private-session-token'
    assert 'private-session-token' not in restored.model_dump_json()
    assert restored.created_by.startswith('caller-') and restored.events == []
    assert len(reopened.get(actor('operator'), task.id).events) == 1


def test_same_idempotency_key_returns_same_request_and_rejects_different_content(service):
    caller = actor('caller', session='s', patient='p')
    first = service.submit(caller, 'refill', {'medication': 'Patient-reported medication', 'pharmacy': 'Reported pharmacy'},
                           idempotency_key='request-1')
    assert service.submit(caller, 'refill', first.payload, idempotency_key='request-1').id == first.id
    with pytest.raises(WorkflowError, match='different content'):
        service.submit(caller, 'refill', {'medication': 'Different medication', 'pharmacy': 'Reported pharmacy'},
                       idempotency_key='request-1')
    other = actor('caller', session='s2', patient='p')
    assert service.submit(other, 'refill', first.payload, idempotency_key='request-1').id != first.id


@pytest.mark.parametrize('intruder', [actor('operator', clinic='clinic-b'),
                                      actor('caller', session='other', patient='p'),
                                      actor('caller', session='s', patient='other-patient')])
def test_wrong_clinic_session_or_patient_cannot_read_a_request(service, intruder):
    task = service.submit(actor('caller', session='s', patient='p'), 'intake', {'reason': 'Annual visit'})
    with pytest.raises(WorkflowError) as failed:
        service.get(intruder, task.id)
    assert failed.value.status_code == 404
    if intruder.clinic_id == 'clinic-a':
        assert service.list(intruder) == []


def test_caller_cannot_bind_a_request_to_a_different_patient_or_session(service):
    caller = actor('caller', session='s', patient='p')
    for fields in ({'patient_id': 'other'}, {'session_id': 'other'}):
        with pytest.raises(WorkflowError) as failed:
            service.submit(caller, 'intake', {'reason': 'visit'}, **fields)
        assert failed.value.status_code == 403


@pytest.mark.parametrize('kind,payload', [
    ('documentation', {'encounter_reference': 'visit', 'draft': 'note'}),
    ('quality', {'concern': 'review everybody'}),
    ('medication_review', {'request': 'review', 'draft': 'clinical plan'}),
    ('medication_review', {'request': 'review', 'sources': ['trusted chart']}),
    ('medication_review', {'request': 'review', 'missing_information': ['staff note']}),
    ('results', {'request': 'results', 'clinician_explanation': 'interpretation'}),
])
def test_caller_cannot_author_clinical_or_operational_fields(service, kind, payload):
    with pytest.raises(WorkflowError) as failed:
        service.submit(actor('caller', session='s', patient='p'), kind, payload)
    assert failed.value.status_code == 403


def test_payload_schema_is_authoritative_and_extra_fields_are_rejected(service):
    with pytest.raises(WorkflowError) as failed:
        service.submit(actor('operator'), 'intake', {'reason': 'visit', 'approval': {'role': 'clinician'}})
    assert failed.value.status_code == 422
    with pytest.raises(WorkflowError):
        service.submit(actor('operator'), 'not-a-role', {'reason': 'visit'})


def test_communication_needs_consent_and_exact_approval(service):
    operator = actor('operator')
    task = communication(service, consent=False)
    with pytest.raises(WorkflowError, match='consent'):
        service.decide(operator, task.id, task.revision)
    with pytest.raises(WorkflowError, match='approval'):
        service.execute(operator, task.id, task.revision)
    task = service.revise(operator, task.id, task.revision, {**task.payload, 'consent': True})
    approved = service.decide(operator, task.id, task.revision)
    assert approved.approval.content_hash == approved.content_hash and approved.approval.revision == approved.revision
    completed = service.execute(operator, approved.id, approved.revision)
    assert completed.status == 'completed' and completed.receipt['status'] == 'sandboxed'
    assert len(service.hub.calls) == 1
    with pytest.raises(WorkflowError):
        service.execute(operator, completed.id, completed.revision)
    assert len(service.hub.calls) == 1


def test_revise_and_assignment_invalidate_a_previous_approval(service):
    operator = actor('operator')
    task = communication(service)
    approved = service.decide(operator, task.id, task.revision)
    changed = service.revise(operator, task.id, approved.revision, {**task.payload, 'body': 'Different message'})
    assert changed.approval is None and changed.content_hash != approved.content_hash
    with pytest.raises(WorkflowError):
        service.execute(operator, changed.id, approved.revision)
    assert changed.payload['consent'] is False  # consent covered the old text
    changed = service.revise(operator, changed.id, changed.revision, {**changed.payload, 'consent': True})
    approved = service.decide(operator, changed.id, changed.revision)
    assigned = service.assign(operator, changed.id, approved.revision, 'staff-person')
    assert assigned.status == 'in_review' and assigned.approval is None
    with pytest.raises(WorkflowError):
        service.execute(operator, assigned.id, assigned.revision)
    assert service.hub.calls == []


@pytest.mark.parametrize('role', ['caller', 'operator', 'nurse', 'admin', 'auditor'])
def test_only_clinician_can_approve_a_clinical_request(service, role):
    task = service.submit(actor('caller', session='s', patient='p'), 'refill',
                          {'medication': 'Patient-reported medication', 'pharmacy': 'Reported pharmacy'})
    reviewer = actor(role, session='s', patient='p')
    with pytest.raises(WorkflowError) as failed:
        service.decide(reviewer, task.id, task.revision)
    assert failed.value.status_code == 403
    approved = service.decide(actor('clinician'), task.id, task.revision)
    done = service.execute(actor('clinician'), task.id, approved.revision)
    assert done.receipt['status'] == 'reviewed'
    assert 'No prescription' in done.receipt['summary']
    assert service.hub.calls == []


def test_clinician_cannot_approve_unresolved_medication_information(service):
    task = service.submit(actor('clinician'), 'medication_review',
                          {'request': 'Review patient request', 'missing_information': ['Current allergy history']})
    with pytest.raises(WorkflowError, match='missing information'):
        service.decide(actor('clinician'), task.id, task.revision)


def test_caller_never_reads_staff_notes_or_clinical_drafts(service):
    caller = actor('caller', session='s', patient='p')
    task = service.submit(caller, 'medication_review', {'request': 'Review my medications'})
    changed = service.revise(actor('nurse'), task.id, task.revision,
                             {**task.payload, 'draft': 'For clinician only', 'sources': ['chart/version-1']},
                             note='Internal review note')
    service.decide(actor('clinician'), task.id, changed.revision, note='Private staff approval note')
    public = service.get(caller, task.id).model_dump_json()
    assert all(secret not in public for secret in ['For clinician only', 'chart/version-1', 'Internal review note',
                                                  'Private staff approval note'])


def test_auditor_can_inspect_but_cannot_mutate(service):
    task = communication(service)
    auditor = actor('auditor')
    assert service.get(auditor, task.id).events
    for action in (lambda: communication(service, auditor),
                   lambda: service.assign(auditor, task.id, task.revision, 'staff'),
                   lambda: service.revise(auditor, task.id, task.revision, task.payload),
                   lambda: service.cancel(auditor, task.id, task.revision)):
        with pytest.raises(WorkflowError) as failed:
            action()
        assert failed.value.status_code == 403


def test_external_uncertainty_is_durable_and_is_not_replayed(service, db):
    class LostResponse(Exception):
        uncertain = True

    class LostHub(Hub):
        def dispatch(self, *args):
            self.calls.append(args)
            raise LostResponse('Do not echo server patient data')

    service.hub = LostHub()
    task = communication(service)
    approved = service.decide(actor('operator'), task.id, task.revision)
    failed = service.execute(actor('operator'), task.id, approved.revision)
    assert failed.status == 'uncertain' and 'patient data' not in failed.model_dump_json()
    restored = WorkflowService(db, clinic_id='clinic-a', hub=service.hub)
    assert restored.get(actor('operator'), task.id).status == 'uncertain'
    with pytest.raises(WorkflowError):
        restored.execute(actor('operator'), task.id, failed.revision)
    assert len(service.hub.calls) == 1


def test_crash_after_a_durable_claim_expires_into_uncertain_without_a_retry(service, db):
    class Crash(BaseException):
        pass

    class CrashedHub(Hub):
        def dispatch(self, *args):
            self.calls.append(args)
            raise Crash()

    now = datetime(2026, 1, 1, tzinfo=UTC)
    service.clock = lambda: now
    service.hub = CrashedHub()
    task = communication(service)
    task = service.decide(actor('operator'), task.id, task.revision)
    with pytest.raises(Crash):
        service.execute(actor('operator'), task.id, task.revision)
    now += timedelta(seconds=1000)
    restored = WorkflowService(db, clinic_id='clinic-a', clock=lambda: now, hub=service.hub)
    task = restored.get(actor('operator'), task.id)
    assert task.status == 'uncertain'
    assert task.events[-1].action == 'execution_uncertain'
    assert len(service.hub.calls) == 1


def test_two_workers_cannot_dispatch_the_same_approved_revision(service, db):
    entered, release = Event(), Event()

    class WaitingHub(Hub):
        def dispatch(self, *args):
            self.calls.append(args)
            entered.set()
            assert release.wait(5)
            return {'provider': 'test', 'external_id': 'one', 'status': 'accepted', 'summary': 'Accepted only.'}

    service.hub = WaitingHub()
    task = communication(service)
    task = service.decide(actor('operator'), task.id, task.revision)
    other = WorkflowService(db, clinic_id='clinic-a', hub=service.hub)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(service.execute, actor('operator'), task.id, task.revision)
        assert entered.wait(5)
        try:
            assert other.get(actor('operator'), task.id).status == 'running'
            with pytest.raises(WorkflowError):
                other.execute(actor('operator'), task.id, task.revision)
        finally:
            release.set()
        assert future.result().status == 'completed'
    assert len(service.hub.calls) == 1


def test_chart_access_requires_clinical_staff_and_is_audited(service, db):
    with pytest.raises(WorkflowError) as failed:
        service.record_chart_access(actor('operator'), 'patient-a')
    assert failed.value.status_code == 403
    service.record_chart_access(actor('nurse'), 'patient-a')
    with closing(connect(db)) as conn:
        row = conn.execute('SELECT * FROM clinical_access_events').fetchone()
    assert row['actor_id'] == 'nurse-person' and row['patient_id'] == 'patient-a'


def test_manual_reconciliation_records_evidence_but_never_sends_again(service):
    class LostHub(Hub):
        def dispatch(self, *args):
            self.calls.append(args)
            raise TimeoutError()

    service.hub = LostHub()
    task = communication(service)
    task = service.decide(actor('operator'), task.id, task.revision)
    task = service.execute(actor('operator'), task.id, task.revision)
    with pytest.raises(WorkflowError, match='evidence'):
        service.reconcile(actor('operator'), task.id, task.revision, 'completed', '', '')
    done = service.reconcile(actor('operator'), task.id, task.revision, 'completed',
                             'provider-receipt-verified-by-staff', 'Checked the provider console and recipient status.')
    assert done.status == 'completed' and done.receipt['status'] == 'manually_reconciled'
    assert done.approval is None and len(service.hub.calls) == 1
    assert service.get(actor('operator'), done.id).events[-1].action == 'manually_reconciled_completed'


@pytest.mark.parametrize('role', ['operator', 'auditor'])
def test_limited_staff_views_preserve_only_original_request_not_chart_derived_revisions(service, role):
    caller = actor('caller', session='s', patient='p')
    task = service.submit(caller, 'medication_review', {'request': 'Patient-reported request'})
    revised = service.revise(actor('nurse'), task.id, task.revision, {
        'request': 'Chart-derived diagnosis and treatment history', 'draft': 'Confidential clinician draft',
        'sources': ['Confidential chart source'], 'missing_information': [],
    }, note='Confidential chart-derived review note')
    approved = service.decide(actor('clinician'), task.id, revised.revision, note='Confidential clinical approval')
    service.execute(actor('clinician'), task.id, approved.revision)
    detail = service.get(actor(role), task.id)
    assert detail.payload['request'] == 'Patient-reported request'
    public = detail.model_dump_json() + ''.join(t.model_dump_json() for t in service.list(actor(role)))
    for secret in ['Chart-derived diagnosis', 'Confidential clinician draft', 'Confidential chart source',
                   'Confidential chart-derived review note', 'Confidential clinical approval']:
        assert secret not in public
    assert service.get(actor('nurse'), task.id).payload['draft'] == 'Confidential clinician draft'


def test_operator_assignment_response_cannot_release_a_clinician_authored_documentation_task(service):
    task = service.submit(actor('clinician'), 'documentation', {
        'encounter_reference': 'Private chart encounter', 'draft': 'Confidential encounter note',
        'sources': ['Private source reference']}, title='Sensitive chart-derived title')
    assigned = service.assign(actor('operator'), task.id, task.revision, 'reviewer')
    public = assigned.model_dump_json()
    assert assigned.payload == {} and assigned.title == 'Documentation request'
    assert 'Confidential' not in public and 'Private chart' not in public and 'Sensitive chart' not in public


def test_caller_does_not_see_staff_revisions_even_when_original_request_field_was_changed(service):
    caller = actor('caller', session='s', patient='p')
    task = service.submit(caller, 'results', {'request': 'Please review my result'})
    service.revise(actor('nurse'), task.id, task.revision, {'request': 'Private result interpretation',
                   'clinician_explanation': 'Not yet released to the patient'})
    detail = service.get(caller, task.id)
    assert detail.payload['request'] == 'Please review my result'
    assert 'Private result' not in detail.model_dump_json()
