import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { afterEach, mock, test } from "node:test";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import ts from "typescript";
import { captureMedicationSnapshot, getSavedMedicationReview, parseMedicationSnapshot, parseSavedMedicationReview, WorkflowApiError } from "../src/lib/workflowApi.ts";

afterEach(() => mock.restoreAll());
const source = (type = "MedicationRequest") => ({ source_reference: `${type}/record-1@2`, resource_type: type,
  label: "Synthetic source <script>text</script>", version: "2", recorded_at: null, review_required: type !== "AllergyIntolerance",
  data: { resourceType: type, status: "active" } });
const snapshot = (updates = {}) => ({ id: "MDS-" + "a".repeat(32), task_id: "task/a", patient_id: "patient/a",
  source: "Synthetic chart", source_hash: "f".repeat(64), captured_at: "2026-11-07T19:00:00Z",
  medications: [source()], allergies: [], unavailable: [], issues: [], ...updates });

test("medication source parsing rejects malformed, duplicated or mislabeled evidence", () => {
  assert.equal(parseMedicationSnapshot(snapshot()).medications[0].version, "2");
  for (const change of [{ id: "guessed" }, { source_hash: "bad" }, { medications: [source(), source()] },
    { medications: [source("AllergyIntolerance")] }, { medications: [{ ...source(), data: "unsafe" }] }, { issues: [null] }]) {
    assert.throws(() => parseMedicationSnapshot(snapshot(change)), WorkflowApiError);
  }
});

test("source capture uses the exact task revision, no-store and an encoded task reference", async () => {
  const fetch = mock.method(globalThis, "fetch", async () => Response.json(snapshot()));
  await captureMedicationSnapshot({ token: "staff-test", taskId: "task/a", patientId: "patient/a", revision: 7 });
  const [url, init] = fetch.mock.calls[0].arguments;
  assert.equal(url, "/api/staff/workflows/task%2Fa/medication-snapshot");
  assert.equal(init.method, "POST");
  assert.equal(init.cache, "no-store");
  assert.equal(init.headers.Authorization, "Bearer staff-test");
  assert.deepEqual(JSON.parse(init.body), { revision: 7 });
  fetch.mock.mockImplementation(async () => Response.json(snapshot({ patient_id: "another-patient" })));
  await assert.rejects(captureMedicationSnapshot({ token: "staff-test", taskId: "task/a", patientId: "patient/a", revision: 7 }), WorkflowApiError);
  fetch.mock.mockImplementation(async () => Response.json(snapshot({ task_id: "another-task" })));
  await assert.rejects(captureMedicationSnapshot({ token: "staff-test", taskId: "task/a", patientId: "patient/a", revision: 7 }), WorkflowApiError);
});

// Execute the actual TSX in the same Node/React runtime without adding a browser or test framework.
const componentSource = readFileSync(new URL("../src/components/MedicationReconciliation.tsx", import.meta.url), "utf8");
const output = ts.transpileModule(componentSource, { compilerOptions: { jsx: ts.JsxEmit.ReactJSX, module: ts.ModuleKind.CommonJS } }).outputText;
const componentModule = { exports: {} };
new Function("require", "module", "exports", output)(createRequire(import.meta.url), componentModule, componentModule.exports);
const { MedicationReconciliation, MedicationEvidence } = componentModule.exports;
const render = (data, disabled = false) => renderToStaticMarkup(React.createElement(MedicationReconciliation, {
  snapshot: parseMedicationSnapshot(data), disabled, onSave: async () => {},
}));

test("reconciliation renders exact evidence with no default patient-use assertion", () => {
  const html = render(snapshot());
  assert.ok(html.includes("MedicationRequest/record-1@2"));
  assert.ok(html.includes("&lt;script&gt;text&lt;/script&gt;") && !html.includes("<script>"));
  assert.match(html, /<option value="" selected="">Choose after review/);
  assert.match(html, /<button[^>]*disabled=""[^>]*>Save reconciliation for review/);
  assert.ok(html.includes("Unsaved reconciliation") && html.includes("does not discontinue an order"));
});

test("unknown data stays explicit and a stale editor disables both fieldsets", () => {
  const html = render(snapshot({ medications: [], unavailable: ["AllergyIntolerance"] }), true);
  assert.ok(html.includes("Evidence is incomplete. Approval is blocked."));
  assert.ok(html.includes("empty response is not an assertion of no known allergies"));
  assert.equal((html.match(/<fieldset disabled="">/g) ?? []).length, 2);
});

const savedReview = () => ({ revision: 3, snapshot: snapshot({ allergies: [{ ...source("AllergyIntolerance"),
  data: { clinicalStatus: { coding: [{ code: "inactive" }] }, verificationStatus: { coding: [{ code: "refuted" }] } } }] }),
  reconciliation: { snapshot_id: snapshot().id, reviews: [{ source_reference: source().source_reference,
    disposition: "reports_not_taking", patient_report: "Patient explained the discrepancy." }],
    reported_additions: ["Patient-reported supplement"], allergies_reviewed: true, note: "Nurse review note" } });

test("saved evidence shows the exact reports alongside named sources and FHIR allergy statuses", () => {
  const data = savedReview();
  data.snapshot.medications[0].data.dosageInstruction = [{ text: "Exact source dose instructions" }];
  const saved = parseSavedMedicationReview(data);
  const html = renderToStaticMarkup(React.createElement(MedicationEvidence, { saved }));
  for (const text of ["Patient reports not taking", "Patient explained the discrepancy.", "Patient-reported supplement", "Nurse review note", "Clinical status", "inactive", "Verification status", "refuted", "MedicationRequest/record-1@2", "Exact source dose instructions"]) assert.ok(html.includes(text), text);
  assert.ok(!html.includes("<script>"));
  assert.ok(!html.includes("Save reconciliation for review") && !html.includes("<select"));
});

test("saved evidence retrieval is read-only and bound to revision, patient and snapshot", async () => {
  const fetch = mock.method(globalThis, "fetch", async () => Response.json(savedReview()));
  await getSavedMedicationReview({ token: "test-staff", taskId: "task/a", patientId: "patient/a", revision: 3 });
  assert.equal(fetch.mock.calls[0].arguments[0], "/api/staff/workflows/task%2Fa/medication-snapshot?revision=3");
  assert.equal(fetch.mock.calls[0].arguments[1].method, "GET");
  assert.equal(fetch.mock.calls[0].arguments[1].cache, "no-store");
  await assert.rejects(getSavedMedicationReview({ token: "test-staff", taskId: "task/a", patientId: "patient/a", revision: 4 }), WorkflowApiError);
  const mismatched = savedReview(); mismatched.reconciliation.snapshot_id = "MDS-" + "b".repeat(32);
  assert.throws(() => parseSavedMedicationReview(mismatched), WorkflowApiError);
});

test("entered-in-error and prohibiting sources do not ask for a patient-use assertion", () => {
  const html = render(snapshot({ medications: [{ ...source(), review_required: false,
    data: { status: "entered-in-error", doNotPerform: true } }] }));
  assert.ok(html.includes("entered-in-error") && html.includes("Prohibiting order"));
  assert.ok(html.includes("Excluded from patient-use reconciliation"));
  assert.ok(!html.includes("<select"));
});
