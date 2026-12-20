"""Reconcile synthetic source records through real storage, auth, revisions and review routes."""
import json
import sqlite3
from contextlib import closing
from datetime import datetime

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.middleware import RequestContext
from app.api.routes import medications, workflows
from app.clinical.chart import initialize_synthetic_chart, reader_from_ehr
from app.core.config import settings
from app.db.database import connect
from app.ehr.sqlite import SqliteEhr
from app.ehr.fhir.adapter import FhirEhr
from app.ehr.fhir.client import FhirClient
from app.clinical.medications import MedicationWorkbench, REQUIRED_TYPES
from app.workflows.auth import StaffIdentityStore
from app.workflows.models import Actor, WorkflowError
from app.workflows.service import WorkflowService
from tests.fhir_fake import BASE, ID_SYSTEM, FakeFhir, outcome

PATIENT = 'PAT-1001'


@pytest.fixture
def clinic(db, monkeypatch):
    monkeypatch.setattr(settings, 'database_path', str(db))
    monkeypatch.setattr(settings, 'medication_workbench_enabled', True)
    monkeypatch.setattr(settings, 'workflow_enabled', True)
    monkeypatch.setattr(settings, 'staff_api_token', None)
    initialize_synthetic_chart(db)
    with closing(connect(db)) as conn, conn:
        conn.executemany('INSERT INTO clinical_resource_coverage VALUES (?,?)',
                         [(PATIENT, kind) for kind in ('MedicationRequest', 'MedicationStatement', 'AllergyIntolerance')])
        for kind, rid, concept in [('MedicationRequest', 'med-1', 'Synthetic medication A'),
                                   ('MedicationStatement', 'med-2', 'Synthetic medication B'),
                                   ('AllergyIntolerance', 'allergy-1', 'Synthetic allergy')]:
            field = 'patient' if kind == 'AllergyIntolerance' else 'subject'
            name = 'code' if kind == 'AllergyIntolerance' else 'medicationCodeableConcept'
            resource = {'resourceType': kind, 'id': rid, field: {'reference': f'Patient/{PATIENT}'},
                        'meta': {'versionId': '1'}, 'status': 'active', name: {'text': concept}}
            if kind == 'AllergyIntolerance':
                resource.pop('status')
                resource.update(clinicalStatus={'coding': [{'code': 'active'}]},
                                verificationStatus={'coding': [{'code': 'confirmed'}]})
            conn.execute('INSERT INTO clinical_resources VALUES (?,?,?,?)', (PATIENT, kind, rid, json.dumps(resource)))
    reader = reader_from_ehr(SqliteEhr(db))
    service = WorkflowService(db, chart_reader=reader)
    store = StaffIdentityStore(db)
    tokens = {role: store.create_user(role, role, 'default')[1] for role in ['nurse', 'clinician', 'operator', 'auditor', 'admin']}
    tokens['other'] = store.create_user('other', 'clinician', 'other')[1]
    app = FastAPI()
    app.add_middleware(RequestContext)
    app.include_router(workflows.router)
    app.include_router(medications.router)
    app.state.workflows, app.state.ehr = service, reader.ehr
    task = service.submit(Actor(id='op', role='operator'), 'medication_review',
                          {'request': 'Compare the patient-reported list'}, patient_id=PATIENT)
    return TestClient(app), tokens, service, task, reader


def headers(clinic, role='clinician'):
    return {'Authorization': 'Bearer ' + clinic[1][role]}


def capture(clinic):
    client, _, _, task, _ = clinic
    response = client.post(f'/staff/workflows/{task.id}/medication-snapshot', headers=headers(clinic, 'nurse'),
                           json={'revision': task.revision})
    assert response.status_code == 200, response.text
    return response.json()


def review(clinic, snapshot, **changes):
    return {'snapshot_id': snapshot['id'], 'reviews': [
        {'source_reference': item['source_reference'], 'disposition': 'taking_as_listed'}
        for item in snapshot['medications'] if item['review_required']], 'reported_additions': ['Patient-reported item without a chart match'],
        'allergies_reviewed': True, **changes}


def revise(clinic, reconciliation):
    client, _, _, task, _ = clinic
    response = client.post(f'/staff/workflows/{task.id}/revise', headers=headers(clinic, 'nurse'),
        json={'revision': task.revision, 'payload': {**task.payload, 'reconciliation': reconciliation}})
    assert response.status_code == 200, response.text
    return response.json()


