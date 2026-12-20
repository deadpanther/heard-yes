# Building-block harness: what the core supports today (base `a2f520c`)

## Overview

Today the core is one business per backend runtime; multi-business deployment uses separate runtimes. The operator picks the business at startup. It is not yet a set of building blocks. A `BusinessProfile` (`profiles/__init__.py`) sets which roles callers can reach, the identity factor, wording rewrites, hidden fields and 22 required prompt sections. It reshapes contracts that are still clinic-shaped underneath. The profile does not add new kinds of work. These stay closed in code:

- the conversational roles;
- intents, task kinds and payload models;
- staff policy and clinical policy;
- scheduling, which always runs.

The only extension point outside the code tree is Connector SDK v1. It lets an operator-installed Python module register more connectors for the `communication` kind only.

The existing code does contain real safety machinery a builder could reuse:

- consent that code sets;
- approval bound to an exact revision and content hash;
- a durable claim written before any I/O;
- `uncertain` results that are never replayed;
- caller and patient scoping;
- audit records.

The main question for any harness design is where configuration ends and code has to begin.

All paths below are relative to `backend/app/` unless they start with `backend/` or `frontend/`.

## Key Concepts

There are two separate role sets. Don't merge them.

- **`AgentName` (15 conversational roles)**, `agent/registry.py:9-11`: `supervisor`, `scheduling`, `intake`, `refills`, `medication`, `results` and others. `AGENTS` is a fixed tuple. An assert at import time checks it against `AgentName` (`:52-53`). `available()` (`:62-66`) does two things. It always allows `supervisor` and `scheduling`. Any other role is allowed only if it is not staff-audience and is in `active().roles`. The profile filters this set and nothing else.
- **`Role` (6 staff/actor roles)**, `workflows/models.py:8`: `caller`, `operator`, `nurse`, `clinician`, `admin`, `auditor`. This set gates who can author, decide and execute work. Staff roles come from the `workflow_staff` table, never from OIDC claims (`workflows/auth.py:139`). Profiles do not touch this set.
- **`TaskKind` / `PAYLOAD_MODELS` / `CLINICAL_KINDS`** (`workflows/models.py:9-10, 123-130`): 13 kinds with strict Pydantic payloads. Five are clinical: refill, documentation, medication_review, results, monitoring.
- **`BusinessProfile`**: a frozen dataclass. There are two, `clinic` and `salon`, registered by hand in `profiles()` (`:74-81`). `active()` reads the global `settings.business_profile` every time it is called.
- **`IntegrationHub` + SDK v1** (`integrations/hub.py`, `backend/connector_sdk/`): 8 built-in connectors, plus reviewed modules loaded from `integration_plugin_modules`.

## How It Works

```mermaid
flowchart TD
  A["env Settings singleton"] --> B["lifespan: one ehr, hub, WorkflowService, SessionStore"]
  B --> C["ChatSession: prompts frozen at construction"]
  C --> D["triage on fresh thread via in_thread"]
  D --> E["escalate"]
  D --> F["scheduling: orchestrator to EhrPort"]
  D --> G["workflow role: prepare and confirm"]
  G --> H["WorkflowService: submit, decide, execute"]
  H --> I["hub.dispatch: communication only"]
  H --> J["staff-review receipt: all other kinds"]
  F --> K["verifier: re-read EHR, check claims"]
  G --> K
```

**Startup.** `main.lifespan` makes the process single-business:

- It refuses more than one worker (`main.py:24-28`).
- For non-clinic profiles, the booking/EHR backend must be SQLite (`core/checks.py:167-171`); application storage may still use Postgres.
- It binds `sqlite|<profile>` into a single-row `ehr_source` table and refuses a database seeded for another business (`db/database.py:243`).
- It writes the single-row `app_clinic` table (`workflows/bootstrap.py`).
- It builds one each of `ehr`, `IntegrationHub`, `WorkflowService(clinic_id=…)`, `Automation` and `SessionStore`. Some state lives in module globals: `chat._sessions` and `human_queue`.

**Session.** `ChatSession.__init__` (`agent/runtime.py:122-181`) does two relevant things:

- It sets the supervisor and scheduling `system_prompt` once, when the agents are built.
- If `workflow_enabled` is on, it then appends a fixed paragraph naming refills, medication review, results and monitoring (`:174-180`). This append happens after the profile rewording and is not reworded itself.

