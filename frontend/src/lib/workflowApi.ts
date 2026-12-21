// Staff-only workflow client. Credentials remain in memory and travel in the authorization header.
export type StaffRole = "caller" | "operator" | "nurse" | "clinician" | "admin" | "auditor";
export type TaskKind = "intake" | "communication" | "refill" | "records" | "referral" | "billing" | "documentation" | "medication_review" | "results" | "monitoring" | "knowledge" | "quality" | "waitlist";
export type TaskStatus = "submitted" | "in_review" | "approved" | "rejected" | "running" | "completed" | "failed" | "uncertain" | "cancelled";
export type JsonValue = string | number | boolean | null | JsonValue[] | { [key: string]: JsonValue };
export type JsonObject = { [key: string]: JsonValue };
export type WorkflowErrorKind = "unauthorized" | "forbidden" | "not_found" | "conflict" | "invalid" | "rate_limited" | "unavailable" | "unreachable" | "failed";

export const TASK_KINDS: readonly TaskKind[] = ["intake", "communication", "refill", "records", "referral", "billing", "documentation", "medication_review", "results", "monitoring", "knowledge", "quality", "waitlist"];
export const TASK_STATUSES: readonly TaskStatus[] = ["submitted", "in_review", "approved", "rejected", "running", "completed", "failed", "uncertain", "cancelled"];
const ROLES: readonly StaffRole[] = ["caller", "operator", "nurse", "clinician", "admin", "auditor"];
export const CLINICAL_KINDS: readonly TaskKind[] = ["refill", "documentation", "medication_review", "results", "monitoring"];

export interface StaffActor { id: string; clinic_id: string; role: StaffRole }
export interface AgentCapability { id: string; name: string; description: string; capabilities: string[]; audience: string }
export interface ConnectorCapability { id: string; name: string; description: string; operations: string[]; configured: boolean; sandbox: boolean; permissions: string[]; data_categories: string[] }
export interface Platform { actor: StaffActor; agents: AgentCapability[]; connectors: ConnectorCapability[]; task_kinds: TaskKind[]; features: { medication_workbench: boolean; automation: boolean } }
const BUILT_IN_CONNECTOR_CHOICES = ["sandbox.message", "smtp.email", "twilio.sms", "phone.call", "google.calendar", "microsoft.calendar"];
/** Connector IDs staff can choose for a communication: the built-ins in a fixed order, then installed reviewed plugins.
 * The reserved clinical and MCP rows describe unavailable capabilities and are never offered. */
export function connectorChoices(connectors: ConnectorCapability[]): string[] {
  const installed = connectors.map((connector) => connector.id)
    .filter((id) => !BUILT_IN_CONNECTOR_CHOICES.includes(id) && !id.startsWith("clinical.") && !id.startsWith("mcp."));
  return [...BUILT_IN_CONNECTOR_CHOICES, ...[...new Set(installed)].sort()];
}
export interface TaskApproval { actor_id: string; role: StaffRole; revision: number; content_hash: string; decided_at: string; note: string }
export interface WorkflowTask {
  id: string; clinic_id: string; patient_id: string | null; kind: TaskKind; title: string;
  payload: JsonObject; status: TaskStatus; revision: number; content_hash: string;
  assigned_to: string | null; created_by: string; created_at: string; updated_at: string;
  approval: TaskApproval | null; receipt: JsonObject | null;
}
export interface WorkflowEvent { id: number; task_id: string; actor_id: string; action: string; revision: number; created_at: string; note: string }
export interface WorkflowDetail extends WorkflowTask { events: WorkflowEvent[] }
export interface ChartResource { type: string; id: string; version: string | null; recorded_at: string | null; data: JsonObject }
export interface ClinicalChart { patient_id: string; source: string; fetched_at: string; resources: ChartResource[]; unavailable: string[] }
export interface ReviewPacket { agent_id: string; summary: string; source_references: string[]; missing_information: string[]; suggested_next_step: string; persisted: false }
export type MedicationDisposition = "taking_as_listed" | "reports_not_taking" | "needs_clarification";
export interface MedicationSource { source_reference: string; resource_type: "MedicationRequest" | "MedicationStatement" | "AllergyIntolerance"; label: string; version: string | null; recorded_at: string | null; review_required: boolean; data: JsonObject }
export interface MedicationSnapshot { id: string; task_id: string; patient_id: string; captured_at: string; source: string; source_hash: string; medications: MedicationSource[]; allergies: MedicationSource[]; unavailable: string[]; issues: string[] }
export interface MedicationReconciliationRecord { snapshot_id: string; reviews: { source_reference: string; disposition: MedicationDisposition; patient_report: string | null }[]; reported_additions: string[]; allergies_reviewed: boolean; note: string | null }
export interface SavedMedicationReview { revision: number; snapshot: MedicationSnapshot; reconciliation: MedicationReconciliationRecord }
export type WorkflowCommand =
  | { action: "revise"; revision: number; payload: JsonObject; note: string }
  | { action: "assign"; revision: number; assignee: string }
  | { action: "decision"; revision: number; decision: "approve" | "reject"; note: string }
  | { action: "execute"; revision: number }
  | { action: "cancel"; revision: number; note: string }
  | { action: "reconcile"; revision: number; outcome: "completed" | "failed"; external_reference: string; note: string };

