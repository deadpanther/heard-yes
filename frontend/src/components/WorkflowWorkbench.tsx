"use client";

import { WorkspaceShell, AccessHelp } from "@/components/WorkspaceShell";
import { searchRequests } from "@/lib/requestSearch";
import { focusedRequest } from "@/lib/workspaceLinks";
import { type FormEvent, useCallback, useEffect, useRef, useState } from "react";
import { Icon } from "@/components/Icon";
import { MedicationReconciliation } from "@/components/MedicationReconciliation";
import { SavedMedicationReview } from "@/components/SavedMedicationReview";
import { CommunicationDelivery } from "@/components/CommunicationDelivery";
import {
  TASK_STATUSES, WorkflowApiError, canAuthorClinical, canDecideTask,
  canExecuteTask, canMutateTask, canReadChart, canReconcileTask, canReviseTask, createWorkflow,
  getClinicalChart, getPlatform, getWorkflow, isClinical, listWorkflows,
  captureMedicationSnapshot, mutateWorkflow, prepareReviewPacket,
  type ClinicalChart, type ConnectorCapability, type JsonObject, type JsonValue,
  type MedicationSnapshot, type Platform, type ReviewPacket, type StaffRole, type TaskKind, type TaskStatus,
  type WorkflowCommand, type WorkflowDetail, type WorkflowTask,
} from "@/lib/workflowApi";

import { brand } from "@/lib/brand";

const KIND_LABEL: Record<TaskKind, string> = {
  intake: brand.clinical ? "Patient intake" : `${brand.contactLabel} intake`, communication: "Communication", refill: "Refill request",
  records: "Records request", referral: "Referral", billing: "Billing support",
  documentation: "Documentation draft", medication_review: "Medication review",
  results: "Results request", monitoring: "Monitoring report", knowledge: "Knowledge request", quality: "Quality review",
  waitlist: "Waitlist entry",
};
const STATUS_LABEL: Record<TaskStatus, string> = {
  submitted: "Submitted", in_review: "In review", approved: "Approved", rejected: "Rejected",
  running: "Running", completed: "Completed", failed: "Failed", uncertain: "Needs reconciliation", cancelled: "Cancelled",
};
const pretty = (value: string) => value.replaceAll("_", " ").replace(/^./, (letter) => letter.toUpperCase());
const when = (value: string) => {
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? "Time unavailable" : parsed.toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
};
const message = (error: unknown) => error instanceof WorkflowApiError ? error.message : "The request could not be completed. Refresh and try again.";
const receiptText = (receipt: JsonObject | null, key: string) => receipt && typeof receipt[key] === "string" ? receipt[key] : null;

type Field = { key: string; label: string; type?: "textarea" | "lines" | "pairs" | "checkbox" | "connector"; required?: boolean; help?: string; clinicalAuthor?: boolean; max?: number };
const FIELDS: Record<TaskKind, readonly Field[]> = {
  intake: [
    { key: "reason", label: "Reason for visit", type: "textarea", required: true },
    { key: "answers", label: "Questionnaire answers", type: "pairs", help: "One question: answer pair per line. These are patient-reported facts." },
    { key: "language", label: "Preferred language" }, { key: "accessibility", label: "Accessibility needs", type: "textarea" },
  ],
  communication: [
    { key: "connector_id", label: "Delivery connector", type: "connector", required: true },
    { key: "recipient", label: "Recipient", required: true, help: "Use the address or number permitted by the selected connector." },
    { key: "subject", label: "Subject" }, { key: "body", label: "Exact message", type: "textarea", required: true },
    { key: "consent", label: "The patient has consented to this message and destination", type: "checkbox" },
    { key: "appointment_id", label: "Appointment reference" },
    { key: "start_time", label: "Appointment or calendar start", help: "Scheduled reminders require the current appointment time as ISO date/time with a UTC offset." },
    { key: "end_time", label: "Appointment or calendar end" }, { key: "timezone", label: "Calendar time zone", help: "IANA zone, for example America/New_York." },
  ],
  refill: [
    { key: "medication", label: "Requested medication", required: true },
    { key: "pharmacy", label: "Requested pharmacy", required: true },
    { key: "remaining_supply", label: "Reported remaining supply" },
    { key: "concerns", label: "Patient-reported concerns", type: "textarea" },
  ],
  records: [{ key: "request", label: "Records request", type: "textarea", required: true }, { key: "record_types", label: "Requested record types", type: "lines", max: 20 }],
  referral: [{ key: "specialty", label: "Specialty", required: true }, { key: "reason", label: "Referral request", type: "textarea", required: true }, { key: "destination", label: "Requested destination" }],
  billing: [{ key: "question", label: "Billing question", type: "textarea", required: true }, { key: "insurance_plan", label: "Reported insurance plan" }, { key: "claim_reference", label: "Claim reference" }],
  documentation: [{ key: "encounter_reference", label: "Encounter reference", required: true }, { key: "draft", label: "Unsigned documentation draft", type: "textarea", required: true }, { key: "sources", label: "Source references", type: "lines" }],
  medication_review: [
    { key: "request", label: "Medication review request", type: "textarea", required: true },
    { key: "medication", label: "Medication named in the request" },
    { key: "current_medications", label: "Reported current medications", type: "lines", max: 50 },
    { key: "reported_allergies", label: "Reported allergies", type: "lines", max: 50 },
    { key: "draft", label: "Unsigned review draft", type: "textarea", clinicalAuthor: true },
    { key: "sources", label: "Clinical source references", type: "lines", clinicalAuthor: true },
    { key: "missing_information", label: "Information still needed", type: "lines", clinicalAuthor: true },
  ],
  results: [{ key: "request", label: "Results request", type: "textarea", required: true }, { key: "result_reference", label: "Result reference" }, { key: "clinician_explanation", label: "Clinician-authored explanation", type: "textarea", clinicalAuthor: true }],
  monitoring: [{ key: "measurement", label: "Reported measurement", required: true }, { key: "value", label: "Reported value and units", required: true }, { key: "recorded_at", label: "Reported measurement time" }, { key: "care_plan_reference", label: "Care plan reference" }, { key: "reported_symptoms", label: "Reported symptoms", type: "textarea" }],
  knowledge: [{ key: "question", label: "Question", type: "textarea", required: true }, { key: "source_references", label: "Approved source references", type: "lines" }],
  quality: [{ key: "concern", label: "Operational concern", type: "textarea", required: true }, { key: "workflow_reference", label: "Workflow reference" }],
  waitlist: [
    { key: "provider_id", label: "Provider ID", required: true }, { key: "provider_name", label: "Provider name", required: true },
    { key: "earliest_date", label: "Earliest date (YYYY-MM-DD)", required: true }, { key: "latest_date", label: "Latest date (YYYY-MM-DD)", required: true },
    { key: "preferred_days", label: "Preferred days", type: "lines", help: "One per line: mon, tue, wed, thu, fri, sat or sun.", max: 7 },
    { key: "time_of_day", label: "Time of day (morning, afternoon or evening)" },
    { key: "consent", label: "The patient agreed to texts about openings at the number on file", type: "checkbox" },
  ],
};
const CONNECTOR_IDS = ["sandbox.message", "smtp.email", "twilio.sms", "phone.call", "google.calendar", "microsoft.calendar"];