def approve(clinic, task):
    return clinic[0].post(f"/staff/workflows/{task['id']}/decision", headers=headers(clinic),
                         json={'revision': task['revision'], 'decision': 'approve'})


def test_full_reconciliation_survives_restart_and_never_writes_ehr_or_dispatches(clinic, db):
    snapshot = capture(clinic)
    assert snapshot['unavailable'] == [] and snapshot['issues'] == []
    assert snapshot['medications'][0]['source_reference'] == 'MedicationRequest/med-1@1'
    assert snapshot['allergies'][0]['label'] == 'Synthetic allergy'
    with closing(connect(db)) as conn:
        before = conn.execute('SELECT resource_json FROM clinical_resources ORDER BY resource_id').fetchall()
    revised = revise(clinic, review(clinic, snapshot))
    approved = approve(clinic, revised)
    assert approved.status_code == 200
    restored = WorkflowService(db, chart_reader=clinic[4])
    doctor = Actor(id='clinician', role='clinician')
    done = restored.execute(doctor, revised['id'], approved.json()['revision'])
    assert done.status == 'completed' and done.receipt['status'] == 'reviewed'
    assert 'No prescription was signed or transmitted' in done.receipt['summary']
    assert restored.hub is None
    with closing(connect(db)) as conn:
        assert conn.execute('SELECT resource_json FROM clinical_resources ORDER BY resource_id').fetchall() == before
        assert conn.execute('SELECT COUNT(*) FROM medication_snapshots').fetchone()[0] == 1
        assert conn.execute('SELECT COUNT(*) FROM clinical_access_events').fetchone()[0] == 3
    shown = clinic[0].get(f"/staff/workflows/{revised['id']}", headers=headers(clinic, 'operator')).json()['payload']
    assert shown['request'] == 'Compare the patient-reported list'
    assert 'reconciliation' not in shown and 'Synthetic medication' not in json.dumps(shown)


@pytest.mark.parametrize('role,status', [('operator', 403), ('admin', 403), ('auditor', 403), ('other', 404)])
def test_medication_capture_requires_clinical_role_and_matching_clinic(clinic, role, status):
    path = f'/staff/workflows/{clinic[3].id}/medication-snapshot'
    assert clinic[0].post(path, headers=headers(clinic, role), json={'revision': 1}).status_code == status
    assert clinic[0].post(path, json={'revision': 1}).status_code == 401


@pytest.mark.parametrize('problem', ['missing', 'duplicate', 'foreign', 'unresolved', 'allergies'])
def test_generic_approval_route_cannot_bypass_incomplete_reconciliation(clinic, problem):
    snapshot = capture(clinic)
    payload = review(clinic, snapshot)
    if problem == 'missing':
        payload['reviews'].pop()
    elif problem == 'duplicate':
        payload['reviews'].append(payload['reviews'][0])
    elif problem == 'foreign':
        payload['reviews'][0]['source_reference'] = 'MedicationRequest/foreign@1'
    elif problem == 'unresolved':
        payload['reviews'][0]['disposition'] = 'needs_clarification'
    else:
        payload['allergies_reviewed'] = False
    task = revise(clinic, payload)
    response = approve(clinic, task)
    assert response.status_code == 422
    unchanged = clinic[2].get(Actor(id='clinician', role='clinician'), task['id'])
    assert unchanged.revision == task['revision'] and unchanged.approval is None


@pytest.mark.parametrize('stage', ['approval', 'completion'])
@pytest.mark.parametrize('change', ['version', 'unversioned_content', 'coverage'])
def test_changed_or_unavailable_sources_block_approval_and_completion(clinic, db, stage, change):
    if change == 'unversioned_content':
        with closing(connect(db)) as conn, conn:
            conn.execute("UPDATE clinical_resources SET resource_json=json_remove(resource_json,'$.meta')")
    task = revise(clinic, review(clinic, capture(clinic)))
    if stage == 'completion':
        task = approve(clinic, task).json()
    with closing(connect(db)) as conn, conn:
        if change == 'version':
            conn.execute("UPDATE clinical_resources SET resource_json=json_set(resource_json,'$.meta.versionId','2') WHERE resource_id='med-1'")
        elif change == 'unversioned_content':
            conn.execute("UPDATE clinical_resources SET resource_json=json_set(resource_json,'$.status','stopped') WHERE resource_id='med-1'")
        else:
            conn.execute("DELETE FROM clinical_resource_coverage WHERE resource_type='AllergyIntolerance'")
    response = approve(clinic, task) if stage == 'approval' else clinic[0].post(
        f"/staff/workflows/{task['id']}/execute", headers=headers(clinic), json={'revision': task['revision']})
    assert response.status_code == 409 and 'sources changed' in response.json()['detail']
    current = clinic[2].get(Actor(id='clinician', role='clinician'), task['id'])
    assert current.revision == task['revision'] and current.status == task['status']