export class WorkflowApiError extends Error {
  readonly kind: WorkflowErrorKind;
  constructor(kind: WorkflowErrorKind, message: string) {
    super(message); this.name = "WorkflowApiError"; this.kind = kind;
  }
}
const FAILED = "The workbench returned an unexpected response. Refresh and try again.";
const fail = (): never => { throw new WorkflowApiError("failed", FAILED); };
const isRecord = (value: unknown): value is Record<string, unknown> => typeof value === "object" && value !== null && !Array.isArray(value);
const isRole = (value: unknown): value is StaffRole => typeof value === "string" && ROLES.some((role) => role === value);
const isKind = (value: unknown): value is TaskKind => typeof value === "string" && TASK_KINDS.some((kind) => kind === value);
const isStatus = (value: unknown): value is TaskStatus => typeof value === "string" && TASK_STATUSES.some((status) => status === value);
const isNullableString = (value: unknown): value is string | null => value === null || typeof value === "string";
const isRevision = (value: unknown): value is number => typeof value === "number" && Number.isSafeInteger(value) && value >= 1;
const strings = (value: unknown): string[] => Array.isArray(value) && value.every((item) => typeof item === "string") ? value : fail();
function isJson(value: unknown, depth = 0): value is JsonValue {
  if (depth > 20) return false;
  if (value === null || typeof value === "string" || typeof value === "boolean") return true;
  if (typeof value === "number") return Number.isFinite(value);
  if (Array.isArray(value)) return value.every((item) => isJson(item, depth + 1));
  return isRecord(value) && Object.values(value).every((item) => isJson(item, depth + 1));
}
const isJsonObject = (value: unknown): value is JsonObject => isRecord(value) && isJson(value);

