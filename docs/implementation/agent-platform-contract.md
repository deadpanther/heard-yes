# Agent platform implementation contract

This change extends the existing clinic runtime, not a new application. Scope: independently usable agent roles for intake, communications, refill requests, records requests, referrals/care coordination, billing support, documentation drafts, medication review, results requests, monitoring reports, approved knowledge, and operations review. Existing scheduling remains authoritative for appointments. Clinical drafts/reviews never imply a signed or transmitted prescription.

## Ownership and shared-work rules

Contributors are working in the same checkout. Preserve existing edits and do not revert other contributors. Own only your assigned files. Do not edit config, main.py, the existing database module, runtime, state, or existing frontend files unless specifically assigned; the parent integrates these seams. Read this contract before coding; report required deviations.

## Shared model contract

`app.workflows.models` is parent-owned. All models are strict Pydantic inputs with extra fields forbidden. IDs are opaque and case-sensitive. Server constructors bind clinic/session/patient/actor; callers cannot supply an actor or approve through an LLM tool.

Task kinds: intake, communication, refill, records, referral, billing, documentation, medication_review, results, monitoring, knowledge, quality.
Task states: submitted, in_review, approved, rejected, running, completed, failed, uncertain, cancelled.
Task object: id, clinic_id, session_id (internal only; API excludes), patient_id nullable, kind, title, payload object, status, revision integer, content_hash, assigned_to nullable, created_by, created_at, updated_at, approval nullable, receipt nullable. Detail includes events. Timestamps UTC offset ISO strings. No raw bearer credentials in task/audit/logs.

Actor: id, clinic_id, role (caller/operator/nurse/clinician/admin/auditor), session_id nullable, patient_id nullable. Caller can create and list their own session's requests only; no chart reads, approvals, dispatch, staff-only fields or cross-session access. Staff roles use capabilities. Legacy STAFF_API_TOKEN authenticates operator only; cannot approve clinical tasks or read expanded clinical charts. Per-user staff tokens are stored as SHA-256 hashes and provisioned through a local CLI. Revocation is enforced at each request. Optional JWT auth validates configured HTTPS issuer, audience, JWKS, algorithm, expiry and enrolled subject membership; no role is taken from untrusted request data.

Service constructor: `WorkflowService(db_path=None, clinic_id='default', hub=None, clock=None)`.
- `submit(actor, kind, payload, *, title=None, session_id=None, patient_id=None, idempotency_key=None) -> Task`
- `list(actor, status=None, kind=None) -> list[Task]`
- `get(actor, task_id) -> TaskDetail`
- `revise(actor, task_id, revision, payload, note='') -> Task` (clears approval, increments revision)
- `assign(actor, task_id, revision, assignee) -> Task`
- `decide(actor, task_id, revision, decision='approve'|'reject', note='') -> Task`
- `execute(actor, task_id, revision) -> Task` administrative connector dispatch only; clinical review tasks can be completed as a review with an explicit no-prescription-transmitted receipt, not a real eRx.
- `cancel(actor, task_id, revision, note='') -> Task`
- `audit(actor, task_id)` included on TaskDetail
Concurrency: conditional revision/state updates inside BEGIN IMMEDIATE. Persist running before external I/O, commit before network. No retry of uncertain writes; stale running is reconciled as uncertain. Provider result/receipt and audit persist atomically. No local lock held across network. Revisions invalidate approvals. Payload must be validated by kind before persistence. Idempotency keys are scoped clinic+actor/session, reused with different content rejected.

## Connector seam (integration worker owns implementation)