def test_unknown_coverage_cannot_be_attested_as_no_allergies(clinic, db):
    with closing(connect(db)) as conn, conn:
        conn.execute("DELETE FROM clinical_resource_coverage WHERE resource_type='AllergyIntolerance'")
    snapshot = capture(clinic)
    assert snapshot['unavailable'] == ['AllergyIntolerance']
    assert approve(clinic, revise(clinic, review(clinic, snapshot))).status_code == 422


def test_cross_task_forgery_and_no_reader_fail_closed(clinic, db):
    snapshot = capture(clinic)
    other = clinic[2].submit(Actor(id='doctor', role='clinician'), 'medication_review', {'request': 'Another task'}, patient_id=PATIENT)
    payload = {**other.payload, 'reconciliation': review(clinic, snapshot)}
    doctor = Actor(id='doctor', role='clinician')
    other = clinic[2].revise(doctor, other.id, other.revision, payload)
    with pytest.raises(WorkflowError, match='exact request'):
        clinic[2].decide(doctor, other.id, other.revision)
    task = revise(clinic, review(clinic, snapshot))
    with pytest.raises(WorkflowError, match='source is unavailable'):
        WorkflowService(db).decide(doctor, task['id'], task['revision'])


def test_changed_revision_during_source_read_cannot_be_approved(clinic):
    snapshot = capture(clinic)
    task = revise(clinic, review(clinic, snapshot))
    doctor = Actor(id='doctor', role='clinician')
    service, reader = clinic[2], clinic[4]

    class ConcurrentReader:
        def read(self, patient, **kwargs):
            # This real write would lock/fail if source I/O held a write transaction.
            service.revise(doctor, task['id'], task['revision'], {**task['payload'], 'draft': 'Changed during read'})
            return reader.read(patient, **kwargs)

    service.chart_reader = ConcurrentReader()
    with pytest.raises(WorkflowError, match='changed'):
        service.decide(doctor, task['id'], task['revision'])
    assert service.get(doctor, task['id']).approval is None


def test_edits_clear_approval_and_nurse_cannot_approve(clinic):
    snapshot = capture(clinic)
    task = revise(clinic, review(clinic, snapshot))
    assert clinic[0].post(f"/staff/workflows/{task['id']}/decision", headers=headers(clinic, 'nurse'),
                          json={'revision': task['revision'], 'decision': 'approve'}).status_code == 403
    task = approve(clinic, task).json()
    response = clinic[0].post(f"/staff/workflows/{task['id']}/revise", headers=headers(clinic, 'nurse'),
        json={'revision': task['revision'], 'payload': {**task['payload'], 'draft': 'Updated clinical note'}})
    assert response.status_code == 200 and response.json()['approval'] is None
    assert response.json()['status'] == 'in_review'


def test_feature_flags_disable_capture_and_protected_review(clinic, monkeypatch):
    task = revise(clinic, review(clinic, capture(clinic)))
    monkeypatch.setattr(settings, 'medication_workbench_enabled', False)
    assert approve(clinic, task).status_code == 404
    assert clinic[0].post(f"/staff/workflows/{task['id']}/medication-snapshot", headers=headers(clinic),
                          json={'revision': task['revision']}).status_code == 404

    monkeypatch.setattr(settings, 'medication_workbench_enabled', True)
    monkeypatch.setattr(settings, 'workflow_enabled', False)
    assert clinic[0].post(f"/staff/workflows/{task['id']}/medication-snapshot", headers=headers(clinic),
                          json={'revision': task['revision']}).status_code == 404