export function parseTask(raw: unknown): WorkflowTask {
  if (!isRecord(raw) || typeof raw.id !== "string" || typeof raw.clinic_id !== "string" ||
      !isNullableString(raw.patient_id) || !isKind(raw.kind) || typeof raw.title !== "string" ||
      !isJsonObject(raw.payload) || !isStatus(raw.status) || !isRevision(raw.revision) ||
      typeof raw.content_hash !== "string" || !isNullableString(raw.assigned_to) ||
      typeof raw.created_by !== "string" || typeof raw.created_at !== "string" || typeof raw.updated_at !== "string" ||
      !(raw.receipt === null || isJsonObject(raw.receipt))) return fail();
  let approval: TaskApproval | null = null;
  if (raw.approval !== null) {
    const a = raw.approval;
    if (!isRecord(a) || typeof a.actor_id !== "string" || !isRole(a.role) || !isRevision(a.revision) ||
        typeof a.content_hash !== "string" || typeof a.decided_at !== "string" || typeof a.note !== "string") return fail();
    approval = { actor_id: a.actor_id, role: a.role, revision: a.revision, content_hash: a.content_hash, decided_at: a.decided_at, note: a.note };
  }
  return { id: raw.id, clinic_id: raw.clinic_id, patient_id: raw.patient_id, kind: raw.kind, title: raw.title,
    payload: raw.payload, status: raw.status, revision: raw.revision, content_hash: raw.content_hash,
    assigned_to: raw.assigned_to, created_by: raw.created_by, created_at: raw.created_at, updated_at: raw.updated_at,
    approval, receipt: raw.receipt };
}
export function parseDetail(raw: unknown): WorkflowDetail {
  const task = parseTask(raw);
  if (!isRecord(raw) || !Array.isArray(raw.events)) return fail();
  const events = raw.events.map((e): WorkflowEvent => {
    if (!isRecord(e) || typeof e.id !== "number" || !Number.isSafeInteger(e.id) || typeof e.task_id !== "string" || e.task_id !== task.id ||
        typeof e.actor_id !== "string" || typeof e.action !== "string" || !isRevision(e.revision) ||
        typeof e.created_at !== "string" || typeof e.note !== "string") return fail();
    return { id: e.id, task_id: e.task_id, actor_id: e.actor_id, action: e.action, revision: e.revision, created_at: e.created_at, note: e.note };
  });
  return { ...task, events };
}
export function parsePlatform(raw: unknown): Platform {
  if (!isRecord(raw) || !isRecord(raw.actor) || typeof raw.actor.id !== "string" ||
      typeof raw.actor.clinic_id !== "string" || !isRole(raw.actor.role) || !Array.isArray(raw.agents) || !Array.isArray(raw.connectors)) return fail();
  const actor = { id: raw.actor.id, clinic_id: raw.actor.clinic_id, role: raw.actor.role };
  const agents = raw.agents.map((a): AgentCapability => {
    if (!isRecord(a) || typeof a.id !== "string" || typeof a.name !== "string" || typeof a.description !== "string" || typeof a.audience !== "string") return fail();
    return { id: a.id, name: a.name, description: a.description, capabilities: strings(a.capabilities), audience: a.audience };
  });
  const connectors = raw.connectors.map((c): ConnectorCapability => {
    if (!isRecord(c) || typeof c.id !== "string" || typeof c.name !== "string" || typeof c.description !== "string" || typeof c.configured !== "boolean" || typeof c.sandbox !== "boolean") return fail();
    return { id: c.id, name: c.name, description: c.description, configured: c.configured, sandbox: c.sandbox,
      operations: strings(c.operations), permissions: strings(c.permissions), data_categories: strings(c.data_categories) };
  });
  const features = raw.features;
  const taskKinds = raw.task_kinds === undefined ? [...TASK_KINDS] : Array.isArray(raw.task_kinds) ? raw.task_kinds.map((kind) => isKind(kind) ? kind : fail()) : fail();
  if (features !== undefined && (!isRecord(features) || typeof features.medication_workbench !== "boolean")) return fail();
  return { actor, agents, connectors, task_kinds: taskKinds, features: { medication_workbench: isRecord(features) && features.medication_workbench === true, automation: isRecord(features) && features.automation === true } };
}
export interface DeliveryJob { id: string; kind: 'reminder' | 'staff_alert'; task_id: string; task_revision: number; actor_id: string; due_at: string; expires_at: string | null; status: string; outcome: string }
export function parseDeliveryJob(raw: unknown): DeliveryJob {
  if (!isRecord(raw) || typeof raw.id !== 'string' || (raw.kind !== 'reminder' && raw.kind !== 'staff_alert') || typeof raw.task_id !== 'string' || !isRevision(raw.task_revision) || typeof raw.actor_id !== 'string' || typeof raw.due_at !== 'string' || !isNullableString(raw.expires_at) || typeof raw.status !== 'string' || typeof raw.outcome !== 'string') return fail();
  return { id: raw.id, kind: raw.kind, task_id: raw.task_id, task_revision: raw.task_revision, actor_id: raw.actor_id, due_at: raw.due_at, expires_at: raw.expires_at, status: raw.status, outcome: raw.outcome };
}
export async function getDeliveryJobs(token: string, taskId: string): Promise<DeliveryJob[]> {
  const raw = await request({ token, path: `/automation/jobs?task_id=${encodeURIComponent(taskId)}` });
  if (!isRecord(raw) || !Array.isArray(raw.jobs)) return fail();
  return raw.jobs.map(parseDeliveryJob).map((job) => job.task_id === taskId ? job : fail());
}
export async function scheduleReminder(token: string, taskId: string, revision: number, dueAt: string): Promise<DeliveryJob> {
  const job = parseDeliveryJob(await request({ token, path: `/workflows/${encodeURIComponent(taskId)}/schedule`, body: { revision, due_at: dueAt } }));
  return job.task_id === taskId && job.task_revision === revision ? job : fail();
}
export async function cancelDeliveryJob(token: string, jobId: string): Promise<DeliveryJob> {
  const job = parseDeliveryJob(await request({ token, path: `/automation/jobs/${encodeURIComponent(jobId)}/cancel`, body: {} }));
  return job.id === jobId ? job : fail();
}
export async function closeDeliveryJob(token: string, jobId: string, note: string): Promise<DeliveryJob> {
  const job = parseDeliveryJob(await request({ token, path: `/automation/jobs/${encodeURIComponent(jobId)}/close`, body: { note } }));
  return job.id === jobId && job.status === 'closed' ? job : fail();
}
export async function setCommunicationPreference(token: string, patientId: string, connectorId: string, optedOut: boolean, note: string): Promise<void> {
  const raw = await request({ token, path: `/communication-preferences/${encodeURIComponent(patientId)}`, body: { connector_id: connectorId, opted_out: optedOut, note } });
  if (!isRecord(raw) || raw.patient_id !== patientId || raw.connector_id !== connectorId || raw.opted_out !== optedOut) return fail();
}
export async function getCommunicationPreference(token: string, patientId: string, connectorId: string): Promise<boolean> {
  const raw = await request({ token, path: `/communication-preferences/${encodeURIComponent(patientId)}?connector_id=${encodeURIComponent(connectorId)}` });
  if (!isRecord(raw) || raw.patient_id !== patientId || raw.connector_id !== connectorId || typeof raw.opted_out !== 'boolean') return fail();
  return raw.opted_out;
}
export interface SmsPreference { task_id: string; revision: number; recipient_suppressed: boolean; sms_stop_event_id: string | null; sms_resume_requested: boolean }
function smsPreference(raw: unknown, taskId: string, revision: number): SmsPreference {
  if (!isRecord(raw) || raw.task_id !== taskId || raw.revision !== revision || typeof raw.recipient_suppressed !== 'boolean' || !isNullableString(raw.sms_stop_event_id) || typeof raw.sms_resume_requested !== 'boolean') return fail();
  return { task_id: taskId, revision, recipient_suppressed: raw.recipient_suppressed, sms_stop_event_id: raw.sms_stop_event_id, sms_resume_requested: raw.sms_resume_requested };
}
export async function getSmsPreference(token: string, taskId: string, revision: number): Promise<SmsPreference> {
  return smsPreference(await request({ token, path: `/workflows/${encodeURIComponent(taskId)}/sms-preference?revision=${revision}` }), taskId, revision);
}
export async function resumeSmsRecipient(token: string, taskId: string, revision: number, stopEventId: string, note: string): Promise<SmsPreference> {
  return smsPreference(await request({ token, path: `/workflows/${encodeURIComponent(taskId)}/sms-resume`, body: { revision, stop_event_id: stopEventId, note } }), taskId, revision);
}
export function parseMedicationSnapshot(raw: unknown): MedicationSnapshot {
  if (!isRecord(raw) || typeof raw.id !== "string" || !/^MDS-[a-f0-9]{32}$/.test(raw.id) || typeof raw.task_id !== "string" || typeof raw.patient_id !== "string" || typeof raw.captured_at !== "string" || typeof raw.source !== "string" || typeof raw.source_hash !== "string" || !/^[a-f0-9]{64}$/.test(raw.source_hash)) return fail();
  function sources(value: unknown, allergies: boolean): MedicationSource[] {
    if (!Array.isArray(value)) return fail();
    return value.map((item): MedicationSource => {
      if (!isRecord(item) || typeof item.source_reference !== "string" || typeof item.label !== "string" || !isNullableString(item.version) || !isNullableString(item.recorded_at) || typeof item.review_required !== "boolean" || !isJsonObject(item.data)) return fail();
      const kind = item.resource_type;
      if (kind !== "MedicationRequest" && kind !== "MedicationStatement" && kind !== "AllergyIntolerance") return fail();
      if (allergies !== (kind === "AllergyIntolerance")) return fail();
      return { source_reference: item.source_reference, resource_type: kind, label: item.label, version: item.version, recorded_at: item.recorded_at, review_required: item.review_required, data: item.data };
    });
  }
  const medications = sources(raw.medications, false), allergies = sources(raw.allergies, true);
  const refs = medications.concat(allergies).map((item) => item.source_reference);
  if (new Set(refs).size !== refs.length) return fail();
  return { id: raw.id, task_id: raw.task_id, patient_id: raw.patient_id, captured_at: raw.captured_at, source: raw.source, source_hash: raw.source_hash,
    medications, allergies, unavailable: strings(raw.unavailable), issues: strings(raw.issues) };
}
export function parseSavedMedicationReview(raw: unknown): SavedMedicationReview {
  if (!isRecord(raw) || !isRevision(raw.revision) || !isRecord(raw.reconciliation)) return fail();
  const snapshot = parseMedicationSnapshot(raw.snapshot), r = raw.reconciliation;
  if (r.snapshot_id !== snapshot.id || !Array.isArray(r.reviews) || typeof r.allergies_reviewed !== "boolean" || !isNullableString(r.note)) return fail();
  const reviews = r.reviews.map((item): MedicationReconciliationRecord['reviews'][number] => {
    if (!isRecord(item) || typeof item.source_reference !== "string" || !isNullableString(item.patient_report)) return fail();
    const disposition = item.disposition;
    if (disposition !== "taking_as_listed" && disposition !== "reports_not_taking" && disposition !== "needs_clarification") return fail();
    return { source_reference: item.source_reference, disposition, patient_report: item.patient_report };
  });
  return { revision: raw.revision, snapshot, reconciliation: { snapshot_id: snapshot.id, reviews,
    reported_additions: strings(r.reported_additions), allergies_reviewed: r.allergies_reviewed, note: r.note } };
}
export function parseChart(raw: unknown): ClinicalChart {
  if (!isRecord(raw) || typeof raw.patient_id !== "string" || typeof raw.source !== "string" || typeof raw.fetched_at !== "string" || !Array.isArray(raw.resources)) return fail();
  const resources = raw.resources.map((r): ChartResource => {
    if (!isRecord(r) || typeof r.type !== "string" || typeof r.id !== "string" || !isNullableString(r.version) || !isNullableString(r.recorded_at) || !isJsonObject(r.data)) return fail();
    return { type: r.type, id: r.id, version: r.version, recorded_at: r.recorded_at, data: r.data };
  });
  return { patient_id: raw.patient_id, source: raw.source, fetched_at: raw.fetched_at, resources, unavailable: strings(raw.unavailable) };
}
export function parsePacket(raw: unknown): ReviewPacket {
  if (!isRecord(raw) || typeof raw.agent_id !== "string" || typeof raw.summary !== "string" || typeof raw.suggested_next_step !== "string" || raw.persisted !== false) return fail();
  return { agent_id: raw.agent_id, summary: raw.summary, suggested_next_step: raw.suggested_next_step,
    source_references: strings(raw.source_references), missing_information: strings(raw.missing_information), persisted: false };
}

