"""Source-bound medication reconciliation. Records reviews; never changes treatment or an EHR."""

import hashlib
import json
from contextlib import closing
from datetime import UTC, datetime
from typing import Literal
from uuid import uuid4

from pydantic import Field, JsonValue

from app.clinical.chart import ChartReader
from app.core.config import settings
from app.db.database import connect
from app.ehr import EhrError
from app.workflows.models import Actor, MedicationReconciliation, StrictModel, Task, WorkflowError

MEDICATION_TYPES = frozenset({'MedicationRequest', 'MedicationStatement'})
REQUIRED_TYPES = MEDICATION_TYPES | {'AllergyIntolerance'}
SCHEMA = '''
CREATE TABLE IF NOT EXISTS medication_snapshots (
 id TEXT PRIMARY KEY, clinic_id TEXT NOT NULL, patient_id TEXT NOT NULL, task_id TEXT NOT NULL,
 source_hash TEXT NOT NULL, captured_at TEXT NOT NULL, body TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS medication_snapshots_task ON medication_snapshots(clinic_id, task_id);
'''
_SQLITE_TRIGGER = '''
CREATE TRIGGER IF NOT EXISTS medication_snapshots_no_update BEFORE UPDATE ON medication_snapshots
BEGIN SELECT RAISE(ABORT, 'Medication snapshots cannot be updated'); END;
'''

def snapshot_trigger(postgres: bool) -> str:
    if not postgres:
        return _SQLITE_TRIGGER
    return '''
    CREATE OR REPLACE FUNCTION reject_medication_snapshot_update() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN RAISE EXCEPTION 'Medication snapshots cannot be updated' USING ERRCODE='23514'; END;
    $$;
    DO $$ BEGIN
      IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname='medication_snapshots_no_update'
                     AND tgrelid='medication_snapshots'::regclass) THEN
        CREATE TRIGGER medication_snapshots_no_update BEFORE UPDATE ON medication_snapshots
        FOR EACH ROW EXECUTE FUNCTION reject_medication_snapshot_update();
      END IF;
    END $$;
    '''


class MedicationSource(StrictModel):
    source_reference: str
    resource_type: Literal['MedicationRequest', 'MedicationStatement', 'AllergyIntolerance']
    label: str
    version: str | None
    recorded_at: str | None
    review_required: bool
    data: dict[str, JsonValue]


class MedicationSnapshot(StrictModel):
    id: str
    task_id: str
    patient_id: str
    captured_at: str
    source: str
    source_hash: str
    medications: list[MedicationSource]
    allergies: list[MedicationSource]
    unavailable: list[str]
    issues: list[str] = Field(default_factory=list)

class SavedMedicationReview(StrictModel):
    revision: int
    snapshot: MedicationSnapshot
    reconciliation: MedicationReconciliation


def _json(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False)


def _label(concept: dict | None, fallback: str) -> str:
    if isinstance(concept, dict):
        if isinstance(concept.get('text'), str) and concept['text'].strip():
            return concept['text'][:4000]
        for coding in concept.get('coding', []) if isinstance(concept.get('coding'), list) else []:
            if isinstance(coding, dict) and isinstance(coding.get('display'), str) and coding['display'].strip():
                return coding['display'][:4000]
    return fallback


def _project(chart: dict, patient_id: str) -> dict:
    if chart.get('patient_id') != patient_id:
        raise WorkflowError('The chart did not match the requested patient.', 502)
    medications, allergies, issues = [], [], []
    for resource in chart['resources']:
        kind = resource['type']
        if kind not in REQUIRED_TYPES:
            continue
        ref = f"{kind}/{resource['id']}@{resource['version'] or 'unversioned'}"
        data = resource['data']
        concept = data.get('code') if kind == 'AllergyIntolerance' else data.get('medicationCodeableConcept')
        label = _label(concept, ref)
        if label == ref and kind in MEDICATION_TYPES:
            reference = data.get('medicationReference')
            if isinstance(reference, dict) and isinstance(reference.get('display'), str) and reference['display'].strip():
                label = reference['display'][:4000]
        if label == ref:
            issues.append(f'{ref}: the source does not supply a resolved display name. Review the authoritative record.')
        source = MedicationSource(source_reference=ref, resource_type=kind, label=label,
                                  version=resource['version'], recorded_at=resource['recorded_at'], data=data,
                                  review_required=kind in MEDICATION_TYPES and data.get('status') != 'entered-in-error'
                                                  and data.get('doNotPerform') is not True)
        (medications if kind in MEDICATION_TYPES else allergies).append(source.model_dump(mode='json'))
    medications.sort(key=lambda source: source['source_reference'])
    allergies.sort(key=lambda source: source['source_reference'])
    refs = [source['source_reference'] for source in medications + allergies]
    if len(refs) != len(set(refs)):
        issues.append('The source returned duplicate resource references.')
    return {'source': chart['source'], 'medications': medications, 'allergies': allergies,
            'unavailable': sorted(REQUIRED_TYPES.intersection(chart['unavailable'])), 'issues': sorted(issues)}