def test_saved_evidence_is_exact_read_only_and_available_after_completion(clinic, db, monkeypatch):
    snapshot = capture(clinic)
    reconciliation = review(clinic, snapshot)
    reconciliation['reviews'][0].update(disposition='reports_not_taking', patient_report='Patient described a discrepancy.')
    task = revise(clinic, reconciliation)
    task = approve(clinic, task).json()
    task = clinic[0].post(f"/staff/workflows/{task['id']}/execute", headers=headers(clinic), json={'revision': task['revision']}).json()
    monkeypatch.setattr(clinic[4], 'read', lambda *a, **kw: pytest.fail('History reads must not contact the EHR'))
    path = f"/staff/workflows/{task['id']}/medication-snapshot?revision={task['revision']}"
    response = clinic[0].get(path, headers=headers(clinic))
    assert response.status_code == 200
    evidence = response.json()
    assert evidence['snapshot'] == snapshot and evidence['revision'] == task['revision']
    assert evidence['reconciliation']['reviews'][0]['patient_report'] == 'Patient described a discrepancy.'
    for role, status in [('operator', 403), ('admin', 403), ('auditor', 403), ('other', 404)]:
        assert clinic[0].get(path, headers=headers(clinic, role)).status_code == status
    assert clinic[0].get(path.replace(f"revision={task['revision']}", 'revision=1'), headers=headers(clinic)).status_code == 409
    monkeypatch.setattr(settings, 'medication_workbench_enabled', False)
    assert clinic[0].get(path, headers=headers(clinic, 'nurse')).status_code == 200
    with closing(connect(db)) as conn:
        assert conn.execute('SELECT COUNT(*) FROM medication_snapshots').fetchone()[0] == 1
    StaffIdentityStore(db).revoke('clinician', 'default')
    assert clinic[0].get(path, headers=headers(clinic)).status_code == 401


def test_snapshots_cannot_be_updated_and_unchanged_captures_reuse_evidence(clinic, db):
    first, second = capture(clinic), capture(clinic)
    assert first == second
    with closing(connect(db)) as conn, conn:
        assert conn.execute('SELECT COUNT(*) FROM medication_snapshots').fetchone()[0] == 1
        with pytest.raises(sqlite3.IntegrityError, match='cannot be updated'):
            conn.execute("UPDATE medication_snapshots SET source_hash='forged' WHERE id=?", (first['id'],))


def test_unapproved_execution_does_not_read_chart_or_misreport_missing_evidence(clinic, db):
    snapshot = capture(clinic)
    task = revise(clinic, review(clinic, snapshot, allergies_reviewed=False))
    response = clinic[0].post(f"/staff/workflows/{task['id']}/execute", headers=headers(clinic), json={'revision': task['revision']})
    assert response.status_code == 409 and 'Execution requires approval' in response.json()['detail']
    with closing(connect(db)) as conn:
        assert conn.execute('SELECT COUNT(*) FROM clinical_access_events').fetchone()[0] == 1


@pytest.fixture
def fhir_medications(db, monkeypatch):
    from fhir.resources.R4B import get_fhir_model_class
    monkeypatch.setattr(settings, 'medication_workbench_enabled', True)
    fake = FakeFhir(datetime.now(), page_size=1)
    matches = fake._matches
    def match(kind, resource, query):
        if kind in REQUIRED_TYPES:
            key = 'patient' if kind == 'AllergyIntolerance' else 'subject'
            return resource.get(key, {}).get('reference') in query.get('patient', [])
        return matches(kind, resource, query)
    fake._matches = match
    for resource in [
        {'resourceType': 'MedicationRequest', 'id': 'reference-med', 'status': 'active', 'intent': 'order',
         'subject': {'reference': 'Patient/pat1'}, 'medicationReference': {'reference': 'Medication/synthetic', 'display': 'Synthetic referenced medication'},
         'dosageInstruction': [{'text': 'Synthetic source instructions'}]},
        {'resourceType': 'MedicationStatement', 'id': 'statement-med', 'status': 'active',
         'subject': {'reference': 'Patient/pat1'}, 'medicationCodeableConcept': {'text': 'Synthetic reported medication'}},
        {'resourceType': 'AllergyIntolerance', 'id': 'allergy', 'patient': {'reference': 'Patient/pat1'},
         'clinicalStatus': {'coding': [{'system': 'http://terminology.hl7.org/CodeSystem/allergyintolerance-clinical', 'code': 'inactive'}]},
         'verificationStatus': {'coding': [{'system': 'http://terminology.hl7.org/CodeSystem/allergyintolerance-verification', 'code': 'refuted'}]},
         'code': {'text': 'Synthetic refuted allergy'}},
    ]:
        get_fhir_model_class(resource['resourceType']).model_validate(resource)
        fake._put(resource)
    ehr = FhirEhr(FhirClient(BASE, http=httpx.Client(transport=fake.transport())), ID_SYSTEM)
    service = WorkflowService(db, chart_reader=reader_from_ehr(ehr))
    doctor = Actor(id='doctor', role='clinician')
    task = service.submit(doctor, 'medication_review', {'request': 'Review FHIR sources'}, patient_id='pat1')
    yield fake, ehr, service, doctor, task
    ehr.close()