export function isClinical(kind: TaskKind): boolean { return CLINICAL_KINDS.some((value) => value === kind); }
export function canReadChart(role: StaffRole): boolean { return role === "nurse" || role === "clinician" || role === "admin"; }
export function canAuthorClinical(role: StaffRole): boolean { return role === "nurse" || role === "clinician"; }
export function canMutateTask(task: WorkflowTask, role: StaffRole): boolean {
  return role !== "caller" && role !== "auditor" && ["submitted", "in_review", "approved", "failed"].some((status) => status === task.status);
}
export function canReviseTask(task: WorkflowTask, role: StaffRole): boolean { return canMutateTask(task, role) && (!isClinical(task.kind) || canAuthorClinical(role)); }
export function canDecideTask(task: WorkflowTask, role: StaffRole): boolean { return canMutateTask(task, role) && (!isClinical(task.kind) || role === "clinician"); }
export function canReconcileTask(task: WorkflowTask, role: StaffRole): boolean {
  return task.status === "uncertain" && role !== "caller" && role !== "auditor" && (!isClinical(task.kind) || role === "clinician");
}
export function canExecuteTask(task: WorkflowTask, role: StaffRole): boolean {
  return canDecideTask(task, role) && task.status === "approved" && task.approval !== null &&
    task.approval.revision === task.revision && task.approval.content_hash === task.content_hash;
}

