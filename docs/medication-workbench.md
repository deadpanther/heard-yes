# Review a medication reconciliation

Use synthetic patients until your clinic has accepted the intended workflow and deployment controls. This workbench records reconciliation evidence and staff review. Prescribing, chart updates, medication-safety screening, and pharmacy transmission require separate integrations.

## Enable the workbench

1. Set `WORKFLOW_ENABLED=true` and `MEDICATION_WORKBENCH_ENABLED=true` in `backend/.env`.
2. Configure the EHR adapter and grant clinical read scopes described in [FHIR integration](ehr-integration.md).
3. Enroll individual nurse and clinician identities with `python -m app.workflows.cli`. Run `--help` for the local token and OIDC membership commands. An operator or administrator cannot author this reconciliation or approve a clinical review.
4. Restart the backend, then open `/workbench` with a staff credential.

The SQLite scheduling fixture has no clinical chart by default. For automated synthetic examples, run `cd backend && uv run pytest -q tests/test_medication_workbench.py`. These tests seed explicit medication and allergy coverage. Missing coverage remains unknown.

## Reconcile a patient's list

1. Create or open a **Medication review** request with an EHR patient reference.
2. Select **Capture medication and allergy sources**. Check source versions, dates, status, and dosage details against the authoritative chart.
3. For each medication source requiring review, select the patient's reported use. Add discrepancies and patient-reported medications separately. Sources marked `entered-in-error` and prohibiting orders remain visible but do not ask for a use assertion. A report of not taking a medication does not discontinue an order.
4. Review the allergy evidence and the patient's reported allergies. Record the allergy-review attestation and any review note.
5. Select **Save reconciliation for review**. Saving creates a new workflow revision and clears prior approval. You can save unresolved questions for follow-up.
6. As an authenticated clinician, inspect **Saved reconciliation evidence**. Check the patient's saved reports alongside the captured source labels, dose instructions, and statuses. Approve the saved revision, then complete the approved review to record its outcome.

Approval requires exactly one review per medication source requiring review, no item needing clarification, allergy-review attestation, and complete medication and allergy coverage. Existing `missing_information` entries must also be resolved. The interface waits for saved evidence to load before enabling approval or completion. A successful empty search does not establish no known allergies.

The server reads medication and allergy sources again at approval and completion. A changed version, changed content, or lost coverage blocks the action without changing the task. Capture a new snapshot and review the new evidence. Other workflow edits also require a new approval.

## Evidence and limits

Source snapshots are application records scoped to one clinic, patient, and workflow. A database trigger prevents snapshot updates. Repeated captures of identical evidence reuse a snapshot. Saved evidence remains readable after task completion and when capture is disabled; history reads do not contact the EHR. Clinical access events and workflow events record the staff identity. Caller, operator, and auditor task views omit reconciliation evidence.

The application database stores source records, capture time, and content fingerprints. No automatic snapshot cleanup runs. Include these tables in encrypted backups and the clinic's retention policy.

The reader requests only medication and allergy resources. Tests cover both SQLite and the FHIR HTTP adapter using synthetic, model-validated R4B resources compatible with the fields used here. FHIR permission failures and wrong-patient results block approval. A successful empty FHIR search establishes that the query returned no entries; it does not establish no known allergies or complete vendor history. Vendor search semantics still require sandbox validation.

The workbench shows [FHIR AllergyIntolerance clinical and verification statuses](https://hl7.org/fhir/R4/allergyintolerance.html) separately. It preserves [MedicationRequest status and `doNotPerform`](https://hl7.org/fhir/R4/medicationrequest.html) so erroneous or prohibiting records remain distinguishable.

For `medicationReference`, the reader displays source-supplied `display` text without fetching the referenced Medication resource. A reference with no display text and no codeable medication name blocks approval. Display text does not establish terminology normalization, ingredient identity, or a medication-safety check.

The check compares the current bounded source projection with the captured projection. It cannot lock a remote EHR against later changes or replace a complete clinical record. Unsupported fields, modifiers, or truncated records remain unavailable. Separate medication order and statement records remain separate sources; the workbench does not infer that two drug names identify the same product.

The default `MEDICATION_WORKBENCH_ENABLED=false` disables capture and approval of saved structured reconciliations. Existing request intake and free-text staff reviews remain available. No model call is needed for structured reconciliation.

Remaining Phase D work includes validated terminology and medication-safety data, prescriber enrollment, an eRx partner sandbox, and clinical acceptance of a limited intended use. This feature does not satisfy those release gates.
