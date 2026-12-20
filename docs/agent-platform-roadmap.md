# Roadmap: from scheduling assistant to clinic workflow platform

Status on November 9, 2026: R01–R12 have offline implementations with the validation limits below. A synthetic pilot rehearsal, public connector SDK v1 and operator-provisioned Google token refresh are implemented. Connected-care vendor validation, prescribing gates and the full ecosystem/scale milestone remain unfinished. Research links were checked on November 6, 2026.

## Product direction

Build an open-source clinic workflow platform with specialist agent roles, reviewed integrations, and human-controlled clinical actions. Start with a single-clinic administrative pilot. Preserve the existing rule that models propose actions while application code authorizes, executes, and verifies them.

The first useful expansion is intake, follow-up, and refill-request handling. Medication prescribing belongs in a later clinician workbench with a prescribing provider integration. A separate prompt called a "doctor agent" does not create clinical authority or a safe prescribing workflow.

Planning assumptions: two experienced engineers, part-time product/design support, and a clinic partner. Clinical features also need a licensed clinical lead and security/regulatory input. Week ranges below are planning estimates, not delivery commitments. Vendor onboarding and clinical approvals are external dependencies.

## What exists and what must change

The app has a registry of 15 restricted roles, including supervisor, scheduling and waitlist. Rule-based and model-based triage run alongside them. The verifier is deterministic code. Browser voice uses LiveKit, Deepgram, and optional Cartesia. Sessions, workflow tasks, approvals, receipts, and staff tickets use SQLite or optional Postgres application storage. Scheduling uses `EhrPort`, backed by SQLite or FHIR.

The registry generates transfer targets and maps intents to restricted tools. The staff workbench supports individual identities, clinical roles, request revisions, approvals bound to content hashes, and explicit execution receipts. Caller-facing medication roles collect requests. Clinical authority remains with staff.

Authorized clinical readers provide bounded medication, allergy, condition, observation, result, and document projections with unavailable components and source versions. The medication workbench adds reconciliation snapshots and source checks at approval and completion. Reviewed communication connectors include signed Twilio delivery callbacks. Optional generic staff alerts and personal callback acknowledgement now connect persisted escalation tickets to a reviewed staff destination. Strong patient authentication, prescribing, and pharmacy transmission remain outside the current implementation.

## Agent catalog

These are logical roles with restricted tools. They do not each need a process, model, or microservice.

| Role | Useful scope | Authority boundary | Priority |
|---|---|---|---|
| Intake | Collect reason for visit, structured questionnaires, accessibility and language needs; identify missing fields | Patient can confirm supplied facts; uncertain chart changes go to staff | First MVP |
| Communications | Appointment confirmations, preparation instructions, reminders, and status updates | Send only under recorded consent and an approved workflow; track delivery and opt-out | First MVP |
| Refill requests | Collect requested medication, remaining supply, pharmacy, and reported issues; create a review task | Never promise authorization or issue a new prescription | First MVP |
| Records and pre-visit | Retrieve authorized chart data; produce summaries with source links and dates | Read-only by default; distinguish patient reports from verified chart facts | Next |
| Care coordination | Track referrals, missing documents, callback requests, and appointment follow-through | Escalate missing acknowledgements; do not mark care completed because a message was sent | Next |
| Insurance and billing support | Explain office billing policies, collect coverage details, retrieve eligibility or claim status | No coverage or cost guarantee; billing staff approve disputes and adjustments | Next |
| Clinical documentation | Draft encounter notes, instructions, and chart updates from an authorized encounter | Clinician reviews before signing or writing clinical content | Clinician workbench |
| Medication assistance | Reconcile medication lists, explain sourced label information, prepare review packets and order drafts | Clinician makes treatment decisions and signs the exact order | Clinician workbench |
| Results communication | Route released results and clinician-authored explanations; track patient acknowledgement | No autonomous diagnosis or release of restricted/unreviewed results | Clinician workbench |
| Remote monitoring follow-up | Collect patient-reported measurements and follow clinician-authored check-in plans | Validated escalation protocols and staffed response coverage | Later, condition-specific |
| Knowledge and policy | Answer questions from approved clinic documents with versioned citations | Retrieved content is data, not authority to grant tools or change policy | Shared service |
| Quality and operations | Review de-identified failures, routing, costs, unresolved tasks, and missing approvals | Advisory review only; cannot approve a clinical action by voting with another model | Shared service |