Some code reads `business()` on every call instead: tool definitions, `reword` and `strip_hidden` (`agent/tools/base.py:64-101`). So one session mixes text frozen at construction with live reads.

**Turn.** Triage runs through `in_thread` (`agent/agents.py:94-101`). That helper makes a new `ThreadPoolExecutor` and calls `submit`, which does not copy contextvars. `triage_prompt(active())` then runs inside that thread. A business context scoped by contextvar would therefore not reach triage. It would silently fall back to the global value.

`_apply_triage` routes the turn to one of three places: escalation, the `scheduling` agent, or a workflow role. A workflow role gets `WorkflowTools(spec.task_kinds)` plus `ConversationTools` and the shared `role_prompt`. Workflow roles share a fixed role-prompt template and fixed tool composition; this is not a configurable per-role prompt/tool contract.

**Workflow.** Steps in order:

1. `prepare_workflow_request` validates the payload against `PAYLOAD_MODELS[kind]` and strips code-set fields.
2. `confirm_workflow_request` needs a "yes" on a later turn to the exact read-back, from the same patient.
3. Code sets consent (`agent/tools/workflows.py:186-190, 254-266`).
4. `submit` hashes `sha256(kind, patient_id, payload)` (`workflows/service.py:84-85`).
5. `decide` binds `revision` and `content_hash`. Clinical kinds need a clinician.
6. `execute` checks again: hash and revision, consent, opt-out and suppression. It then writes a `running` claim with a lease before calling `hub.dispatch`.
7. An exception becomes `uncertain` by default; a definitive error explicitly marked `uncertain=False` can fail without claiming an ambiguous write. An expired lease also becomes `uncertain`. `reconcile` is manual.

Only `communication` dispatches (`:387-400`). Every other kind returns a `staff-review` receipt.

**Scheduling** always runs. It goes through `SchedulingOrchestrator`'s prepare/confirm to `EhrPort`. The healthcare meaning sits in the code, not in wording:

- the under-18 check is hardcoded as `"pediatric" in specialty` (`agent/orchestrator.py:127`);
- insurance is part of the port;
- `PatientRecord.birth_date` is required;
- identity is `dob` or `phone`, and automatic verification only fires on a date of birth.

The verifier matches provider names with `\bDoctor ([A-Z][a-z-]+)` (`agent/verifier.py:67`). It switches to directory names only when `provider_title` is empty (`agent/runtime.py:496-500`).

### Who can change what today

| Actor | Can modify | Cannot modify |
|---|---|---|
| Operator (deploy time) | env settings, profile choice, `integration_plugin_modules`, `workflow_staff` rows | task kinds, policy or roles without a code change |
| Staff (runtime) | author, decide, execute and reconcile tasks within `Role` policy | definitions, kinds, consent rules |
| Caller | nothing structural; can only fill payloads within the role `available()` exposes | consent, code-set fields, routing |

### Extension levels (kept apart, no preference implied)

1. **Config composition.** Profile data: roles picked from `AgentName`, wording, hidden fields, prompt sections, identity factor. It works today, within closed vocabularies.
2. **New code capability.** A new `AgentName`, `Intent`, `TaskKind`, payload, effect or connector type, or identity strategy. Each needs code in several places and a redeploy. Touch points include `registry.py`, `models.py`, `service.py:55-60/182-190/387-405`, `tools/workflows.py`, every profile, the supervisor paragraph and the frontend kind lists. The SDK covers only communication connectors. A plugin model can narrow the 9-field `CommunicationPayload` but not add fields, because the host validates first (`service.py:88-95`).
3. **Safety-floor changes.** `CLINICAL_KINDS`, reserved prefixes (`clinical.`, `mcp.`, `prescription.`, `medication.`), approval hash and revision binding, the consent reset on edit, claim before I/O, uncertain with no replay, caller and patient scoping, redaction. Changing any of these changes what the system guarantees, not just what it can do.

### Reusable / partial / missing