`app.integrations.hub.IntegrationHub(config=settings, http=None)`:
- `catalog() -> list[dict]` with id/name/description/operations/configured/sandbox/permissions/data_categories
- `dispatch(connector_id: str, payload: dict, idempotency_key: str) -> dict` returns provider, external_id, status (sandboxed/accepted/delivered/reviewed), summary; never claim delivered for accepted/sandboxed.
`ConnectorError(message, *, uncertain=False)` safe text.
Communication payload connector_id selects `sandbox.message`, `smtp.email`, `twilio.sms`, `google.calendar`, `microsoft.calendar`. Unknown/unconfigured connectors fail closed. Real messages require task payload consent=true AND an approved exact revision at the service boundary. Agents cannot dispatch. No live sends in tests. Clinical/eRx and arbitrary MCP execution are explicitly unavailable absent reviewed adapter/enrollment; report capability status rather than fake success.
Connector settings parent provides: smtp_host, smtp_port(587), smtp_username, smtp_password(SecretStr), smtp_from, smtp_starttls(true); twilio_account_sid, twilio_auth_token(SecretStr), twilio_from; google_calendar_id, google_calendar_access_token(SecretStr); microsoft_calendar_access_token(SecretStr); integration_timeout_seconds(10). Credentials never enter catalogs/models/logs. Restrict provider endpoints, disable redirects, bound timeouts, use idempotency/reconciliation, safe errors. Optional integrations stay off by default.

## Clinical seam (integration worker owns implementation)

`app.clinical.chart.reader_from_ehr(ehr)` returns reader with `.read(patient_id) -> dict`: patient_id, source, fetched_at, resources (list of type/id/version/recorded_at/data), unavailable (list of resource types). Uses current EHR instance. FHIR resources include MedicationRequest/MedicationStatement/AllergyIntolerance/Condition/Observation/DiagnosticReport/DocumentReference. Exact patient filters, no token-bearing foreign links, unavailable distinguished from empty. SQLite reports unavailable clinical data unless explicitly stored synthetic resources exist; do not invent a chart. Staff HTTP route read permission requires nurse/clinician (or explicit authenticated admin) and audit event. Caller-facing roles cannot expose new chart data under legacy name+DOB verification.

## API seam (workflow worker owns new routes)

Mounted under `/staff` with per-request actor dependency:
GET /staff/platform -> {actor:{id,role,clinic_id}, agents:[{id,name,description,capabilities,audience}], connectors:[catalog]}
GET /staff/workflows?status=&kind= -> {tasks:[Task]}
POST /staff/workflows -> {kind,payload,title?,patient_id?} -> Task
GET /staff/workflows/{id} -> TaskDetail (Task plus events)
POST /staff/workflows/{id}/revise -> {revision,payload,note?} -> Task
POST /staff/workflows/{id}/assign -> {revision,assignee} -> Task
POST /staff/workflows/{id}/decision -> {revision,decision:'approve'|'reject',note?} -> Task
POST /staff/workflows/{id}/execute -> {revision} -> Task
POST /staff/workflows/{id}/cancel -> {revision,note?} -> Task
GET /staff/clinical/{patient_id} -> clinical chart (strict staff role check)
Errors: 401 invalid identity, 403 forbidden, 404 absent/other clinic, 409 stale revision/invalid transition, 422 invalid payload/configured capability unavailable. All protected responses no-store. Never return session_id.

`platform` agent catalog imports `app.agent.registry.agent_catalog()` implemented by parent. Service and auth must be testable with temporary DB paths and injected fake connectors.

## Frontend seam (frontend worker owns NEW files only)

New `/workbench` page, `WorkflowWorkbench.tsx`, `workflowApi.ts`, tests. Reuse existing CSS classes sparingly or add scoped `workbench.css` imported by new page. Login token stays in memory. Show actor, agent catalog, connector capability status, task filters/list/detail, structured payload form, assignment, revision, audit, explicit approvals/rejections, stale-state refresh, execution receipts and uncertainty. Clinical actions labeled review/draft, never 'prescribe'. Forms must not imply external capability is available when unconfigured. Read relevant installed Next docs and TS skills. Tests meaningful boundary and permission display, lint/build.

## Proof and no-go rules

Tests exercise wrong role/clinic/session, invalid payload, stale approval and revision, duplicate keys, revoked staff token, external timeout/uncertain receipts, crash recovery, and approval immutability. Existing 739-test baseline must remain green. No paid API calls, actual notifications, vendor enrollment, deployment, publishing or credential changes. No code path may sign/transmit clinical prescriptions by a model's instruction. Report unsupported real-world activation requirements explicitly.
