import assert from "node:assert/strict";
import { afterEach, mock, test } from "node:test";
import {
  WorkflowApiError, canAuthorClinical, canDecideTask, canExecuteTask, canReadChart,
  canReconcileTask, canReviseTask, createWorkflow, getClinicalChart, getPlatform,
  getWorkflow, listWorkflows, mutateWorkflow, parseChart, parseDetail, parsePacket,
  parsePlatform, parseTask, prepareReviewPacket, connectorChoices,
} from "../src/lib/workflowApi.ts";

afterEach(() => mock.restoreAll());
const instant = "2026-11-07T09:00:00+00:00";
const task = (updates = {}) => ({
  id: "TSK-a", clinic_id: "clinic-a", patient_id: "pat-a", kind: "intake", title: "Prepare the visit",
  payload: { reason: "annual checkup", answers: { language: "English" } }, status: "submitted",
  revision: 1, content_hash: "hash-1", assigned_to: null, created_by: "caller-a",
  created_at: instant, updated_at: instant, approval: null, receipt: null, ...updates,
});
const approval = (updates = {}) => ({ actor_id: "reviewer-a", role: "clinician", revision: 2, content_hash: "hash-2", decided_at: instant, note: "Reviewed", ...updates });
const platform = () => ({
  actor: { id: "reviewer-a", clinic_id: "clinic-a", role: "clinician" },
  agents: [{ id: "intake", name: "Intake", description: "Collect patient-reported facts", capabilities: ["intake.prepare"], audience: "caller" }],
  connectors: [{ id: "sandbox.message", name: "Sandbox", description: "No real delivery", configured: true, sandbox: true, operations: ["message.send"], permissions: ["communication.execute"], data_categories: ["contact"] }],
});
const packet = () => ({ agent_id: "records", summary: "Source-linked summary", source_references: ["Observation/o1@1"], missing_information: [], suggested_next_step: "Staff review", persisted: false });
const chart = () => ({ patient_id: "pat-a", source: "FHIR R4", fetched_at: instant, resources: [{ type: "Observation", id: "o1", version: "1", recorded_at: instant, data: { resourceType: "Observation", status: "final" } }], unavailable: ["MedicationStatement"] });
const throwsFailed = (fn) => assert.throws(fn, (error) => error instanceof WorkflowApiError && error.kind === "failed");

test("parses task boundaries and drops internal session credentials and unknown fields", () => {
  const result = parseTask(task({ session_id: "private-session", credential: "private-credential" }));
  assert.equal(result.id, "TSK-a");
  assert.deepEqual(result.payload.answers, { language: "English" });
  assert.equal(Object.hasOwn(result, "session_id"), false);
  assert.equal(Object.hasOwn(result, "credential"), false);
});

test("rejects malformed task roles, states, revisions, payloads, and approval records", () => {
  for (const change of [
    { status: "prescribed" }, { kind: "arbitrary-plugin" }, { revision: 0 }, { revision: 1.5 },
    { payload: { reason: undefined } }, { payload: [] }, { receipt: "delivered" },
    { approval: approval({ role: "superuser" }) },
  ]) throwsFailed(() => parseTask(task(change)));
  let nested = "value";
  for (let i = 0; i < 25; i++) nested = { next: nested };
  throwsFailed(() => parseTask(task({ payload: { nested } })));
});

test("audit events and provider receipts remain attached to the exact request", () => {
  const data = parseDetail({ ...task({ receipt: { provider: "test", status: "accepted", external_id: "ext-a", summary: "Accepted only" } }), events: [{ id: 1, task_id: "TSK-a", actor_id: "reviewer-a", action: "submitted", revision: 1, created_at: instant, note: "Patient reported" }] });
  assert.equal(data.receipt.status, "accepted");
  assert.equal(data.events[0].actor_id, "reviewer-a");
  throwsFailed(() => parseDetail({ ...task(), events: [{ id: 1, actor_id: "x" }] }));
});

test("platform parsing accepts scoped catalog data without exposing connector credentials", () => {
  const raw = platform();
  raw.connectors[0].access_token = "private-token";
  const result = parsePlatform(raw);
  assert.equal(result.actor.role, "clinician");
  assert.equal(Object.hasOwn(result.connectors[0], "access_token"), false);
  raw.connectors[0].configured = "true";
  throwsFailed(() => parsePlatform(raw));
});

test("platform preserves the server's domain-specific workflow availability", () => {
  const raw = platform();
  raw.task_kinds = ["intake", "communication", "billing", "knowledge", "waitlist"];
  assert.deepEqual(parsePlatform(raw).task_kinds, raw.task_kinds);
  raw.task_kinds = ["arbitrary"];
  throwsFailed(() => parsePlatform(raw));
});