function fieldValue(payload: JsonObject | undefined, field: Field): string {
  const value = payload?.[field.key];
  if (typeof value === "string") return value;
  if (field.type === "lines" && Array.isArray(value)) return value.filter((item) => typeof item === "string").join("\n");
  if (field.type === "pairs" && value && typeof value === "object" && !Array.isArray(value)) return Object.entries(value).map(([key, answer]) => `${key}: ${String(answer)}`).join("\n");
  if (field.key === "connector_id") return "sandbox.message";
  if (field.key === "subject") return brand.clinical ? "Clinic notification" : `${brand.businessName} notification`;
  return "";
}
function fieldsFor(kind: TaskKind, role: StaffRole): readonly Field[] {
  return FIELDS[kind].filter((field) => (!field.clinicalAuthor || canAuthorClinical(role)) && (brand.clinical || field.key !== "insurance_plan"))
    .map((field) => brand.clinical ? field : { ...field,
      label: field.label.replaceAll("patient", brand.contactLabel.toLowerCase()).replaceAll("Patient", brand.contactLabel),
      help: field.help?.replaceAll("patient", brand.contactLabel.toLowerCase()) });
}
function payloadFromForm(form: FormData, fields: readonly Field[]): JsonObject {
  const payload: JsonObject = {};
  for (const field of fields) {
    if (field.type === "checkbox") { payload[field.key] = form.get(field.key) === "on"; continue; }
    const raw = form.get(field.key);
    const value = typeof raw === "string" ? raw.trim() : "";
    if (!value && field.required) throw new Error(`${field.label} is required.`);
    if (field.type === "lines") {
      const items = value.split("\n").map((item) => item.trim()).filter(Boolean);
      if (items.length > (field.max ?? 30) || items.some((item) => item.length > 200)) throw new Error(`${field.label}: use at most ${field.max ?? 30} lines of 200 characters each.`);
      payload[field.key] = items;
    } else if (field.type === "pairs") {
      const answers: [string, string][] = [];
      const questions = new Set<string>();
      const lines = value.split("\n").filter((line) => line.trim());
      if (lines.length > 30) throw new Error("Use at most 30 questionnaire answers.");
      for (const line of lines) {
        const colon = line.indexOf(":");
        const key = line.slice(0, colon).trim();
        const answer = line.slice(colon + 1).trim();
        if (colon < 1 || !answer || answer.length > 4000 || key.length > 200 || questions.has(key)) throw new Error("Each questionnaire line needs a unique question: answer pair.");
        answers.push([key, answer]); questions.add(key);
      }
      payload[field.key] = Object.fromEntries(answers);
    } else if (value) payload[field.key] = value;
  }
  return payload;
}

function PayloadFields({ kind, role, connectors, initial, prefix, disabled }: { kind: TaskKind; role: StaffRole; connectors: ConnectorCapability[]; initial?: JsonObject; prefix: string; disabled: boolean }) {
  return <div className="wb-fields">{fieldsFor(kind, role).map((field) => {
    const id = `${prefix}-${field.key}`;
    if (field.type === "checkbox") return <label className="wb-checkbox" key={field.key} htmlFor={id}><input id={id} name={field.key} type="checkbox" defaultChecked={initial?.[field.key] === true} disabled={disabled} /><span>{field.label}</span></label>;
    return <label className={field.type === "textarea" || field.type === "lines" || field.type === "pairs" ? "wb-field wb-field-wide" : "wb-field"} key={field.key} htmlFor={id}>
      <span>{field.label}{field.required && <span aria-hidden="true"> *</span>}</span>
      {field.type === "connector" ? <select id={id} name={field.key} defaultValue={fieldValue(initial, field)} disabled={disabled}>{CONNECTOR_IDS.map((connectorId) => {
        const connector = connectors.find((c) => c.id === connectorId);
        return <option key={connectorId} value={connectorId} disabled={!connector?.configured}>{connector?.name ?? connectorId}{!connector?.configured ? " — unavailable" : connector.sandbox ? " — sandbox only" : ""}</option>;
      })}</select> : field.type === "textarea" || field.type === "lines" || field.type === "pairs" ? <textarea id={id} name={field.key} rows={field.type === "textarea" ? 4 : 3} defaultValue={fieldValue(initial, field)} maxLength={field.type === "textarea" ? 4000 : 12_000} required={field.required} readOnly={disabled} /> : <input id={id} name={field.key} defaultValue={fieldValue(initial, field)} maxLength={200} required={field.required} readOnly={disabled} />}
      {(field.help || field.type === "lines") && <small>{field.help ?? "One item per line. Keep each source or reported fact separate."}</small>}
    </label>;
  })}</div>;
}