class MedicationWorkbench:
    def __init__(self, workflows, reader: ChartReader | None):
        self.workflows, self.reader = workflows, reader

    def _authorized(self, actor: Actor, task: Task, *, require_enabled: bool = True) -> None:
        self.workflows._scope(actor)
        if actor.role not in {'nurse', 'clinician'}:
            raise WorkflowError('Medication reconciliation requires a nurse or clinician.', 403)
        if require_enabled and not settings.medication_workbench_enabled:
            raise WorkflowError('Medication reconciliation is not enabled.', 404)
        if task.kind != 'medication_review' or not task.patient_id:
            raise WorkflowError('A medication-review request with a patient record is required.', 422)

    def _read(self, actor: Actor, task: Task) -> dict:
        if self.reader is None:
            raise WorkflowError('The clinical record source is unavailable.', 503)
        self.workflows.record_chart_access(actor, task.patient_id, action='medication_reconciliation_read')
        try:
            return _project(self.reader.read(task.patient_id, resource_types=tuple(sorted(REQUIRED_TYPES))), task.patient_id)
        except EhrError:
            raise WorkflowError('The clinical record source is unavailable.', 502) from None

    def capture(self, actor: Actor, task_id: str, revision: int) -> MedicationSnapshot:
        task = self.workflows.get(actor, task_id)
        self._authorized(actor, task)
        self.workflows._revision(task, revision)
        if task.status not in {'submitted', 'in_review', 'approved', 'failed'}:
            raise WorkflowError('This request is not open for reconciliation.')
        source = self._read(actor, task)
        snapshot = MedicationSnapshot(id='MDS-' + uuid4().hex, task_id=task.id, patient_id=task.patient_id,
            captured_at=datetime.now(UTC).isoformat(timespec='seconds'),
            source_hash=hashlib.sha256(_json(source).encode()).hexdigest(), **source)
        with self.workflows._write() as conn:
            current = self.workflows._get(conn, actor, task.id)
            self.workflows._revision(current, revision)
            existing = conn.execute('SELECT body FROM medication_snapshots WHERE clinic_id=? AND patient_id=? '
                                    'AND task_id=? AND source_hash=? LIMIT 1',
                                    (task.clinic_id, task.patient_id, task.id, snapshot.source_hash)).fetchone()
            if existing:
                snapshot = MedicationSnapshot.model_validate_json(existing['body'])
                self.workflows._event(conn, current, actor, 'medication_snapshot_reused', snapshot.id)
                return snapshot
            conn.execute('INSERT INTO medication_snapshots VALUES (?,?,?,?,?,?,?)',
                         (snapshot.id, task.clinic_id, task.patient_id, task.id, snapshot.source_hash,
                          snapshot.captured_at, snapshot.model_dump_json()))
            self.workflows._event(conn, current, actor, 'medication_snapshot_captured', snapshot.id)
        return snapshot

    def _stored(self, task: Task, review: MedicationReconciliation) -> MedicationSnapshot:
        with closing(connect(self.workflows.db_path)) as conn:
            row = conn.execute('SELECT body FROM medication_snapshots WHERE id=? AND clinic_id=? '
                               'AND patient_id=? AND task_id=?',
                               (review.snapshot_id, task.clinic_id, task.patient_id, task.id)).fetchone()
        if row is None:
            raise WorkflowError('Capture a medication snapshot for this exact request before approving it.', 422)
        return MedicationSnapshot.model_validate_json(row['body'])

    def saved(self, actor: Actor, task_id: str, revision: int) -> SavedMedicationReview:
        task = self.workflows.get(actor, task_id)
        self._authorized(actor, task, require_enabled=False)
        self.workflows._revision(task, revision)
        if task.payload.get('reconciliation') is None:
            raise WorkflowError('This revision has no saved medication reconciliation.', 404)
        review = MedicationReconciliation.model_validate(task.payload['reconciliation'])
        snapshot = self._stored(task, review)
        self.workflows.record_chart_access(actor, task.patient_id, action='medication_snapshot_read')
        return SavedMedicationReview(revision=task.revision, snapshot=snapshot, reconciliation=review)

    def validate(self, actor: Actor, task: Task) -> None:
        self._authorized(actor, task)
        review = MedicationReconciliation.model_validate(task.payload['reconciliation'])
        snapshot = self._stored(task, review)
        expected = {source.source_reference for source in snapshot.medications if source.review_required}
        actual = [item.source_reference for item in review.reviews]
        if len(actual) != len(set(actual)) or set(actual) != expected:
            raise WorkflowError('Review each medication source exactly once; refresh the reconciliation.', 422)
        if not review.allergies_reviewed or any(item.disposition == 'needs_clarification' for item in review.reviews):
            raise WorkflowError('Complete allergy review and resolve medication questions before approval.', 422)
        if snapshot.unavailable or snapshot.issues:
            raise WorkflowError('Medication or allergy evidence is incomplete. Resolve it in the source system first.', 422)
        fresh = self._read(actor, task)
        if hashlib.sha256(_json(fresh).encode()).hexdigest() != snapshot.source_hash:
            raise WorkflowError('Medication or allergy sources changed. Capture a new snapshot and review again.')