async function request({ token, path, body }: { token: string; path: string; body?: JsonObject }): Promise<unknown> {
  let response: Response;
  try {
    response = await fetch(`/api/staff${path}`, {
      method: body === undefined ? "GET" : "POST", cache: "no-store",
      headers: { Authorization: `Bearer ${token}`, ...(body === undefined ? {} : { "Content-Type": "application/json" }) },
      ...(body === undefined ? {} : { body: JSON.stringify(body) }), signal: AbortSignal.timeout(30_000),
    });
  } catch {
    throw new WorkflowApiError("unreachable", "The server could not be reached. Refresh to check the outcome before repeating an action.");
  }
  if (!response.ok) {
    const failures: Record<number, [WorkflowErrorKind, string]> = {
      401: ["unauthorized", "Your staff credential was not accepted or has expired. Sign in again."],
      403: ["forbidden", "Your staff role does not permit this action."],
      404: ["not_found", "This item is unavailable in your clinic, or the workflow service is not enabled."],
      409: ["conflict", "This request changed or is no longer in the required state. Review its latest revision before trying again."],
      422: ["invalid", "The request is incomplete or this capability is unavailable. Check the fields and connector status."],
      429: ["rate_limited", "Too many requests. Wait a moment before trying again."],
      503: ["unavailable", "This service is unavailable. Your request has not been confirmed; refresh before trying again."],
    };
    const [kind, message] = failures[response.status] ?? ["failed", "The action could not be confirmed. Refresh to check the request before trying again."];
    throw new WorkflowApiError(kind, message);
  }
  try { return await response.json(); } catch { return fail(); }
}
export async function getPlatform(token: string): Promise<Platform> { return parsePlatform(await request({ token, path: "/platform" })); }
export async function listWorkflows({ token, status = "all", kind = "all" }: { token: string; status?: TaskStatus | "all"; kind?: TaskKind | "all" }): Promise<WorkflowTask[]> {
  const query = new URLSearchParams();
  if (status !== "all") query.set("status", status);
  if (kind !== "all") query.set("kind", kind);
  const raw = await request({ token, path: `/workflows${query.size ? `?${query}` : ""}` });
  if (!isRecord(raw) || !Array.isArray(raw.tasks)) return fail();
  return raw.tasks.map(parseTask);
}
export async function getWorkflow({ token, taskId }: { token: string; taskId: string }): Promise<WorkflowDetail> {
  const result = parseDetail(await request({ token, path: `/workflows/${encodeURIComponent(taskId)}` }));
  return result.id === taskId ? result : fail();
}
export async function createWorkflow({ token, kind, payload, title, patientId }: { token: string; kind: TaskKind; payload: JsonObject; title?: string; patientId?: string }): Promise<WorkflowTask> {
  const result = parseTask(await request({ token, path: "/workflows", body: { kind, payload, ...(title ? { title } : {}), ...(patientId ? { patient_id: patientId } : {}) } }));
  return result.kind === kind && (!patientId || result.patient_id === patientId) ? result : fail();
}
export async function mutateWorkflow({ token, taskId, command }: { token: string; taskId: string; command: WorkflowCommand }): Promise<WorkflowTask> {
  const { action, ...body } = command;
  const result = parseTask(await request({ token, path: `/workflows/${encodeURIComponent(taskId)}/${action}`, body }));
  return result.id === taskId ? result : fail();
}
export async function getClinicalChart({ token, patientId }: { token: string; patientId: string }): Promise<ClinicalChart> {
  const result = parseChart(await request({ token, path: `/clinical/${encodeURIComponent(patientId)}` }));
  return result.patient_id === patientId ? result : fail();
}
export async function prepareReviewPacket({ token, taskId, revision }: { token: string; taskId: string; revision: number }): Promise<ReviewPacket> {
  return parsePacket(await request({ token, path: `/workflows/${encodeURIComponent(taskId)}/agent-draft`, body: { revision } }));
}
export async function captureMedicationSnapshot({ token, taskId, patientId, revision }: { token: string; taskId: string; patientId: string; revision: number }): Promise<MedicationSnapshot> {
  const snapshot = parseMedicationSnapshot(await request({ token, path: `/workflows/${encodeURIComponent(taskId)}/medication-snapshot`, body: { revision } }));
  return snapshot.task_id === taskId && snapshot.patient_id === patientId ? snapshot : fail();
}
export async function getSavedMedicationReview({ token, taskId, patientId, revision }: { token: string; taskId: string; patientId: string; revision: number }): Promise<SavedMedicationReview> {
  const saved = parseSavedMedicationReview(await request({ token, path: `/workflows/${encodeURIComponent(taskId)}/medication-snapshot?revision=${revision}` }));
  return saved.snapshot.task_id === taskId && saved.snapshot.patient_id === patientId && saved.revision === revision ? saved : fail();
}