export function WorkflowWorkbench() {
  const [credential, setCredential] = useState("");
  const [token, setToken] = useState<string | null>(null);
  const [platform, setPlatform] = useState<Platform | null>(null);
  const [tab, setTab] = useState<"requests" | "agents" | "connectors">("requests");
  const [status, setStatus] = useState<TaskStatus | "all">("all");
  const [kind, setKind] = useState<TaskKind | "all">("all");
  const [tasks, setTasks] = useState<WorkflowTask[]>([]);
  const [query, setQuery] = useState("");
  const [selected, setSelected] = useState<string | null>(null);
  const [detail, setDetail] = useState<WorkflowDetail | null>(null);
  const [editing, setEditing] = useState<WorkflowTask | null>(null);
  const [creating, setCreating] = useState(false);
  const [createKind, setCreateKind] = useState<TaskKind>("intake");
  const [chart, setChart] = useState<ClinicalChart | null>(null);
  const [packet, setPacket] = useState<ReviewPacket | null>(null);
  const [medicationSnapshot, setMedicationSnapshot] = useState<{ data: MedicationSnapshot; revision: number } | null>(null);
  const [visibleMedicationEvidence, setVisibleMedicationEvidence] = useState<{ taskId: string; revision: number } | null>(null);
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(false);
  const [detailLoading, setDetailLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [refreshed, setRefreshed] = useState<Date | null>(null);
  const [reload, setReload] = useState(0);
  const requestKinds = platform?.task_kinds ?? [];
  const epoch = useRef(0);
  const selectedRef = useRef<string | null>(null);
  const detailSequence = useRef(0);
  const actionLock = useRef(false);
  const signOut = useCallback(() => {
    setVisibleMedicationEvidence(null);
    epoch.current += 1; detailSequence.current += 1; selectedRef.current = null; actionLock.current = false;
    setToken(null); setCredential(""); setPlatform(null); setTasks([]); setQuery(""); setSelected(null); setDetail(null); setEditing(null);
    setChart(null); setPacket(null); setMedicationSnapshot(null); setBusy(false); setLoading(false); setDetailLoading(false); setCreating(false); setNotice(null); setRefreshed(null);
  }, []);
  const fail = useCallback((problem: unknown) => {
    if (problem instanceof WorkflowApiError && problem.kind === "unauthorized") signOut();
    setError(message(problem));
  }, [signOut]);
  useEffect(() => () => { epoch.current += 1; detailSequence.current += 1; }, []);

  useEffect(() => {
    if (!token) return;
    let live = true;
    const currentEpoch = epoch.current;
    const fetchList = () => {
      setLoading(true);
      void listWorkflows({ token, status, kind }).then((next) => {
        if (!live || epoch.current !== currentEpoch) return;
        setTasks(next); setRefreshed(new Date());
      }).catch((problem: unknown) => { if (live && epoch.current === currentEpoch) fail(problem); }).finally(() => { if (live && epoch.current === currentEpoch) setLoading(false); });
    };
    fetchList();
    const timer = setInterval(() => { if (document.visibilityState === "visible" && !actionLock.current) fetchList(); }, 30_000);
    return () => { live = false; clearInterval(timer); };
  }, [token, status, kind, reload, fail]);

  useEffect(() => {
    if (!token || !selected) return;
    let live = true;
    const currentEpoch = epoch.current;
    const sequence = ++detailSequence.current;
    void getWorkflow({ token, taskId: selected }).then((next) => {
      if (live && epoch.current === currentEpoch && sequence === detailSequence.current) setDetail(next);
    }).catch((problem: unknown) => { if (live && epoch.current === currentEpoch && sequence === detailSequence.current) fail(problem); }).finally(() => {
      if (live && epoch.current === currentEpoch && sequence === detailSequence.current) setDetailLoading(false);
    });
    return () => { live = false; };
  }, [selected, token, fail]);

  async function login(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (actionLock.current || !credential.trim()) return;
    actionLock.current = true; setBusy(true); setError(null);
    const currentEpoch = epoch.current;
    const nextToken = credential.trim();
    try {
      const nextPlatform = await getPlatform(nextToken);
      if (epoch.current !== currentEpoch) return;
      if (nextPlatform.actor.role === "caller") throw new WorkflowApiError("forbidden", "A staff credential is required for this workbench.");
      setPlatform(nextPlatform); setToken(nextToken); setCredential("");
      const focused = focusedRequest(window.location.hash);
      if (focused) {
        selectedRef.current = focused;
        setSelected(focused); setDetailLoading(true);
      }
    } catch (problem) { if (epoch.current === currentEpoch) fail(problem); }
    finally { if (epoch.current === currentEpoch) { actionLock.current = false; setBusy(false); } }
  }
  function chooseTask(taskId: string | null) {
    if (actionLock.current) return;
    setVisibleMedicationEvidence(null);
    selectedRef.current = taskId; detailSequence.current += 1;
    setSelected(taskId); setDetail(null); setEditing(null); setChart(null); setPacket(null); setMedicationSnapshot(null); setError(null); setNotice(null); setDetailLoading(taskId !== null);
  }
  async function refreshDetail(taskId: string, currentEpoch: number) {
    if (!token) return;
    const sequence = ++detailSequence.current;
    const next = await getWorkflow({ token, taskId });
    if (epoch.current === currentEpoch && selectedRef.current === taskId && sequence === detailSequence.current) setDetail(next);
  }
  async function act(command: WorkflowCommand): Promise<boolean> {
    if (!token || !detail || actionLock.current) return false;
    actionLock.current = true; setBusy(true); setError(null); setNotice(null);
    const currentEpoch = epoch.current, taskId = detail.id;
    try {
      await mutateWorkflow({ token, taskId, command });
      if (epoch.current !== currentEpoch) return false;
      await refreshDetail(taskId, currentEpoch);
      if (epoch.current !== currentEpoch) return false;
      setPacket(null); setMedicationSnapshot(null); setReload((n) => n + 1);
      setNotice(command.action === "execute" ? "The request outcome was refreshed from the server. Check its receipt below." : "The latest revision is loaded.");
      return true;
    } catch (problem) {
      if (epoch.current !== currentEpoch) return false;
      fail(problem);
      if (!(problem instanceof WorkflowApiError && problem.kind === "unauthorized")) {
        try { await refreshDetail(taskId, currentEpoch); setReload((n) => n + 1); } catch { /* Keep the original failure and never claim an outcome. */ }
      }
      return false;
    } finally { if (epoch.current === currentEpoch) { actionLock.current = false; setBusy(false); } }
  }
  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!platform || !token || actionLock.current) return;
    const form = new FormData(event.currentTarget);
    let payload: JsonObject;
    try { payload = payloadFromForm(form, fieldsFor(createKind, platform.actor.role)); }
    catch (problem) { setError(problem instanceof Error ? problem.message : "Check the form fields."); return; }
    actionLock.current = true; setBusy(true); setError(null); setNotice(null);
    const currentEpoch = epoch.current;
    try {
      const title = form.get("title"), patient = form.get("patient_id");
      const task = await createWorkflow({ token, kind: createKind, payload, title: typeof title === "string" ? title.trim() : undefined, patientId: typeof patient === "string" ? patient.trim() : undefined });
      if (epoch.current !== currentEpoch) return;
      selectedRef.current = task.id; setSelected(task.id); setDetail(null); setDetailLoading(true); setChart(null); setPacket(null); setEditing(null); setCreating(false); setMedicationSnapshot(null); setReload((n) => n + 1);
      setNotice("Request recorded for review. No external action has run.");
    } catch (problem) { if (epoch.current === currentEpoch) fail(problem); }
    finally { if (epoch.current === currentEpoch) { actionLock.current = false; setBusy(false); } }
  }
  async function loadChart() {
    if (!token || !detail?.patient_id || actionLock.current) return;
    actionLock.current = true; setBusy(true); setError(null);
    const currentEpoch = epoch.current, taskId = detail.id;
    try {
      const next = await getClinicalChart({ token, patientId: detail.patient_id });
      if (epoch.current === currentEpoch && selectedRef.current === taskId) setChart(next);
    } catch (problem) { if (epoch.current === currentEpoch) fail(problem); }
    finally { if (epoch.current === currentEpoch) { actionLock.current = false; setBusy(false); } }
  }
  async function loadMedications() {
    if (!token || !detail?.patient_id || actionLock.current) return;
    actionLock.current = true; setBusy(true); setError(null); setMedicationSnapshot(null);
    const currentEpoch = epoch.current, taskId = detail.id, revision = detail.revision;
    try {
      const data = await captureMedicationSnapshot({ token, taskId, revision, patientId: detail.patient_id });
      if (epoch.current === currentEpoch && selectedRef.current === taskId) setMedicationSnapshot({ data, revision });
    } catch (problem) { if (epoch.current === currentEpoch) fail(problem); }
    finally { if (epoch.current === currentEpoch) { actionLock.current = false; setBusy(false); } }
  }
  async function preparePacket() {
    if (!token || !detail || actionLock.current) return;
    actionLock.current = true; setBusy(true); setError(null);
    const currentEpoch = epoch.current, taskId = detail.id;
    try {
      const next = await prepareReviewPacket({ token, taskId, revision: detail.revision });
      if (epoch.current === currentEpoch && selectedRef.current === taskId) setPacket(next);
    } catch (problem) { if (epoch.current === currentEpoch) fail(problem); }
    finally { if (epoch.current === currentEpoch) { actionLock.current = false; setBusy(false); } }
  }
  const role = platform?.actor.role;
  const writable = role !== undefined && role !== "auditor" && role !== "caller";
  const waiting = tasks.filter((task) => task.status === "submitted" || task.status === "in_review").length;
  const visibleTasks = searchRequests(tasks, query);
  const attention = tasks.filter((task) => task.status === "uncertain" || task.status === "failed").length;

  return <div className="wb-page">
    <WorkspaceShell page="workbench" admin={role === "admin"} onSignOut={token ? () => { signOut(); setError(null); } : undefined}>
    <main className="wb-main">
      {!platform || !token ? <div className="wb-login-layout"><section className="wb-login-story"><p className="wb-eyebrow">A clearer path from request to outcome</p><h1>Review the work.<br />Keep people in control.</h1><p>{brand.clinical ? "One place for intake, care coordination, communication, and clinician review." : "One place for visits, administrative requests and staff communication."} Every action keeps its revision, approval, and receipt together.</p><div className="wb-trust"><Icon name="shield" /><span>Staff credentials stay in this tab. {brand.contactLabel} information is never stored in browser storage.</span></div></section><section className="wb-card wb-signin" aria-labelledby="wb-signin-heading"><p className="wb-eyebrow">Authorized staff</p><h2 id="wb-signin-heading">Open request review</h2><p>Use your personal staff token or an enrolled organization credential. Your role determines the actions available.</p><form onSubmit={(event) => void login(event)}><label className="wb-field" htmlFor="wb-credential"><span>Staff credential</span><input id="wb-credential" type="password" value={credential} onChange={(event) => setCredential(event.target.value)} autoComplete="off" spellCheck={false} required maxLength={16_384} readOnly={busy} /></label><button className="wb-button wb-button-primary" disabled={busy || !credential.trim()}>{busy ? "Checking access…" : "Sign in securely"}<Icon name="arrow" /></button></form><p className="wb-small">Closing this tab or signing out clears the credential from this interface.</p><AccessHelp />{error && <div className="wb-alert wb-alert-error" role="alert">{error}</div>}</section></div> : <>
        <section className="wb-page-heading"><div><p className="wb-eyebrow">{brand.clinical ? "Clinic operations" : "Business operations"}</p><h1>Every request, accounted for.</h1><p>Capture, review, and track the work that needs a person’s attention.</p></div><div className="wb-identity"><span className="wb-role">{pretty(platform.actor.role)}</span><strong>{platform.actor.id}</strong><small>{brand.clinical ? "Clinic" : "Business"} {platform.actor.clinic_id}</small></div></section>
        <div className="wb-review-boundary"><Icon name="shield" /><p>{brand.clinical ? "Clinical work stays in review. This workbench does not sign or transmit prescriptions. A completed clinical request means a review was recorded." : brand.disclaimer}</p></div>
        <div className="wb-tabs" role="tablist" aria-label="Workbench views">{(["requests", "agents", "connectors"] satisfies (typeof tab)[]).map((value) => <button key={value} id={`wb-tab-${value}`} role="tab" aria-controls={`wb-view-${value}`} aria-selected={tab === value} onClick={() => setTab(value)}>{pretty(value)}<span>{value === "requests" ? tasks.length : value === "agents" ? platform.agents.length : platform.connectors.length}</span></button>)}</div>
        {error && <div className="wb-alert wb-alert-error" role="alert">{error}</div>}{notice && <div className="wb-alert wb-alert-success" role="status">{notice}</div>}
        {tab === "agents" && <section id="wb-view-agents" role="tabpanel" aria-labelledby="wb-tab-agents"><div className="wb-section-heading"><div><h2>Specialists with a defined scope</h2><p>Roles share the same workflow safeguards. Capabilities come from the server’s registry.</p></div></div><div className="wb-catalog">{platform.agents.map((agent) => <article className="wb-card wb-capability" key={agent.id}><span className="wb-tag">{pretty(agent.audience)}</span><h3>{agent.name}</h3><p>{agent.description}</p><ul>{agent.capabilities.map((capability) => <li key={capability}>{pretty(capability)}</li>)}</ul></article>)}</div></section>}
        {tab === "connectors" && <section id="wb-view-connectors" role="tabpanel" aria-labelledby="wb-tab-connectors"><div className="wb-section-heading"><div><h2>Connections you can verify</h2><p>Configured is not the same as delivered. Each execution returns its own receipt.</p></div></div><div className="wb-catalog">{platform.connectors.map((connector) => <article className="wb-card wb-capability" key={connector.id}><span className={`wb-status ${connector.configured ? "wb-status-approved" : "wb-status-unavailable"}`}>{!connector.configured ? "Unavailable" : connector.sandbox ? "Sandbox only" : "Configured"}</span><h3>{connector.name}</h3><p>{connector.description}</p><dl className="wb-mini-facts"><div><dt>Operations</dt><dd>{connector.operations.join(", ") || "None enabled"}</dd></div><div><dt>Permissions</dt><dd>{connector.permissions.join(", ") || "None"}</dd></div><div><dt>Data categories</dt><dd>{connector.data_categories.join(", ") || "None"}</dd></div></dl></article>)}</div></section>}
        {tab === "requests" && <section id="wb-view-requests" role="tabpanel" aria-labelledby="wb-tab-requests">
          <div className="wb-overview"><div><strong>{tasks.length}</strong><span>Requests in this view</span></div><div><strong>{waiting}</strong><span>Awaiting review</span></div><div className={attention ? "wb-stat-attention" : ""}><strong>{attention}</strong><span>Need attention</span></div><div className="wb-overview-action">{writable && <button className="wb-button wb-button-primary" type="button" disabled={busy} onClick={() => { setCreating((value) => !value); setError(null); }}><Icon name="plus" />{creating ? "Close request form" : "New request"}</button>}</div></div>
          {creating && writable && <section className="wb-card wb-create" aria-labelledby="wb-create-heading"><div className="wb-section-heading"><div><p className="wb-eyebrow">Capture a request</p><h2 id="wb-create-heading">Start with the facts</h2><p>{brand.clinical ? "Record patient-reported information separately from clinical interpretation." : "Record only the contact’s own administrative request; protected records require a separate authorized process."}</p></div><button className="wb-button wb-button-quiet" onClick={() => setCreating(false)} disabled={busy}>Close</button></div><form onSubmit={(event) => void create(event)}><div className="wb-fields"><label className="wb-field" htmlFor="wb-create-kind"><span>Request type</span><select id="wb-create-kind" value={createKind} disabled={busy} onChange={(event) => { const next = requestKinds.find((item) => item === event.target.value); if (next) setCreateKind(next); }}>{requestKinds.map((value) => <option key={value} value={value} disabled={value === "documentation" && !canAuthorClinical(platform.actor.role)}>{KIND_LABEL[value]}{value === "documentation" && !canAuthorClinical(platform.actor.role) ? " — clinical author required" : ""}</option>)}</select></label><label className="wb-field" htmlFor="wb-create-patient"><span>{brand.contactLabel} reference</span><input id="wb-create-patient" name="patient_id" maxLength={200} readOnly={busy} placeholder={brand.clinical ? "EHR patient ID, if known" : "Booking contact ID, if known"} /></label><label className="wb-field wb-field-wide" htmlFor="wb-create-title"><span>Short title <small>optional</small></span><input id="wb-create-title" name="title" maxLength={200} readOnly={busy} /></label></div><PayloadFields key={createKind} kind={createKind} role={platform.actor.role} connectors={platform.connectors} prefix="wb-create" disabled={busy} /><div className="wb-form-footer"><p>{isClinical(createKind) ? "This records a request for review, not a clinical order or a prescription." : "Recording a request does not send a message or perform an external action."}</p><button className="wb-button wb-button-primary" disabled={busy}>{busy ? "Recording…" : "Record request"}</button></div></form></section>}
          <div className="wb-search-row"><label htmlFor="wb-search">Search loaded requests</label><div className="wb-search-field"><Icon name="search" /><input id="wb-search" type="search" autoComplete="off" spellCheck={false} value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Title, request ID or contact reference" aria-controls="wb-request-list" /></div><span role="status">{visibleTasks.length} of {tasks.length} loaded requests</span></div>
          <div className="wb-toolbar"><div className="wb-filters"><label htmlFor="wb-status">Status<select id="wb-status" value={status} disabled={busy} onChange={(event) => { setStatus(TASK_STATUSES.find((item) => item === event.target.value) ?? "all"); chooseTask(null); }}><option value="all">All statuses</option>{TASK_STATUSES.map((value) => <option key={value} value={value}>{STATUS_LABEL[value]}</option>)}</select></label><label htmlFor="wb-kind">Type<select id="wb-kind" value={kind} disabled={busy} onChange={(event) => { setKind(requestKinds.find((item) => item === event.target.value) ?? "all"); chooseTask(null); }}><option value="all">All types</option>{requestKinds.map((value) => <option key={value} value={value}>{KIND_LABEL[value]}</option>)}</select></label></div><div className="wb-refresh"><span>{loading ? "Refreshing…" : refreshed ? `Updated ${refreshed.toLocaleTimeString([], { timeStyle: "short" })}` : "Loading requests…"}</span><button className="wb-button wb-button-quiet" type="button" disabled={busy || loading} onClick={() => { setReload((n) => n + 1); if (selected && token) void refreshDetail(selected, epoch.current).catch(fail); }}><Icon name="refresh" />Refresh</button></div></div>
          <div className="wb-workspace"><section id="wb-request-list" className="wb-request-list" aria-label="Workflow requests" aria-busy={loading}>{visibleTasks.length === 0 ? <div className="wb-empty"><Icon name="check" /><h2>{loading ? "Loading requests" : query.trim() ? "No matching requests" : "No requests in this view"}</h2><p>{loading ? "Checking the latest workflow state." : query.trim() ? "Try another title or reference. Search covers only the requests loaded in this view." : `Change the filters or record a new request. ${brand.contactLabel} requests appear here when submitted.`}</p></div> : <ul>{visibleTasks.map((task) => <li key={task.id}><button className={`wb-request-row ${selected === task.id ? "is-selected" : ""}`} disabled={busy} aria-pressed={selected === task.id} onClick={() => chooseTask(task.id)}><span className="wb-request-top"><span className={`wb-status wb-status-${task.status}`}>{STATUS_LABEL[task.status]}</span><span className="wb-revision">r{task.revision}</span></span><strong>{task.title}</strong><span className="wb-request-kind">{KIND_LABEL[task.kind]}</span><span className="wb-request-reference">{task.id}{task.patient_id && ` · ${brand.contactLabel}: ${task.patient_id}`}</span><span className="wb-request-bottom"><span>{task.assigned_to ? `Assigned to ${task.assigned_to}` : "Unassigned"}</span><time dateTime={task.updated_at}>{when(task.updated_at)}</time></span></button></li>)}</ul>}</section>
            <section className="wb-detail-column" aria-label="Request review" aria-busy={detailLoading}>
              {detail && query.trim() && !visibleTasks.some((task) => task.id === detail.id) && <div className="wb-alert" role="status"><strong>Still reviewing {detail.id}</strong><p>This request is outside the current search results. Its details remain open so your work is not discarded.</p><button type="button" className="wb-button wb-button-quiet" disabled={busy} onClick={() => setQuery("")}>Clear search</button></div>}
              {!detail ? <div className="wb-card wb-empty wb-detail-empty"><Icon name={detailLoading ? "clock" : "shield"} /><h2>{detailLoading ? "Loading the request" : "Choose a request to review"}</h2><p>{detailLoading ? "Retrieving the current revision and audit history." : "The payload, approvals, execution outcome, and audit trail stay together here."}</p></div> : <>
                <TaskSummary task={detail} />
                {detail.status === "uncertain" && <div className="wb-alert wb-alert-warning"><strong>Check the external system before further changes.</strong><p>The action may have gone through. This request is locked against blind retries and needs reconciliation by authorized staff.</p></div>}
                {detail.status === "running" && <div className="wb-alert"><strong>An execution is in progress.</strong><p>Refresh to retrieve its receipt. Do not create a replacement request to retry the action.</p></div>}
                <section className="wb-card wb-detail-section"><div className="wb-section-heading"><div><p className="wb-eyebrow">Exact revision {detail.revision}</p><h2>Request content</h2></div>{canReviseTask(detail, platform.actor.role) && <button className="wb-button wb-button-secondary" disabled={busy} onClick={() => setEditing(detail)}>Edit revision</button>}</div><PayloadView payload={detail.payload} /></section>
                {editing?.id === detail.id && <section className="wb-card wb-detail-section"><div className="wb-section-heading"><div><h2>Edit revision {editing.revision}</h2><p>Saving creates a new revision and clears any previous approval.</p></div><button className="wb-button wb-button-quiet" disabled={busy} onClick={() => setEditing(null)}>Discard editor</button></div>{editing.revision !== detail.revision && <div className="wb-alert wb-alert-warning">A newer revision is loaded. Your editor is preserved below, but cannot be submitted. Review the latest content and reopen the editor.</div>}<RevisionEditor key={`${editing.id}:${editing.revision}`} task={editing} role={platform.actor.role} connectors={platform.connectors} disabled={busy || editing.revision !== detail.revision} onSave={async (payload, note) => { if (await act({ action: "revise", revision: editing.revision, payload, note })) setEditing(null); }} /></section>}
                {detail.kind === "medication_review" && detail.patient_id && detail.payload.reconciliation && canAuthorClinical(platform.actor.role) && <SavedMedicationReview key={`${detail.id}:${detail.revision}`} token={token} taskId={detail.id} patientId={detail.patient_id} revision={detail.revision} onReady={setVisibleMedicationEvidence} onFailure={fail} />}
                {detail.kind === "medication_review" && canAuthorClinical(platform.actor.role) && <section className="wb-card wb-detail-section" aria-labelledby="wb-medication-heading">
                  <div className="wb-section-heading"><div><p className="wb-eyebrow">Source-linked review</p><h2 id="wb-medication-heading">Reconcile medications</h2><p>Compare medication and allergy sources with the patient’s account. Sources are checked again before approval and completion.</p></div></div>
                  {!platform.features.medication_workbench ? <p className="wb-small">Medication reconciliation is not enabled for this clinic.</p> : !detail.patient_id ? <p className="wb-small">This request needs a patient record before sources can be captured.</p> : canReviseTask(detail, platform.actor.role) ? <>
                    <button className="wb-button wb-button-secondary" disabled={busy} onClick={() => void loadMedications()}>{medicationSnapshot ? "Discard unsaved review and reload sources" : "Capture medication and allergy sources"}</button>
                    {medicationSnapshot && <>
                      {medicationSnapshot.revision !== detail.revision && <div className="wb-alert wb-alert-warning">The request changed while this review was open. Reload sources and review the latest revision before saving.</div>}
                      <MedicationReconciliation key={medicationSnapshot.data.id} snapshot={medicationSnapshot.data} disabled={busy || medicationSnapshot.revision !== detail.revision} onSave={async (reconciliation) => { await act({ action: "revise", revision: medicationSnapshot.revision, payload: { ...detail.payload, reconciliation }, note: "Medication sources reconciled with patient reports." }); }} />
                    </>}
                  </> : <p className="wb-small">This review is closed. Its saved reconciliation and audit trail remain available above.</p>}
                </section>}
                <TaskActions key={`${detail.id}:${detail.revision}`} task={detail} role={platform.actor.role} actorId={platform.actor.id} connectors={platform.connectors} busy={busy} onAction={act} evidenceReady={!detail.payload.reconciliation || (visibleMedicationEvidence?.taskId === detail.id && visibleMedicationEvidence.revision === detail.revision)} />
                <section className="wb-card wb-detail-section"><div className="wb-section-heading"><div><h2>Review support</h2><p>Source records and agent output support review; they never create an approval.</p></div></div><div className="wb-inline-actions">{detail.patient_id && canReadChart(platform.actor.role) && <button className="wb-button wb-button-secondary" disabled={busy} onClick={() => void loadChart()}><Icon name="shield" />Load authorized chart</button>}{(!isClinical(detail.kind) || canReadChart(platform.actor.role)) && <button className="wb-button wb-button-secondary" disabled={busy} onClick={() => void preparePacket()}>Prepare review packet</button>}</div>{!canReadChart(platform.actor.role) && isClinical(detail.kind) && <p className="wb-small">Expanded chart data and clinical review packets require an authorized clinical or administrative role.</p>}{packet && <PacketView packet={packet} />}{chart && <ChartView chart={chart} />}</section>
                {detail.kind === 'communication' && ['operator', 'nurse', 'clinician', 'admin'].includes(platform.actor.role) && ['twilio.sms', 'smtp.email', 'sandbox.message'].includes(typeof detail.payload.connector_id === 'string' ? detail.payload.connector_id : '') && <CommunicationDelivery key={`${detail.id}:${detail.revision}`} token={token} task={detail} enabled={platform.features.automation} onFailure={fail} />}
                <AuditView task={detail} />
              </>}
            </section>
          </div>
        </section>}
      </>}
    </main><footer className="wb-footer">{brand.businessName} · Staff workflow workspace<span>Review authority is enforced by the server on every action.</span></footer>
  </WorkspaceShell></div>;
}

