# WHY: what limits a "building blocks" harness on the core (base a2f520c)

Investigator thread: <t3-thread://v2/915d6db7-1101-49e9-81d7-95a7cf696fd5/thread:delegated-task:command%3Amcp%3A486e9e19-4436-4e7e-b22e-8ae731a07467%3Adelegate-task%3Aharness-why-constraints-20261109>. I made no file, branch or remote changes.

### The question
Why was the core given its current extension limits? Those limits are:
- profiles and the role registry
- fixed workflow kinds, roles and clinical gates
- connectors that handle communication only, through public SDK v1
- global settings, with one business per runtime
- immutable approvals and handling for sends whose result is uncertain

Which of these must a harness built on the core respect?

### Code in question
- `backend/app/profiles/__init__.py` (`BusinessProfile`, `active`, `profiles()`)
- `backend/app/agent/registry.py` (`AgentSpec`, `AGENTS`)
- `backend/app/workflows/models.py`: `TaskKind`, `PAYLOAD_MODELS`, `Role`, `CLINICAL_KINDS`
- `backend/app/workflows/service.py`: `decide`, `execute`
- `backend/app/integrations/hub.py`
- `backend/connector_sdk/`
- `backend/app/core/runtime_owner.py`
- `scripts/business_stack.py`
- `app/ehr/port.py` (`EhrPort`)

### What we found

**Profiles and safety**
- **[Direct]** The 87a20f7 commit message says one `BUSINESS_PROFILE` setting picks the business for a deployment. The profile supplies the name, prompt domain sections, vocabulary, reachable roles, identity factor, facts and mock data. It also says: "Consent, read-backs, the reply verifier, escalation and the 911/988 lines stay shared." The clinic must render byte-identically to `tests/fixtures/clinic_baseline.json`.
- **[Direct]** The log row for 2026-11-07T07:55:17 (frame) records "Implement a shared workflow and capability service before specialized roles". The reason it gives: "adding prompt-only clinical authority would bypass its guarantees." The scope row from the same time reads: "clinical approval and connector dispatch are staff-only … a model tool call cannot supply prescribing authority."
- **[Direct]** `registry.py:1-4` says: "A role is a prompt and restricted tools, not an independent authority or a service process."

**One business per runtime**
- **[Direct]** Row 2026-11-09T17:15:45 says: "one active runtime per business; sharing global settings between requests would leak identity and credentials."
- **[Direct]** Row 17:26:05 says: "One process cannot safely switch global profile and provider configuration between concurrent callers."
- **[Direct]** `runtime_owner.py:1-5` says claims "deliberately have no expiry", so a lost connection cannot start "a competing voice receiver."

**Workflow guarantees**
- **[Direct]** `docs/implementation/agent-platform-contract.md:29`: "Persist running before external I/O … No retry of uncertain writes … Revisions invalidate approvals."
- **[Direct]** The same contract, `:37`: real messages need consent=true **and** an approved exact revision, and unknown connectors fail closed.
- **[Direct]** The contract's test list (`:67`) includes approval immutability.

**Plugins and the SDK**
- **[Direct]** SDK `README.md:17-21`: a plugin is "trusted Python code". The manifest "is not an operating-system, network or filesystem sandbox". "There is no API, chat or model path that installs code … Plugins load only at startup."
- **[Direct]** SDK `README.md:158-161`: 1.x changes are additive only. Removing fields, renaming types or changing semantics requires API version 2.
- **[Direct]** Row 2026-11-09T20:12:17 gives the SDK's reason: "Plugin authors need an installable contract and offline checks without importing private application modules."
- **[Direct]** `docs/agent-platform-roadmap.md:148` sets this exit gate: "a contributor can implement a sandbox plugin without changing core runtime code." Line `:176` says that gate "remains open."

**EHR port**
- **[Direct]** `docs/ehr-integration.md:3-10,20`: `EhrPort` has two adapters, `SqliteEhr` and `FhirEhr`. `EHR_BACKEND` selects one, and both pass `tests/test_ehr_contract.py`. The doc frames it as "a clinic's record system". It also says: "Not yet run against a vendor sandbox."

**Mechanics (what the code does, not why)**
- **[Supported]** `service.py:387-405`: only `kind == 'communication'` reaches `hub.dispatch`. Every other kind gets a fixed staff-review receipt. The hub checks payloads against `CommunicationPayload` (investigator citation). Together, these mean connectors can only add *delivery channels*, not new task kinds, roles or policies.
- **[Supported]** Profile identity is listed separately in four places:
  - `profiles/__init__.py:74-76`
  - `core/checks.py:167-171`
  - `scripts/business_stack.py:44` (I checked: `{'clinic', 'salon'}`)
  - `frontend/src/lib/brand.ts`

  `docs/business-profiles.md` names only two of these when it explains how to add a profile.

