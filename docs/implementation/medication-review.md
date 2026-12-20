# Medication reconciliation review

Claude Opus 5.5 independently reviewed the initial reconciliation implementation and verification trail on November 7, 2026. The review found no authorization bypass and identified the following usability, compatibility, and verification gaps. The implementation author applied the fixes and ran the regression checks below. The reviewer did not perform a second review of those fixes.

| Finding | Resolution | Verification |
|---|---|---|
| Clinicians could not retrieve the evidence behind a saved review | Added an audited read-only endpoint and saved evidence display, available after completion; the UI waits for evidence before approval | `test_saved_evidence_is_exact_read_only_and_available_after_completion`; `frontend/tests/medication.test.mjs` |
| Allergy statuses were hidden and the fixture used a generic status field | Show clinical and verification status, medication status, dose text, and prohibiting orders; exclude erroneous and prohibiting sources from use assertions | FHIR fixture tests and React-rendered evidence tests |
| Medication references with display text were blocked | Use the source-supplied reference display without dereferencing it; unresolved references remain blocked | `test_fhir_capture_and_review_preserve_reference_display_statuses_and_selected_scopes`; unresolved-reference case |
| Invalid workflow actions read the chart before being refused | Check the task state and approval before source validation, then recheck the revision in the mutation transaction | `test_unapproved_execution_does_not_read_chart_or_misreport_missing_evidence` |
| Reads included unrelated chart types; captures repeatedly copied identical data | Read only medication and allergy resources, initialize schema with workflow storage, prevent snapshot updates, and reuse identical captures | FHIR request assertions and snapshot immutability test |
| FHIR reconciliation gates lacked direct coverage | Added FHIR HTTP adapter tests with model-validated synthetic resources, permissions, wrong-patient results, empty searches, source changes, and reference displays | `backend/tests/test_medication_workbench.py` |
| The source archive predated final documentation edits | Regenerate and compare archived files with the selected working-tree files, then scan the extracted bundle | Source export and archive scan commands recorded in the implementation trail |

Remaining limits are explicit in the [workbench guide](../medication-workbench.md). No automatic snapshot cleanup is implemented. Vendor integration and clinical acceptance remain unverified. The container smoke uses personal tokens, not a live OIDC issuer. UI checks use React rendering rather than browser interaction. Git-history scanning covers committed history; the archive scan also covers new untracked source files.