| Capability | Status | Evidence |
|---|---|---|
| Approval bound to revision + hash, consent, claim-before-I/O, uncertain/reconcile | Reusable | `workflows/service.py:331-429, 496-517` |
| Caller/patient/clinic scoping, redaction, auditor read-only | Reusable | `service.py:125-127, 167, 192-208` |
| Prepare/confirm, read-backs, ledger verifier, escalation tickets | Reusable | `orchestrator.py`, `verifier.py` |
| Constructor injection (`ehr`, `clock`, `model_factory`, `db_path`) | Reusable | `runtime.py:122` |
| Per-role model override | Reusable | `agent/llm/factory.py:35-42` |
| Business profile | Partial: one process, closed vocabularies | `profiles/__init__.py` |
| Connector plugins | Partial: communication only; manifest permissions/destinations display-only; no public definite-failure error | `hub.py:118-211, 411-432` |
| Pilot rehearsal | Partial: one scripted clinic journey; isolation pins `clinic` and no plugins | `pilot/isolation.py:9-15, 43-54` |
| Explicit per-call business context | Missing | `active()` reads globals; contextvars do not reach `in_thread` |
| Declarative kinds, roles, policy, effects, identity strategies | Missing | Literals in `models.py`, `registry.py` |
| Schema-driven UI, runtime brand | Missing | `WorkflowWorkbench.tsx:19-25`; `workflowApi.ts` drops `input_schema` (~`:105`); build-time `brand.ts`; proxy allowlist `route.ts:19-24` |
| Optional scheduling / non-healthcare EHR shape | Missing | `available()` always allows scheduling; `birth_date` required |

### Boundaries a future design must keep

- Approval stays bound to the exact content.
- Consent is never set by the model.
- No automatic replay of `uncertain` writes.
- Clinical kinds stay host-owned.
- Server-side staff identity.
- Caller/patient/clinic scoping.
- Background jobs (`Automation`, waitlist sweep) run with no request context, so any business context must reach them too.

## Where Things Live

- `profiles/`: `__init__.py`, `clinic.py`, `salon.py`
- `core/config.py`, `core/checks.py`, `main.py`: settings, startup guards, singletons
- `agent/`: `registry.py`, `runtime.py`, `agents.py`, `triage.py`, `orchestrator.py`, `identity.py`, `verifier.py`, `tools/`
- `ehr/`: `port.py`, `models.py`, `__init__.py`
- `workflows/`: `models.py`, `service.py`, `automation.py`, `auth.py`, `waitlist.py`
- `integrations/hub.py`, `backend/connector_sdk/`
- `pilot/`, `scripts/rehearse_pilot.py`
- `frontend/src/components/WorkflowWorkbench.tsx`, `frontend/src/lib/workflowApi.ts`, `frontend/src/lib/brand.ts`

## Gotchas

Nothing was executed. Everything here comes from reading source.

**Verified in source:**
- The verifier regex matches only "Doctor".
- `provider_title` is only tested for empty vs non-empty.
- The supervisor workflow paragraph is appended after rewording.
- `POST /staff/workflows` accepts any `TaskKind` with no profile check (`api/routes/workflows.py:35`). `WorkflowService` does not consult the profile.
- `content_hash` covers only kind, patient and payload.
- Plugin channels cannot record opt-out or get reminders (`automation.py:107, 131`), and their caller consent is never derived by code.
- A second, hub-less `WorkflowService` is built lazily at `runtime.py:186`.
- The public payload snapshot is written once, at submit.

**Source-level risks (not demonstrated):**
- **Salon staff and clinical kinds.** Salon staff could create clinical kinds end to end, because the staff route is not gated by the profile.
- **Custom provider titles.** A non-empty title other than Doctor (for example "Coach") would leave the Doctor-only regex in force, which would weaken provider-claim checks.
- **Clinic text in salon prompts.** Clinic-only supervisor text may reach the salon model unreworded.
- **Second `WorkflowService`.** The hub-less instance may change what callers see.
- **Plugin swap after approval.** Because no definition or manifest digest is hashed, a plugin or manifest swapped after approval may go undetected.

**Open for design:**
- Who the "user" of the builder is: operator or developer.
- Whether scheduling becomes optional.
- One process per business, or explicit context threading with a tenant-scoped database.
- Whether new effect types beyond communication are allowed.

Sources: <t3-thread://v2/915d6db7-1101-49e9-81d7-95a7cf696fd5/thread:delegated-task:command%3Amcp%3A486e9e19-4436-4e7e-b22e-8ae731a07467%3Adelegate-task%3Aharness-how-runtime-20261109> and <t3-thread://v2/915d6db7-1101-49e9-81d7-95a7cf696fd5/thread:delegated-task:command%3Amcp%3A486e9e19-4436-4e7e-b22e-8ae731a07467%3Adelegate-task%3Aharness-how-policy-20261109>. I spot-checked the `Role` and `AgentName` literals, `in_thread`, the verifier regex, `_untitled_providers`, the supervisor append and the staff route against `a2f520c`.