### What we can reasonably infer
- **[Inferred]** The lists of roles and kinds seem closed so that safety checks stay pinned to a known set. Basis: the "no prompt-only authority" row, and the byte-identity baseline for the clinic. No author states this for the closed lists themselves.
- **[Inferred]** Staff on a salon deployment can likely submit clinical kinds such as `refill`. Basis: my grep of `api/routes/workflows.py` and `workflows/service.py` for `active()`/`profile` found nothing. Profile role checks appear only on the agent side, per the investigator. **I have not run this, no test covers it, and no incident shows it.**
- **[Inferred]** The decision log was probably written during agent-run sessions. Read it as "the log records…", not as a team vote.

### Competing hypotheses
- **The hub docstring and the SDK README disagree.** `hub.py:1` says "never arbitrary URLs or executable plugins." But `README:17` calls plugins "trusted Python code", and the loader imports modules the operator configures.
  - Reading A: the docstring means only *no user-supplied* executables.
  - Reading B: the docstring predates the SDK and is now out of date.
  - Neither is confirmed.
- **The planned `AgentSpec` differs from the real one.** Roadmap line 72 (investigator citation) plans fields for capabilities, context, model and evaluation suite. The real dataclass has only id, name, description, intents, task kinds and audience.
  - Either this is deferred work or the plan was dropped. No record says which.
- **Why roles and kinds are compile-time lists.**
  - Clinic baseline safety: **[Speculative]**.
  - Simple early scaffolding with no extensibility requirement yet: **[Speculative]**.
  - Neither is stated anywhere.

### What we don't know
- **Why kinds and roles are closed lists** rather than registries. I found nothing in commits, the log or the docs.
- **Whether anyone required runtime, no-code or tenant-defined workflows.** No source states it. `docs/business-profiles.md` lists "no tenant-enrollment API" as a known gap.
- **Whether `EhrPort` fits non-clinical businesses.** The doc frames it as clinic-only. This is unknown.
- **Why 130fa7f, 1859af8 and a2f520c were made.** Their commit messages are subject lines only.
- **PR, issue, review and hosted CI history.** The root session called GitHub `get_repo` for this repository and got HTTP 404. That remote record is inaccessible from here.
- **Author intent beyond the docs.** The code alone cannot show it, and no author was reachable.

### Sources consulted
- **Source control:** 27 local commits. The full messages for 87a20f7, 130fa7f, 1859af8, 1c9f9a2, 39af42c, da852c5 and a2f520c. Blame on the fixed lists. The docs listed above, and `decisions.tsv` rows 2, 3, 44, 46 and 62, which I re-read untruncated.
- **Tracker, long-form docs, chat, infra, errors, analytics:** no project-scoped record was supplied. I deliberately did not inspect unrelated live document sessions.

### Confidence summary
High confidence, from direct text, that these are intended invariants:
- shared safety text
- staff-only clinical and dispatch authority
- one business per process
- claims that never expire
- exact-revision approval and no replay of uncertain sends
- plugins as trusted code that loads only at startup
- SDK v1 compatibility

The reason the lists are closed is unknown. The salon staff `refill` gap is an unexecuted inference.

---

## Constraints for candidate designers

**Preserve** (direct text):
- Shared consent, read-back, verifier, escalation and 911/988 text, which no block can override (87a20f7).
- The clinic renders byte-identically to `clinic_baseline.json`.
- Host-owned workflow guarantees (contract `:29`, `:37`):
  - exact-revision approval
  - consent checked at both decide and execute
  - "running" persisted before I/O
  - no retry of uncertain sends
- Staff-only clinical approval and dispatch. Roles are prompts and tools, not authorities.
- One business per process, and runtime claims that never expire.
- Plugins load only at startup as operator-reviewed code, with no API, chat or model install path.
- SDK 1.x stays additive only.
- The `EhrPort` contract suite, the only existing port with shared adapter conformance.

**Change** (gaps found, no design implied):
- Four separate lists of profile identity that are not reconciled.
- Profiles can only filter the fixed `AGENTS` list. They cannot declare roles, intents or kinds.
- Per-kind rules are hard-coded in `decide`/`execute`, so a new kind needs core edits.
- Staff routes have no profile gating (inferred, untested).
- Out-of-date text: the `hub.py:1` docstring, and the "add a profile" steps in `business-profiles.md`.
- The roadmap's Phase E exit gate is still open (`:176`).

**Avoid** (each item cites its source):
- Prompt-only authority (row 07:55:17).
- Switching profile, provider or settings per request inside one process (rows 17:15:45, 17:26:05).
- Calling a manifest a sandbox (`README:18`).
- Hot-loading or installing code from chat or an API (`README:21`).
- Letting a block grant clinical or prescribing capability (scope row).

**Risk:**
- **Baseline churn.** One new role changed 68 values (39af42c), so generated prompts or enums will churn the baseline.
- **Wider authorization surface.** Opening the closed lists widens what `service.py` must authorize.
- **SDK lock-in.** v1 types limit changes to anything plugins see.
- **Clinic-only ports.** `EhrPort` and the clinic-flavoured tool and field names are unvalidated for other businesses.
- **Untested gaps.** Same-business active-active is still gated, and phone identity is documented as weaker.