function TaskSummary({ task }: { task: WorkflowDetail }) {
  return <section className="wb-card wb-task-summary"><div className="wb-request-top"><span className={`wb-status wb-status-${task.status}`}>{STATUS_LABEL[task.status]}</span><span className="wb-tag">{KIND_LABEL[task.kind]}</span></div><h2>{task.title}</h2><dl className="wb-task-facts"><div><dt>{brand.contactLabel} reference</dt><dd>{task.patient_id ?? "Not linked"}</dd></div><div><dt>Assigned to</dt><dd>{task.assigned_to ?? "Unassigned"}</dd></div><div><dt>Revision</dt><dd>{task.revision}</dd></div><div><dt>Created by</dt><dd>{task.created_by}</dd></div><div className="wb-fact-wide"><dt>Request ID</dt><dd className="wb-code">{task.id}</dd></div></dl>{task.approval && <div className="wb-approval"><Icon name="shield" /><span>{task.status !== "approved" ? `Reviewed revision ${task.approval.revision} was approved by ${task.approval.actor_id}` : task.approval.revision === task.revision && task.approval.content_hash === task.content_hash ? `Revision ${task.approval.revision} approved by ${task.approval.actor_id}` : "Approval does not match the current revision; execution is unavailable."}<small>{when(task.approval.decided_at)} · {pretty(task.approval.role)}</small></span></div>}{task.receipt && <div className="wb-receipt"><p className="wb-eyebrow">Execution receipt</p><strong>{pretty(receiptText(task.receipt, "status") ?? "Recorded outcome")}</strong><p>{receiptText(task.receipt, "summary") ?? "Review the recorded receipt fields."}</p>{receiptText(task.receipt, "external_id") && <small className="wb-code">Reference: {receiptText(task.receipt, "external_id")}</small>}{(receiptText(task.receipt, "status") === "accepted" || receiptText(task.receipt, "status") === "sandboxed") && <p className="wb-small">{receiptText(task.receipt, "status") === "sandboxed" ? "Sandbox outcome only. No real delivery is claimed." : "Accepted by the provider. This is not a delivery acknowledgement."}</p>}<details><summary>Receipt details</summary><pre className="wb-source">{JSON.stringify(task.receipt, null, 2)}</pre></details></div>}</section>;
}
function PayloadView({ payload }: { payload: JsonObject }) {
  return <dl className="wb-payload">{Object.entries(payload).map(([key, value]) => <div key={key}><dt>{pretty(key)}</dt><dd>{displayValue(value)}</dd></div>)}</dl>;
}
function displayValue(value: JsonValue): React.ReactNode {
  if (value === null) return <span className="wb-muted">Not supplied</span>;
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if (typeof value !== "object") return String(value);
  if (Array.isArray(value)) return value.length ? <ul>{value.map((item, index) => <li key={index}>{displayValue(item)}</li>)}</ul> : <span className="wb-muted">None supplied</span>;
  return Object.keys(value).length ? <dl>{Object.entries(value).map(([key, item]) => <div key={key}><dt>{key}</dt><dd>{displayValue(item)}</dd></div>)}</dl> : <span className="wb-muted">None supplied</span>;
}
function RevisionEditor({ task, role, connectors, disabled, onSave }: { task: WorkflowTask; role: StaffRole; connectors: ConnectorCapability[]; disabled: boolean; onSave: (payload: JsonObject, note: string) => Promise<void> }) {
  const [error, setError] = useState<string | null>(null);
  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    try {
      const payload = { ...task.payload, ...payloadFromForm(data, fieldsFor(task.kind, role)) };
      const note = data.get("note");
      setError(null); await onSave(payload, typeof note === "string" ? note.trim() : "");
    } catch (problem) { setError(problem instanceof Error ? problem.message : "Check the form fields."); }
  }
  return <form onSubmit={(event) => void save(event)}><PayloadFields kind={task.kind} role={role} initial={task.payload} connectors={connectors} prefix={`wb-edit-${task.id}`} disabled={disabled} /><label className="wb-field" htmlFor="wb-edit-note"><span>Change note</span><textarea id="wb-edit-note" name="note" rows={2} maxLength={2000} readOnly={disabled} /></label>{error && <div role="alert" className="wb-alert wb-alert-error">{error}</div>}<div className="wb-form-footer"><p>The previous approval cannot authorize this edited content.{task.kind === "communication" && " Changing the channel, recipient or text clears consent: save it, then record consent in its own revision."}</p><button className="wb-button wb-button-primary" disabled={disabled}>Save new revision</button></div></form>;
}
function TaskActions({ task, role, actorId, connectors, busy, onAction, evidenceReady }: { task: WorkflowTask; role: StaffRole; actorId: string; connectors: ConnectorCapability[]; busy: boolean; onAction: (command: WorkflowCommand) => Promise<boolean>; evidenceReady: boolean }) {
  const [note, setNote] = useState("");
  const [assignee, setAssignee] = useState(task.assigned_to ?? "");
  const [reviewed, setReviewed] = useState(false);
  const [confirmExecution, setConfirmExecution] = useState(false);
  const [confirmCancellation, setConfirmCancellation] = useState(false);
  const [externalReference, setExternalReference] = useState("");
  const [reconciledOutcome, setReconciledOutcome] = useState<"completed" | "failed">("completed");
  const [externallyChecked, setExternallyChecked] = useState(false);
  const mutable = canMutateTask(task, role);
  const decision = canDecideTask(task, role);
  const connectorId = typeof task.payload.connector_id === "string" ? task.payload.connector_id : null;
  const connector = connectors.find((item) => item.id === connectorId);
  const executable = evidenceReady && canExecuteTask(task, role) && (task.kind !== "communication" || connector?.configured === true);
  if (canReconcileTask(task, role)) return <section className="wb-card wb-detail-section"><div className="wb-section-heading"><div><h2>Record manual reconciliation</h2><p>Check the external system before recording an outcome. This action does not resend anything or establish automatic provider delivery.</p></div></div><form onSubmit={(event) => { event.preventDefault(); if (externalReference.trim() && note.trim() && externallyChecked) void onAction({ action: "reconcile", revision: task.revision, outcome: reconciledOutcome, external_reference: externalReference.trim(), note: note.trim() }); }}><div className="wb-fields"><label className="wb-field" htmlFor="wb-reconcile-outcome"><span>Verified outcome</span><select id="wb-reconcile-outcome" value={reconciledOutcome} disabled={busy} onChange={(event) => setReconciledOutcome(event.target.value === "failed" ? "failed" : "completed")}><option value="completed">Action completed</option><option value="failed">Action failed</option></select></label><label className="wb-field" htmlFor="wb-reconcile-reference"><span>External evidence reference</span><input id="wb-reconcile-reference" value={externalReference} onChange={(event) => setExternalReference(event.target.value)} maxLength={500} readOnly={busy} required /></label><label className="wb-field wb-field-wide" htmlFor="wb-reconcile-note"><span>What did you verify?</span><textarea id="wb-reconcile-note" value={note} onChange={(event) => setNote(event.target.value)} maxLength={4000} rows={3} readOnly={busy} required /></label></div><label className="wb-checkbox" htmlFor="wb-reconcile-ack"><input id="wb-reconcile-ack" type="checkbox" checked={externallyChecked} disabled={busy} onChange={(event) => setExternallyChecked(event.target.checked)} required /><span>I checked the external record and am recording my own attestation for revision {task.revision}.{isClinical(task.kind) && " This is not a prescription signature or a claim of prescription transmission."}</span></label><button className="wb-button wb-button-primary" disabled={busy || !externalReference.trim() || !note.trim() || !externallyChecked}>Record checked outcome</button></form></section>;
  if (!mutable) return <section className="wb-card wb-detail-section"><h2>Review actions</h2><p className="wb-small">{role === "auditor" ? "Your role has read-only access." : task.status === "uncertain" ? "Further actions are locked while the external result is uncertain." : task.status === "running" ? "Actions are locked while execution is in progress." : "This request is closed. Its history remains available for review."}</p></section>;
  return <section className="wb-card wb-detail-section"><div className="wb-section-heading"><div><h2>Review actions</h2><p>All actions apply to revision {task.revision}. Assignment changes also clear approval.</p></div></div><div className="wb-assignment"><label className="wb-field" htmlFor="wb-assignee"><span>Staff ID</span><input id="wb-assignee" value={assignee} maxLength={200} onChange={(event) => setAssignee(event.target.value)} readOnly={busy} /></label><button className="wb-button wb-button-secondary" disabled={busy || !assignee.trim()} onClick={() => void onAction({ action: "assign", revision: task.revision, assignee: assignee.trim() })}>Assign</button><button className="wb-button wb-button-quiet" disabled={busy} onClick={() => void onAction({ action: "assign", revision: task.revision, assignee: actorId })}>Assign to me</button></div><label className="wb-field" htmlFor="wb-review-note"><span>Review note</span><textarea id="wb-review-note" value={note} onChange={(event) => setNote(event.target.value)} rows={3} maxLength={2000} readOnly={busy} placeholder="Record your review, reason for rejection, or cancellation context." /></label>{decision ? <><label className="wb-checkbox" htmlFor="wb-review-ack"><input id="wb-review-ack" type="checkbox" checked={reviewed} disabled={busy} onChange={(event) => setReviewed(event.target.checked)} /><span>I reviewed the exact content of revision {task.revision}.</span></label><div className="wb-inline-actions"><button className="wb-button wb-button-primary" disabled={busy || !evidenceReady || !reviewed || task.status === "approved"} onClick={() => void onAction({ action: "decision", revision: task.revision, decision: "approve", note })}>{isClinical(task.kind) ? "Approve review" : "Approve revision"}</button><button className="wb-button wb-button-danger" disabled={busy || !note.trim()} onClick={() => void onAction({ action: "decision", revision: task.revision, decision: "reject", note })}>Reject with note</button></div></> : <div className="wb-alert"><strong>A clinician must decide this clinical review.</strong><p>Your role can capture and route the request, but cannot approve it.</p></div>}
    {task.status === "approved" && <div className="wb-execution"><h3>{isClinical(task.kind) ? "Complete the approved review" : "Execute the approved revision"}</h3><p>{isClinical(task.kind) ? "This records review completion only. It does not sign an order or transmit a prescription." : task.kind === "communication" ? connector?.sandbox ? "The selected connector records a sandbox outcome. No real message will be sent." : connector?.configured ? "This can send the exact approved message or calendar entry through the selected connector." : "The selected connector is unavailable. Configure it before attempting execution." : "This records the outcome of the approved request."}</p>{!confirmExecution ? <button className="wb-button wb-button-primary" disabled={busy || !executable} onClick={() => setConfirmExecution(true)}>{isClinical(task.kind) ? "Review completion details" : "Review execution details"}</button> : <div className="wb-confirm"><strong>Confirm revision {task.revision}</strong><p>{task.title}{task.kind === "communication" && <> · {connector?.name ?? connectorId} · {typeof task.payload.recipient === "string" ? task.payload.recipient : "Recipient not supplied"}</>}</p><div className="wb-inline-actions"><button className="wb-button wb-button-primary" disabled={busy || !executable} onClick={() => void onAction({ action: "execute", revision: task.revision })}>{busy ? "Checking outcome…" : isClinical(task.kind) ? "Complete review only" : connector?.sandbox ? "Run approved sandbox action" : "Execute this approved revision"}</button><button className="wb-button wb-button-quiet" disabled={busy} onClick={() => setConfirmExecution(false)}>Go back</button></div></div>}</div>}
    <div className="wb-cancel-area">{!confirmCancellation ? <button className="wb-button wb-button-quiet" disabled={busy} onClick={() => setConfirmCancellation(true)}>Cancel this request</button> : <div className="wb-confirm"><strong>Cancel this workflow request?</strong><p>{brand.clinical ? "This does not cancel an EHR appointment or reverse a previously completed external action." : "This does not cancel a booking or reverse a completed external action."}</p><div className="wb-inline-actions"><button className="wb-button wb-button-danger" disabled={busy} onClick={() => void onAction({ action: "cancel", revision: task.revision, note })}>Confirm cancellation</button><button className="wb-button wb-button-quiet" disabled={busy} onClick={() => setConfirmCancellation(false)}>Keep request</button></div></div>}</div>
  </section>;
}
function PacketView({ packet }: { packet: ReviewPacket }) {
  return <div className="wb-packet"><div className="wb-request-top"><span className="wb-tag">Unsaved agent output</span><span className="wb-small">{packet.agent_id}</span></div><h3>Review packet</h3><p>This output is not saved, signed, or approved. Verify it against the source records before using it.</p><label className="wb-field" htmlFor="wb-review-packet"><span>Summary for review or copy</span><textarea id="wb-review-packet" readOnly rows={6} value={packet.summary} onFocus={(event) => event.currentTarget.select()} /></label>{packet.source_references.length > 0 && <div><strong className="wb-small-heading">Source references</strong><ul>{packet.source_references.map((source, index) => <li className="wb-code" key={index}>{source}</li>)}</ul></div>}{packet.missing_information.length > 0 && <div className="wb-alert wb-alert-warning"><strong>Information still needed</strong><ul>{packet.missing_information.map((item, index) => <li key={index}>{item}</li>)}</ul></div>}<p><strong>Suggested next step:</strong> {packet.suggested_next_step}</p></div>;
}
function ChartView({ chart }: { chart: ClinicalChart }) {
  return <div className="wb-chart"><div className="wb-section-heading"><div><h3>Authorized chart snapshot</h3><p>{chart.source} · fetched {when(chart.fetched_at)}</p></div></div>{chart.unavailable.length > 0 && <div className="wb-alert wb-alert-warning"><strong>Some data is unavailable.</strong><p>{chart.unavailable.join(", ")}. Unavailable does not mean none exists.</p></div>}{chart.resources.length === 0 ? <p className="wb-small">No source records were returned in this snapshot. Check availability and scope before drawing conclusions.</p> : <><nav className="wb-source-links" aria-label="Source records">{chart.resources.map((record, index) => <a key={index} href={`#wb-source-${index}`}>{record.type}/{record.id}</a>)}</nav>{chart.resources.map((record, index) => <details className="wb-source-record" id={`wb-source-${index}`} key={index}><summary><span>{record.type} / {record.id}</span><small>Version {record.version ?? "not supplied"}{record.recorded_at ? ` · ${when(record.recorded_at)}` : ""}</small></summary><pre className="wb-source">{JSON.stringify(record.data, null, 2)}</pre></details>)}</>}</div>;
}
function AuditView({ task }: { task: WorkflowDetail }) {
  return <section className="wb-card wb-detail-section"><div className="wb-section-heading"><div><h2>Audit trail</h2><p>Recorded actions, actors, and revisions for this request.</p></div></div>{task.events.length === 0 ? <p className="wb-small">No audit events were returned.</p> : <ol className="wb-audit">{task.events.map((event) => <li key={event.id}><div className="wb-audit-mark" aria-hidden="true" /><div><strong>{pretty(event.action)}</strong><span>{event.actor_id} · revision {event.revision}</span>{event.note && <p>{event.note}</p>}<time dateTime={event.created_at}>{when(event.created_at)}</time></div></li>)}</ol>}</section>;
}