test("clinical authority is not inherited from administrative privileges", () => {
  const clinical = parseTask(task({ kind: "medication_review", payload: { request: "Review" } }));
  assert.equal(canReviseTask(clinical, "nurse"), true);
  assert.equal(canDecideTask(clinical, "nurse"), false);
  assert.equal(canDecideTask(clinical, "clinician"), true);
  assert.equal(canDecideTask(clinical, "admin"), false);
  assert.equal(canReviseTask(clinical, "admin"), false);
  assert.equal(canDecideTask(clinical, "operator"), false);
  assert.equal(canReadChart("operator"), false);
  assert.equal(canReadChart("admin"), true);
  assert.equal(canAuthorClinical("admin"), false);
});

test("execution requires matching approval revision and content hash", () => {
  const approved = task({ status: "approved", revision: 2, content_hash: "hash-2", approval: approval() });
  assert.equal(canExecuteTask(parseTask(approved), "operator"), true);
  assert.equal(canExecuteTask(parseTask({ ...approved, revision: 3 }), "operator"), false);
  assert.equal(canExecuteTask(parseTask({ ...approved, content_hash: "changed" }), "operator"), false);
  assert.equal(canExecuteTask(parseTask(approved), "auditor"), false);
  assert.equal(canExecuteTask(parseTask({ ...approved, kind: "refill" }), "admin"), false);
  assert.equal(canExecuteTask(parseTask({ ...approved, status: "uncertain" }), "clinician"), false);
});

test("uncertain actions offer only role-permitted manual reconciliation", () => {
  const uncertain = parseTask(task({ status: "uncertain" }));
  assert.equal(canReconcileTask(uncertain, "operator"), true);
  assert.equal(canReconcileTask(uncertain, "auditor"), false);
  assert.equal(canReconcileTask({ ...uncertain, kind: "refill" }, "nurse"), false);
  assert.equal(canReconcileTask({ ...uncertain, kind: "refill" }, "clinician"), true);
  assert.equal(canReviseTask(uncertain, "clinician"), false);
});

test("chart parsing preserves unavailable data and source provenance", () => {
  const result = parseChart(chart());
  assert.equal(result.resources[0].version, "1");
  assert.deepEqual(result.unavailable, ["MedicationStatement"]);
  throwsFailed(() => parseChart({ ...chart(), resources: [{ type: "Observation", id: "o1", data: "html" }] }));
});

test("an agent review packet must explicitly remain unpersisted", () => {
  assert.equal(parsePacket(packet()).persisted, false);
  throwsFailed(() => parsePacket({ ...packet(), persisted: true }));
  throwsFailed(() => parsePacket({ ...packet(), source_references: [null] }));
});

test("requests use only the bearer header, encoded identifiers, and no-store", async () => {
  const fetch = mock.method(globalThis, "fetch", async () => Response.json({ ...task({ id: "a/b?patient=secret" }), events: [] }));
  await getWorkflow({ token: "staff-private", taskId: "a/b?patient=secret" });
  const [url, init] = fetch.mock.calls[0].arguments;
  assert.equal(url, "/api/staff/workflows/a%2Fb%3Fpatient%3Dsecret");
  assert.ok(!url.includes("staff-private"));
  assert.equal(init.headers.Authorization, "Bearer staff-private");
  assert.equal(init.cache, "no-store");
  assert.equal(init.method, "GET");
});

test("filters and action revision are sent using the declared API contract", async () => {
  const fetch = mock.method(globalThis, "fetch", async (_url, init) => Response.json(init.method === "GET" ? { tasks: [] } : task()));
  await listWorkflows({ token: "t", status: "in_review", kind: "refill" });
  assert.equal(fetch.mock.calls[0].arguments[0], "/api/staff/workflows?status=in_review&kind=refill");
  await mutateWorkflow({ token: "t", taskId: "TSK-a", command: { action: "decision", revision: 3, decision: "approve", note: "Reviewed exact content" } });
  const [url, init] = fetch.mock.calls[1].arguments;
  assert.equal(url, "/api/staff/workflows/TSK-a/decision");
  assert.deepEqual(JSON.parse(init.body), { revision: 3, decision: "approve", note: "Reviewed exact content" });
  assert.equal(init.headers["Content-Type"], "application/json");
});

test("creation sends reported fields and never fabricates an actor or approval", async () => {
  const fetch = mock.method(globalThis, "fetch", async () => Response.json(task({ kind: "refill" })));
  await createWorkflow({ token: "t", kind: "refill", payload: { medication: "Patient named item", pharmacy: "Requested pharmacy" }, patientId: "pat-a", title: "Refill request" });
  const body = JSON.parse(fetch.mock.calls[0].arguments[1].body);
  assert.equal(body.kind, "refill");
  assert.equal(body.patient_id, "pat-a");
  assert.equal(Object.hasOwn(body, "actor"), false);
  assert.equal(Object.hasOwn(body, "approval"), false);
});