def test_fhir_capture_and_review_preserve_reference_display_statuses_and_selected_scopes(fhir_medications):
    fake, _, service, doctor, task = fhir_medications
    workbench = MedicationWorkbench(service, service.chart_reader)
    snapshot = workbench.capture(doctor, task.id, task.revision)
    assert not snapshot.issues and not snapshot.unavailable
    assert snapshot.medications[0].label == 'Synthetic referenced medication'
    assert snapshot.allergies[0].data['verificationStatus']['coding'][0]['code'] == 'refuted'
    task = service.revise(doctor, task.id, task.revision, {**task.payload, 'reconciliation': {
        'snapshot_id': snapshot.id, 'reviews': [{'source_reference': source.source_reference, 'disposition': 'taking_as_listed'}
                                              for source in snapshot.medications], 'allergies_reviewed': True}})
    approved = service.decide(doctor, task.id, task.revision)
    fake._put({**fake.get('MedicationRequest/reference-med'), 'status': 'stopped'})
    with pytest.raises(WorkflowError, match='sources changed'):
        service.execute(doctor, task.id, approved.revision)
    searches = [request for request in fake.requests if request.url.path.endswith('/_search')]
    assert {request.url.path.split('/')[-2] for request in searches} == REQUIRED_TYPES
    assert not any(request.method in {'PUT', 'DELETE'} or (request.method == 'POST' and not request.url.path.endswith('/_search')) for request in fake.requests)


@pytest.mark.parametrize('scenario', ['denied', 'wrong_patient', 'empty', 'entered_in_error', 'prohibited', 'unresolved_reference'])
def test_fhir_incomplete_and_non_actionable_evidence(fhir_medications, scenario):
    fake, _, service, doctor, task = fhir_medications
    if scenario == 'denied':
        handle = fake.handle
        fake.handle = lambda request: outcome(403, 'forbidden') if '/AllergyIntolerance/' in request.url.path else handle(request)
    elif scenario == 'wrong_patient':
        fake._put({'resourceType': 'MedicationRequest', 'id': 'foreign', 'status': 'active', 'intent': 'order',
                   'subject': {'reference': 'Patient/pat2'}, 'medicationCodeableConcept': {'text': 'Another patient private medication'}})
        fake._matches = lambda *args: True  # vendor ignores its patient filter
    elif scenario == 'empty':
        fake.store['AllergyIntolerance'].clear()
    elif scenario == 'unresolved_reference':
        fake._put({**fake.get('MedicationRequest/reference-med'), 'medicationReference': {'reference': 'Medication/synthetic'}})
    else:
        fake._put({**fake.get('MedicationRequest/reference-med'), **(
            {'status': 'entered-in-error'} if scenario == 'entered_in_error' else {'doNotPerform': True})})
    snapshot = MedicationWorkbench(service, service.chart_reader).capture(doctor, task.id, task.revision)
    if scenario in {'entered_in_error', 'prohibited'}:
        assert snapshot.medications[0].review_required is False
    task = service.revise(doctor, task.id, task.revision, {**task.payload, 'reconciliation': {
        'snapshot_id': snapshot.id, 'reviews': [{'source_reference': source.source_reference, 'disposition': 'taking_as_listed'}
                                              for source in snapshot.medications if source.review_required], 'allergies_reviewed': True}})
    if scenario in {'denied', 'wrong_patient', 'unresolved_reference'}:
        assert snapshot.unavailable or snapshot.issues
        assert 'Another patient private' not in snapshot.model_dump_json()
        with pytest.raises(WorkflowError, match='incomplete'):
            service.decide(doctor, task.id, task.revision)
    else:
        assert not snapshot.unavailable
        assert service.decide(doctor, task.id, task.revision).status == 'approved'