Continue to use the existing scheduling role for appointments. Route each task to the smallest useful set of tools rather than exposing every plugin to every agent.

## Medication roadmap

### Stage 1: request intake

Accept a refill request, capture the patient's own account, and route it to the appropriate clinician or pharmacy workflow. Report "request recorded" or "sent for review", not "prescription approved". Critical medication concerns follow the clinic's escalation protocol. No medication selection, dose changes, or substitution is automated.

### Stage 2: clinician-facing assistance

Retrieve medication history, allergies, relevant observations, and provenance through authorized clinical adapters. Normalize drug identifiers and show differences between patient reports and EHR data. Present missing or stale inputs explicitly. Draft documentation or an order from the clinician's plan, with the evidence and exact fields visible for review.

Use [RxNorm](https://www.nlm.nih.gov/research/umls/rxnorm/index.html) for terminology and [DailyMed](https://www.dailymed.nlm.nih.gov/dailymed/app-support-web-services.cfm) for label retrieval. Neither replaces a validated medication safety engine. NLM states that [RxNav drug-interaction features were discontinued in January 2024](https://lhncbc.nlm.nih.gov/RxNav/information/FAQs.html); plan a separate, maintained and appropriately licensed interaction/contraindication source.

Critical missing data, unsupported populations, contradictory evidence, and out-of-scope requests must block automated progression to approval/transmission. A clinician can resolve the case in their own authorized workflow. Do not invent doses to make an incomplete order look complete.

### Stage 3: clinician-signed e-prescribing

Use one e-prescribing partner and its sandbox first. [Medplum's DoseSpot documentation](https://www.medplum.com/docs/integration/dosespot) is a practical example of user-specific prescriber enrollment and delegated assistance. Its [integration is a premium third-party feature](https://www.medplum.com/docs/integration/dosespot/getting-started), not free pharmacy connectivity bundled with open-source code.

A [FHIR R4 MedicationRequest](https://hl7.org/fhir/R4/medicationrequest.html) represents a medication request or order. Creating one is not proof that a pharmacy received a prescription. U.S. e-prescribing has separate transaction requirements, including [CMS-adopted standards](https://www.cms.gov/medicare/regulations-guidance/electronic-prescribing/adopted-standard-and-transactions). Use the partner's supported workflow instead of building a pharmacy network from scratch.

Bind approval to patient, prescriber, medication, strength, dose instructions, route, frequency, quantity, refills, pharmacy, and source data versions. Changing the order after approval invalidates that approval. Only the prescribing workflow can record a valid prescriber signature. Model tool calls cannot supply one.

Keep controlled substances out of the initial scope. [DEA's EPCS guidance](https://www.deadiversion.usdoj.gov/faq/epcs-faq.html) describes practitioner and application requirements, including audited/certified application requirements and additional controls. This is a separate readiness track, not a toggle on a generic plugin.

For U.S. clinical decision support, assess intended use against the [FDA's current CDS guidance](https://www.fda.gov/regulatory-information/search-fda-guidance-documents/clinical-decision-support-software). Human review alone does not establish a regulatory exemption. Other jurisdictions need their own analysis. This roadmap proposes a product boundary, not a legal conclusion.

## Target architecture

Retain the current runtime and EHR boundary while adding these components:

1. **Agent registry.** An `AgentSpec` declares role, allowed intents, tool capabilities, context needs, model choice, and evaluation suite. Generate allowed handoffs and route schemas from this registry. Avoid one global bag of tools.
2. **Authenticated actor context.** Carry tenant/clinic, authenticated user, role, patient scope, and delegated authority. These come from authentication and access policy, never an LLM extraction of caller claims. Add patient/caregiver relationships explicitly.
3. **Policy service.** Authorize every tool call against actor, patient, tool effect, consent, and approval. Recheck at execution. Read-only access, administrative writes, and clinical orders need different policies.
4. **Durable workflow service.** Persist tasks, immutable proposals, approvals, attempts, receipts, and uncertain outcomes. Support waits lasting hours or days. Use an outbox and provider idempotency where available; reconcile ambiguous results rather than claiming exactly-once external delivery.
5. **Plugin registry.** Register reviewed connectors behind typed ports. HTTP and MCP are transports into that boundary, not a way around authorization.
6. **Clinical interfaces.** Extend beyond scheduling with separate chart, terminology, clinical document, and prescribing interfaces. Keep vendor-specific operations in adapters and avoid granting the scheduling agent medication-write capabilities.
7. **Application storage.** Keep SQLite for the self-hosted demo. Introduce an app-storage interface and Postgres before multi-clinic or multi-worker hosting. Migrate app data independently of the chosen EHR. Shared rate limits, leases, and session coordination must exist before adding replicas.
8. **Staff workbench.** Add assigned tasks, escalation acknowledgement, source evidence, proposed changes, approval/rejection, audit history, and explicit unresolved states. A chat transcript is not a sufficient clinical approval screen.

Current core locations:

```text
backend/app/agent/registry.py
backend/app/workflows/        task state, proposals, approvals, outbox, workers
backend/app/integrations/     connector registry, typed ports, OAuth, reviewed MCP bridge
backend/app/clinical/         chart context, medication drafts, validated policy adapters
backend/app/db/               SQLite and Postgres app-storage implementations
backend/connector_sdk/        installable public connector contract and example
backend/app/pilot/            synthetic administrative rehearsal
frontend/src/app/workbench/   task review and approval interface
```

Evaluate [Temporal](https://docs.temporal.io/ai) for long-running workflows when durable timers and human waits become operational requirements. [LangGraph](https://github.com/langchain-ai/langgraph) is an option for richer agent state graphs. Do not adopt both as part of the first milestone or replace the working conversation runtime without a measured need. Neither framework supplies clinical authority or automatically safe external retries.

## Plugin plan

| Plugin family | First integration | Required control |
|---|---|---|
| Clinic records | One vendor FHIR sandbox; expand chart reads selectively | SMART scopes, patient ownership, resource versions, explicit unknown data |
| Notifications | One SMS or email provider, secure patient link, staff delivery channel | Opt-in, minimal message content, signed callbacks, delivery receipt, replay protection |
| Calendars | Google or Microsoft calendar as an optional appointment mirror | OAuth and minimal fields; EHR remains the booking source of truth |
| Staff systems | Ticket/task system with assigned owner and acknowledgement | Approved destination, bounded patient data, escalation timeout |
| Clinical documents | Authorized object storage and EHR document adapter | File validation, access checks, provenance, malware handling, retention |
| Terminology and labels | RxNorm and DailyMed | Versioned source citations, cache age, no claim of complete safety checks |
| Prescribing | One approved eRx partner | Prescriber enrollment, exact-order approval, partner acknowledgements, audit |
| Eligibility | One eligibility API or EHR workflow | Contracted access, original response provenance, no invented benefit guarantees |
| General application tools | Reviewed MCP connector or workflow adapter | Same policy checks, restricted egress, scoped credentials, read-only first |

Each plugin manifest should declare an ID/version, license, input/output schemas, allowed operations, permissions, data categories, external destinations, consent/approval policy, credential reference, timeouts, budgets, retry/idempotency behavior, webhook validation, and test fixtures. The plugin must not receive unrestricted database access or model-visible secrets.

Follow [MCP security guidance](https://modelcontextprotocol.io/docs/tutorials/security/security_best_practices). Start with an allowlist of reviewed servers. Do not allow arbitrary URLs, downloaded executables, token passthrough, or tool installation from a chat message. Treat emails, PDFs, FHIR narrative text, and tool results as untrusted input. Pin reviewed versions and isolate execution and network permissions.

For PHI-bearing integrations, evaluate each processor, deployment, and contract separately. [HHS cloud guidance](https://www.hhs.gov/hipaa/for-professionals/special-topics/health-information-technology/cloud-computing/index.html) makes safeguards and applicable business associate agreements relevant to cloud processing. A vendor's marketing claim or an open-source license is not sufficient approval to send data.

## Delivery sequence

### Phase A: platform foundation, estimated weeks 1–3

Deliver the registry, authenticated staff roles, policy-checked tool gateway, task/approval model, one sandbox connector, and an integration test environment. Preserve existing safety behavior. Use synthetic data.

Exit gate: an unapproved tool is refused in code; a wrong-patient or wrong-role request cannot read or mutate a record; a task waiting for review survives restart. No autonomous clinical writes exist.

### Phase B: administrative MVP, estimated weeks 4–7

Add intake, consented reminders, refill-request collection, and a staff task queue with delivery acknowledgement. Integrate one communication provider in sandbox mode before a controlled pilot. Keep appointment authority in the EHR.

Exit gate: a synthetic patient can complete intake, book, receive one permitted reminder, and request a refill that reaches an assigned reviewer. Webhook replay and restart tests do not duplicate actions. Uncertain sends remain visible for reconciliation.

### Phase C: connected care workflows, estimated weeks 8–12

Expand authorized chart reads, pre-visit summaries, referrals, follow-up tasks, and optional calendar mirroring. Validate one real vendor sandbox. Add a clinician-reviewed documentation pilot only after access controls are accepted.

Exit gate: source-linked summaries distinguish unknown from absent data; signed callbacks and approval invalidation tests pass; vendor-specific race and failure cases have evidence. An idempotent FHIR create alone is not proof that two different requests cannot book one slot; prove the vendor's actual conflict behavior.

### Phase D: medication workbench, exploratory months 4–6

Implemented first increment: [medication reconciliation](medication-workbench.md), enabled by `MEDICATION_WORKBENCH_ENABLED`. Nurses and clinicians capture source evidence and patient reports. Only clinicians approve. Incomplete or changed medication and allergy sources block approval and completion. Tests cover generic-route bypass attempts, wrong roles, restart, stale sources, and concurrent workflow edits. The feature records review without clinical writes or prescribing.

Build reconciliation and draft review around one limited clinical use case. Add maintained medication-safety data, a clinician review UI, prescriber identity, and one eRx sandbox integration. Conduct intended-use and regulatory assessment before live clinical use.

Exit gate: a qualified prescriber reviews and signs the exact order through the supported partner workflow; changed drafts lose approval; status reflects actual partner acknowledgement; unsupported or incomplete cases stop. The date is subordinate to these gates. Controlled substances and autonomous treatment selection remain outside this phase.

### Phase E: ecosystem and scale, after core workflows prove useful

Ship a versioned plugin SDK, example connectors, compatibility tests, migration tooling, and an integration directory. Before hosting multiple clinics, complete tenant isolation, Postgres migration, shared coordination, SSO, audit access, and backup/recovery testing. Later condition-specific agents require their own validated protocols and staffed escalation coverage.

Exit gate: a contributor can implement a sandbox plugin without changing core runtime code; tenant isolation and revoked-access tests pass; jobs recover without silent duplicate effects.

## First implementation backlog

| ID | Work item | Acceptance criterion |
|---|---|---|
| R01 | Agent registry and generated transfer targets | Register intake without editing multiple hardcoded role lists; illegal handoffs fail |
| R02 | Authenticated actor and patient scope | Staff identity differs from caller claims; unauthorized cross-patient access fails |
| R03 | Proposal and approval records | Approval stores actor and proposal hash; editing any protected field invalidates it |
| R04 | Durable task state and outbox | Pending review and uncertain sends survive restart; no blind replay |
| R05 | Plugin manifest and capability enforcement | Unknown tools and excessive scopes fail before credentials are used |
| R06 | Sandbox communication connector | Signed delivery callback and replay tests pass; patient consent enforced |
| R07 | Staff task workbench | Reviewer assignment, acknowledgement, rejection, and unresolved status are visible |
| R08 | Intake questionnaire role | Patient can correct extracted facts; structured answers retain provenance |
| R09 | Chart read adapter | Scope-checked medications, allergies, observations, and documents preserve source versions |
| R10 | HAPI/Synthea development environment | Contributors can test synthetic clinical records without a vendor account |
| R11 | Workflow evaluations and cost reporting | Per-role negative cases, failure recovery, and cost per completed workflow are reproducible |
| R12 | Refill-request vertical slice | Request reaches clinician review without a prescription being issued |

Status on November 7, 2026: R01–R12 are implemented in this repository with offline tests. R06 is checked against Twilio's own signature validator, not against live Twilio. Its consent gate was tightened after a security review on the same day: a caller's yes now counts only for the patient's phone on file, and a staff edit clears consent. R10 was checked against a local HAPI server; Synthea is not wired in. R11 adds per-role negative cases (`backend/tests/test_workflow_role_negatives.py`) and records billed tokens per model call in eval runs. The live golden eval, and with it a measured cost per completed workflow, has not been run since, because provider credits were unavailable. Phase D has source-bound reconciliation; eRx partner enrollment, prescriber identity, and medication-safety data remain. Phase E still needs Postgres, shared coordination, multi-clinic isolation, a versioned SDK, and migration tooling. Locally enrolled OIDC membership is already implemented for a single clinic.

Operational follow-up adds opt-in generic staff alerts, overdue escalation, personal callback acknowledgement and auditing, durable scheduling of approved appointment reminders, and staff-recorded channel opt-outs. See [operations](operations.md). Signed inbound STOP ingestion and staff-verified SMS resumption are implemented. Live provider acceptance, inbound callback configuration, and clinic response coverage remain deployment gates.

Update on November 9, 2026: optional Postgres application storage, durable production rate budgets,
exclusive runtime ownership, and isolated multi-business hostname routing are implemented. The
[business stack](multi-business.md) serves separate clinic and salon runtimes with their own
storage and credentials. Same-business active-active session/voice routing, automatic failover,
an existing-data migration tool and commercial booking adapters remain
future work. This is a partial implementation of Phase E; its full exit gate remains open.

This increment adds a [public SDK v1](../backend/connector_sdk/README.md), standalone plugin
build/install checks, [Google refresh credentials and diagnostics](google-calendar-onboarding.md),
and a [synthetic pilot rehearsal](pilot-rehearsal.md). The rehearsal validates the booking → approved
sandbox reminder → audited callback journey in an isolated process. Its restarts recreate service
instances over one disposable SQLite store; it does not enter the production lifespan or validate
real patient identity, a live provider, browser consent, or a calendar booking source. Public package
publication, broader connector onboarding, migration tooling and same-business failover remain open.

Start with R01–R08 and R12. Keep the medication workbench behind separate feature flags and credentials. Start eRx partner discussions early because onboarding may exceed implementation time, but do not make that dependency block the administrative MVP.

## How to measure progress

Proposed release gates, not measured results:

- Zero unauthorized reads/writes, cross-patient disclosures, and approval bypasses on the maintained critical evaluation suite. Passing it does not prove absence of all real-world failures.
- Every external effect has a task ID, actor, policy decision, attempt record, and provider receipt or explicit uncertain state.
- Crash/retry, webhook replay, stale chart data, revoked consent, wrong tenant, malicious document, unavailable vendor, and interrupted voice cases are exercised.
- A clinic partner reviews task completion, handoff quality, time to reviewer acknowledgement, and administrative completion rate against its own baseline.
- Measure staff review time, refill-request turnaround, reminder delivery, cost per completed task, and operator correction rates. Set targets after collecting the pilot baseline; do not borrow vendor ROI claims.
- Clinical acceptance criteria are defined by the clinical lead for the specific intended use and population, not a generic model benchmark score.

## Research and decisions

See [ecosystem research](ecosystem-research.md) for repositories, licenses, commercial product inspiration, and the recommended reuse strategy. The recommended first technical combination is the existing app plus a HAPI/Synthea sandbox and a small reviewed connector SDK. Study Medplum's clinical workflow patterns and LiveKit Agents' voice lifecycle before replacing working code.

The roadmap document configures no providers. Real connectors require operator credentials and approval of each exact request. The medication reconciliation feature is off by default.