test("manual reconciliation records evidence without calling an execution endpoint", async () => {
  const fetch = mock.method(globalThis, "fetch", async () => Response.json(task({ id: "a", status: "completed" })));
  await mutateWorkflow({ token: "t", taskId: "a", command: { action: "reconcile", revision: 4, outcome: "completed", external_reference: "provider-ref", note: "Checked source system" } });
  assert.equal(fetch.mock.callCount(), 1);
  assert.equal(fetch.mock.calls[0].arguments[0], "/api/staff/workflows/a/reconcile");
  assert.deepEqual(JSON.parse(fetch.mock.calls[0].arguments[1].body), { revision: 4, outcome: "completed", external_reference: "provider-ref", note: "Checked source system" });
});

test("auth, permission, conflict, and unavailable responses have safe actionable errors", async () => {
  const expected = new Map([[401, "unauthorized"], [403, "forbidden"], [404, "not_found"], [409, "conflict"], [422, "invalid"], [429, "rate_limited"], [503, "unavailable"], [500, "failed"]]);
  const fetch = mock.method(globalThis, "fetch", async () => Response.json({ detail: "private patient / credential / provider body" }, { status: 401 }));
  for (const [status, kind] of expected) {
    fetch.mock.mockImplementation(async () => Response.json({ detail: "private patient / credential / provider body" }, { status }));
    await assert.rejects(getPlatform("secret-token"), (error) => error instanceof WorkflowApiError && error.kind === kind && !error.message.includes("private patient") && !error.message.includes("secret-token"));
  }
});

test("failed mutations are not automatically retried or logged with patient data", async () => {
  const fetch = mock.method(globalThis, "fetch", async () => { throw new Error("private token and patient data"); });
  const logged = mock.method(console, "error", () => {});
  await assert.rejects(mutateWorkflow({ token: "private-token", taskId: "a", command: { action: "execute", revision: 2 } }), (error) => error instanceof WorkflowApiError && error.kind === "unreachable" && !error.message.includes("private"));
  assert.equal(fetch.mock.callCount(), 1);
  assert.equal(logged.mock.callCount(), 0);
});

test("chart and unsaved packet endpoints are scoped to explicit patient/request references", async () => {
  const fetch = mock.method(globalThis, "fetch", async (url) => Response.json(url.includes("/clinical/") ? { ...chart(), patient_id: "pat/a" } : packet()));
  await getClinicalChart({ token: "t", patientId: "pat/a" });
  await prepareReviewPacket({ token: "t", taskId: "task/a", revision: 5 });
  assert.equal(fetch.mock.calls[0].arguments[0], "/api/staff/clinical/pat%2Fa");
  assert.equal(fetch.mock.calls[1].arguments[0], "/api/staff/workflows/task%2Fa/agent-draft");
  assert.deepEqual(JSON.parse(fetch.mock.calls[1].arguments[1].body), { revision: 5 });
});


test("mismatched patient snapshots and task histories fail closed", async () => {
  throwsFailed(() => parseDetail({ ...task(), events: [{ id: 1, task_id: "another-task", actor_id: "x", action: "read", revision: 1, created_at: instant, note: "" }] }));
  const fetch = mock.method(globalThis, "fetch", async () => Response.json(chart()));
  await assert.rejects(getClinicalChart({ token: "t", patientId: "another-patient" }), (error) => error instanceof WorkflowApiError && error.kind === "failed");
  fetch.mock.mockImplementation(async () => Response.json({ ...task({ id: "another-task" }), events: [] }));
  await assert.rejects(getWorkflow({ token: "t", taskId: "expected-task" }), (error) => error instanceof WorkflowApiError && error.kind === "failed");
});

test("staff can choose installed plugin connectors but never the reserved clinical or MCP rows", () => {
  const row = (id) => ({ id, name: id, description: "", configured: true, sandbox: false, operations: [], permissions: [], data_categories: [] });
  const builtIns = ["sandbox.message", "smtp.email", "twilio.sms", "phone.call", "google.calendar", "microsoft.calendar"];
  assert.deepEqual(connectorChoices([]), builtIns);
  const catalog = ["webhook.signed", "twilio.sms", "clinical.erx", "mcp.unreviewed", "slack.webhook", "sandbox.message", "slack.webhook"].map(row);
  assert.deepEqual(connectorChoices(catalog), [...builtIns, "slack.webhook", "webhook.signed"]);
});
