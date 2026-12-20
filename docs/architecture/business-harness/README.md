# Business-composition harness

**Status: architecture proposal with an initial offline compiler slice.** Application baseline:
`a2f520c`. The [offline pack guide](../../offline-business-packs.md) describes the implemented
clinic/salon export and non-executable form/tool/recipe projections. Live runtime integration,
publishing, release locks and the Studio remain unimplemented. Commands, contracts and block IDs
below describe the target architecture, not the offline compiler's accepted format.

## Recommendation

Build a **business studio and pack compiler over a stable execution kernel**. Business owners
compose reviewed blocks; developers implement new blocks; the host continues to control authority,
consent, confirmation, execution claims, evidence and reconciliation. The core becomes configurable
through explicit contracts, not through code generated or changed during a customer conversation.

The architecture has two harnesses: a **composition harness** that authors and publishes a business,
and a **verification harness** that runs its scenarios on synthetic data and fake adapters.
Passing the second is development evidence, not live-provider or real-patient acceptance.

See [current architecture](current-architecture.md), [historical constraints](preserved-constraints.md),
[design comparison](comparison.md), [proposed signatures](interfaces.py) and
[illustrative repair-shop pack](example-pack.json).

## What people can change

| Person | Extension level | Example |
|---|---|---|
| Business owner with configuration permission | Compose installed blocks and tighten allowed constraints | Add vehicle fields, choose inspection services, select a quote-review flow, change branding |
| Developer, followed by operator review/install | Add a capability, schema, adapter, identity strategy or domain state machine | Implement an inspection-booking adapter or a quote lifecycle with deterministic calculations |
| Platform maintainer / authorized host-policy administrator | Change kernel guarantees or protected authority | Introduce a clinical execution protocol or a separately reviewed jurisdiction safety policy |
| Caller/customer | Supply facts and make permitted choices within a published flow | Select a slot and confirm its read-back; cannot change definitions or authorize themselves |

A business owner may also be the operator on a self-hosted installation. Permissions remain separate
even when one person holds both. Require an explicit authenticated publication decision; require a
different human reviewer only where host/organization policy calls for dual control. An AI drafting
assistant may propose a diff, flag missing blocks and prepare tests, but cannot install or activate it.

## Building blocks

| Block | Meaning | Ownership |
|---|---|---|
| Entity/form schema | Typed fields, references, units, required values, field ownership and privacy | Registered base schema; pack may add approved fields or narrow constraints |
| Capability | One typed read, calculation or action with its required protocol | Reviewed code owns effect classification, policy floor and verification semantics |
| Recipe | Bounded ordering of collection, reads, domain actions, staff events and handoff | Pack data composes registered blocks; cannot bypass an action's internal protocol |
| Assistant | Purpose, entry recipes, channel/audience and permitted instruction slots | Pack data; conversational identity is separate from authenticated actor authority |
| Adapter binding | Connection to booking, records, messaging, CRM or another application | Operator-scoped private binding; model sees no credentials or binding internals |
| Policy restriction | Additional limits, allowed destinations and eligible actor sets | May restrict current grants; cannot grant capabilities or weaken host requirements |
| Presentation | Labels, brand assets and approved text slots | Pack data; semantics derived by the compiler, not by an authored `affects` flag |
| Scenario | Fixtures, scripted turns/events and required outcome/refusal evidence | Versioned synthetic harness, with no production credentials or network access |

Use namespaced schema/event/capability IDs, not new core literals such as `vehicle|patient|pet`.
There must be one source of truth for enabled recipes and their transitive blocks. Derive agent tools,
triage choices, staff/API availability, input validation, forms and deployment metadata from that plan.
Do not maintain separate `books`, enabled-kind and disabled-kind lists.

Owners can author collection-only forms using approved field types and validators, including custom
private fields. Those fields become validated run data and schema-driven UI, not automatic executor
parameters. Mapping them into an action must satisfy that capability's registered input contract;
this does not enlarge the SDK v1 communication envelope. Reserved identity, clinical and host-computed
fields cannot be impersonated by naming a new text field.

## Proposed usage

These examples use injected services from [the signature sketch](interfaces.py). No corresponding
package or command is implemented yet.

```python
# Owner: compile a draft, inspect preview/diff, run fake-provider scenarios, then explicitly publish.
review = studio.compile(Path("packs/garage.json"), owner)
report = studio.rehearse(review.id, owner)
release = studio.publish(review.id, report.id, owner, expected_draft_revision=review.source_revision)
deployment.activate(release, operator, expected_current=old_release_id)
```

```python
# Runtime: allow a guest, then propagate a new verified context explicitly into threads.
ctx = runtime.start(anonymous_entry, channel="chat")
ctx = runtime.identify(ctx, host_identity_proof)
reply = pool.submit(runtime.respond, ctx, caller_text).result()
# Staff opens the case separately; a background job rehydrates its pin and delegation.
staff_ctx = runtime.open_work(fresh_staff_entry, ctx.run_ref)
job_ctx = runtime.resume(job_ref)
```

```python
# Developer/operator: implement ReadBlock, ComputeBlock or ActionBlock; package and review it.
# Startup-only installation adds an attested descriptor, artifact and conformance suite to the catalog.
# The owner can then reference its ID. A pack never imports or installs the module itself.
extension = ReviewedExtension(descriptor, quote_lifecycle, contract_scenarios)
catalog = BlockCatalog.install_at_startup((extension,), operator, installation_attestation)
```

### Neutral domain model

- **Party:** customer/contact and identity references.
- **Subject:** optional thing work concerns, identified by a registered schema: a patient, vehicle,
  pet, property or order. No closed domain list. Relations such as owner/delegate need verified evidence.
- **Resource:** bookable person, room or equipment.
- **Service:** duration, resource requirement and a reviewed eligibility strategy.
- **Booking:** authoritative reservation, source version and checked result.

Keep insurance, pediatric eligibility, clinical source projections and clinical privileges inside
reviewed healthcare blocks. Keep the existing clinic API and prompt behavior during migration.
Do not require a fictional date of birth for a salon customer or vehicle owner. Unsupported rules
such as simultaneous bay-and-technician allocation need a new reviewed adapter, not a wording change.

## Architecture and ownership

```text
Owner / AI draft helper
        ↓
Studio → versioned pack → compiler + installed catalog + current host floor
                              ↓
                   review diff + synthetic scenarios
                              ↓ authenticated publish
                   immutable release + deployment handover
                              ↓
Chat / voice / phone / staff → runtime context → recipe runner
                                                  ↓
                                    existing host execution service
                              authorize → claim → act → verify → audit
                                                  ↓
                                   reviewed capabilities / adapters
                                                  ↑
                                private business-scoped binding store
```

| Module boundary proposed | Responsibility |
|---|---|
| `app/business/catalog.py` | Trusted descriptors, schemas, instruction/renderer content refs and adapter contracts |
| `app/business/packs.py` | Strict data boundary and deep `compile_pack` operation; derives every plan projection and diagnostics |
| `app/business/releases.py` | Immutable artifacts, review evidence, publication and live revocation; deployment activation is separate |
| `app/business/context.py` | Explicit immutable business/run references, guest/verified/staff entry and job delegation |
| Existing workflow/scheduling services | Gradually become the single host-owned action path; retain API compatibility and audit/history |
| `app/business/blocks/` and future capability SDK 0.x | Reviewed domain algorithms and adapters; no generic tenant code or arbitrary status setter |
| Studio UI and `/builder/*` APIs | Catalog, schema forms, draft revision checks, preview, semantic diff, scenarios and publication |

These names are proposed boundaries, not existing modules. Start within the existing application;
no new orchestration framework or microservice topology is required for v1.

### Runtime context

One business still owns one process and store claim. Process-private dependencies hold the catalog,
clients and secrets. Every operation receives an immutable **RunContext** referencing business,
release, actor, session/case, channel and evidence. Pass it explicitly through model thread pools,
voice/phone work and background jobs. ContextVars are not the mechanism for ThreadPoolExecutor work.

Allow anonymous conversation and public-information collection. Identity elevation produces a new
context with host-issued evidence; it does not mutate another actor's context. Staff opens the same
case with a separate freshly authenticated context. Business role labels never become actor grants.
Jobs persist the initiating actor and a bounded, revocable delegation for that exact approved action,
not a bearer token or a cached role. On resume, refresh required identity/evidence and current rights;
an expired interactive login does not silently become week-long background authority.

### Recipe and execution contract

V1 recipes are forward-only, at most 16 nodes, with collection retries limited inside the collection
primitive. They compose `collect`, `read`, pure `compute`, typed `await_event`, `action` and `handoff`.
There are no Python/JavaScript expressions, arbitrary templates, import URLs or effect-retry edges.

An `action` is a host-controlled durable protocol, not a public call to a plugin executor. The
registered descriptor owns which identity, read-back, later-turn confirmation, staff approval,
consent and verification are necessary. The runner cannot substitute a weaker policy ID. Existing
caller booking retains its caller confirmation protocol; it does not acquire universal staff review.
The quote example uses a reviewed action protocol to collect and calculate the draft before any offer;
the author cannot manufacture a total by populating a host-owned field.

The host's deep `advance/apply` operation owns current authorization, an exact prepared snapshot,
durable claim-before-I/O, adapter dispatch, result verification and audit. A caller never receives
`Proceed(effect)` and coordinates claim/execute itself. Agents reach mutating capabilities only
through recipe action protocols, not a second directly callable tool path.

Authorization is set intersection, not an ordering such as admin > clinician:

`current host policy ∩ trusted capability floor ∩ current actor grants ∩ pack restrictions`.

Enforce it for caller tools, staff APIs, job execution and any retry/reconciliation entry. Protected
clinical capabilities additionally require the host's professional privileges. Keep nonclinical
catalogs free of clinician/nurse choices unless the deployment has those authorized capabilities.
Field privacy defaults private and can only tighten a registered floor; host-owned fields and
computed totals cannot become caller/model input through a form edit.

### Actions and receipts

Prepared actions contain resolved canonical inputs **and outputs that determine the action**:
destination/contact, exact text or quote lines and total/currency, resource/time, source versions,
renderer, code and binding references. Confirmations and approvals bind this snapshot and its revision.
Ordering an unrelated confirmation before an action is not sufficient.

Distinguish channel preference from consent for the exact message/purpose required by the host.
An intake checkbox cannot alone authorize an unknown future quote message. A changed prepared
recipient, body, source or quote invalidates the relevant proof and approval.

Unknown provider outcomes become `uncertain` and are never automatically replayed. A verified
provider acceptance is still only **accepted**, not recipient delivery, quote acceptance, completed
repair or fulfilled care. Preserve those distinctions in receipts, UI and assistant wording.

## Releases, bindings and migration

An immutable release records canonical pack bytes, schema/recipe/renderer digests, installed
capability artifacts, a full runtime image digest for wrappers of current code, and private binding
fingerprints. Derive configuration-reference closure; do not pretend this discovers arbitrary Python
imports. Existing wrappers are pinned as part of the complete image/build manifest. Verify installed
artifact bytes, not merely version labels or a distribution's unverified RECORD text.

Binding identity includes business, provider account/principal, source/resource, environment,
semantic configuration and adapter/plugin implementation artifact. Compare the pinned identity with
the currently attested binding before dispatch. If a credential change cannot be attested as the same
identity, block and re-review; a secret-ref name or unchanged `from_number_label` is not sufficient.
Secrets are resolved privately and never appear in packs, tools, prompts, public catalogs or reports.

Use one compiler-derived **effect projection** for both semantic diff and effect hashing. Anything
feeding calculations, actions, read-backs, source/identity checks or verification is relevant, including
language/title settings when they affect verification. Owners cannot label a relevant field cosmetic.
Treat model-visible instructions and routing descriptions as semantic by default; static dataflow does
not prove that a prompt edit cannot change model behavior. Pure UI-only changes may be classified
separately only when they do not enter those paths.

Publication creates an eligible immutable release with authenticated review and scenario evidence.
Activation is a separate compare-and-swap deployment handover: quiesce admissions, drain in-flight
effects, finish or hand off calls, stop/release the old runtime, start and attest the target runtime.
Keep current non-expiring ownership claims and manual crash recovery. V1 has no hot code loading.

New sessions use the activated release. Old data-only plans may be resolved by digest only if the
same attested runtime image/catalog and required bindings can execute them, the schema dialect is
supported and nothing is revoked. Otherwise mark work `blocked_incompatible`, retain it read-only,
and require explicit migration/re-preparation. No silent reinterpretation under a new pack.
Revocation applies to releases, blocks and bindings. Current staff enrollment, consent, opt-outs,
suppression, subject access, mandatory policy and source freshness are rechecked despite pinning.
Rollback never rewinds external effects, ledger events or consent and never revives invalid approvals.

### Existing work: no unsafe grandfathering

The current hash covers kind, patient and payload, not executor code or connection identity.
SDK v1 already supports installed communication plugins. Export clinic/salon as an R0 history
reference, but **do not exempt legacy external work from binding/code checks by connector name**.
Built-in aliases such as `configured-calendar` can also hide mutable account/source configuration.

Retain old hashes/approvals as audit evidence. Where execution identity was never recorded and cannot
be independently attested, block unexecuted external work until re-prepared and approved on a new
revision, with consent refreshed as required. Do not guess historical fingerprints from today's code.
Uncertain/running work must be investigated/reconciled first, not migrated into a fresh send. Pending
caller bookings need a current source check and fresh read-back/confirmation when semantics changed.
Completed history remains readable. This conservative cutover can require staff effort and must be
rehearsed on copies before deployment.

## Existing versus needed

| Area | At `a2f520c` | Work required |
|---|---|---|
| Safety/execution kernel | Consent, approvals, durable jobs/claims, receipts, audit, uncertain recovery | Keep one effect owner; bind definitions/code/connections and add live revocation |
| Domain profiles | Clinic and salon; clinic-shaped types and regex vocabulary | Pack contract; neutral schemas, party/subject/resource/service/booking ports |
| Agents | 15 roles and intents fixed in Python | Plan-derived routing/tool views with separate actor authority |
| Workflows | 13 kinds and per-kind policy branches | Registered request schemas, action protocols and bounded recipes |
| SDK v1 | Trusted communication delivery connectors; strict envelope | Preserve v1; separate capability SDK for new domain actions, typed failures and port conformance |
| Identity | Staff tokens/enrolled OIDC; caller name/DOB or phone checks | Strategy contracts and strong end-customer/subject proof for real use |
| UI | Hardcoded task forms/labels; build-time clinic/salon branding | Schema-driven workbench, runtime presentation and private builder/release UI |
| Verification | One fixed synthetic clinic rehearsal | Per-pack scenarios plus common refusal/privacy/crash/compatibility gates |
| Deployment | Isolated processes/stores, SQLite/Postgres app data | Release/artifact store and controlled activation; retain initial topology |

Only a new combination of existing registered behavior should be configuration-only. A new adapter,
business algorithm, schema meaning or side effect still needs reviewed code. Neither the Studio nor
an LLM can manufacture that capability by adding a label.

## Example: auto repair

The [example pack](example-pack.json) composes vehicle intake, one-resource inspection booking,
authenticated staff findings, a **new reviewed quote-draft lifecycle/calculator**, and an approved
message offering that exact quote. Quote creation is an explicit action; totals are computed by code.
The message has an explicit non-clinical subject and is prepared from the exact quote revision.
It does not authorize repairs, accept a contract, charge a card, or use a generic `set_status` action.

This domain is **not added to the app** by this document. Its identity/ownership, booking, records and
quote blocks have to be implemented and validated first. Multi-resource scheduling, payments,
customer quote acceptance and new clinical execution are excluded from the first harness release.

## Delivery plan and exit gates

1. **Offline contract/compiler, no live wiring.** Export current profiles as references to reviewed
   host content, not regex or magic signed-override fields inside user packs. Compile one canonical
   catalog into matching schemas, prompts/tools, forms and a lock. Gate: unchanged clinic baseline,
   deterministic output and refusal of unknown IDs, authority/privacy widening and unsafe graphs.
   Capture a new salon-specific baseline from its existing scripted flows: `tests.profile_baseline`
   is clinic-specific and cannot simply be run unchanged against salon data.
2. **Explicit context.** Thread business/run scope through sessions, tools, triage, verification,
   voice/phone and automation. Remove runtime `active()`/settings lookups. Gate: existing flows,
   anonymous-to-verified transitions, parallel synthetic business contexts and restarted jobs keep
   scope; no request-level configuration swapping. Keep deployment process isolation.
3. **Canonical registry and execution integration.** Derive caller/staff availability and UI forms;
   introduce prepared-effect/release binding and migrate old work explicitly. Route existing
   scheduling mutations and generic workflow actions through one host claim/execute/verify owner,
   refactoring—not merely nesting a new writer transaction around the old network call. Gate:
   baseline behavior, binding changes, staff restrictions, duplicate claims, stale sources,
   revoked consent/identity and unknown outcomes. Delete migrated duplicate lists and direct paths.
4. **Release Studio.** Add business-scoped catalog, draft revision/If-Match, form preview, semantic
   diff, synthetic scenario run and authenticated publish/activation APIs. Gate: concurrent-edit
   conflicts, stale reports, missing artifacts, revocation and failed rollout/rollback paths.
   Forms first; a drag-and-drop canvas is an editor for the same contract, not another engine.
5. **Third-domain proof and extension SDK 0.x.** Implement repair blocks and conformance tests,
   then add the example without core/domain-name edits. Gate: ownership refusals, staff-only
   findings, deterministic quote creation, exact quote/message approval, uncertainty and privacy.
   SDK v1 communication input remains byte-compatible. New channels require negotiated host
   consent, opt-out/suppression, scheduling and receipt features; they are not inferred from a name.

**First implementation unit:** the offline compiler and clinic/salon export, with zero runtime
behavior change. Its initial slice now preserves legacy renders and derives form/tool/recipe
metadata with deterministic output and refusal checks. New-recipe prompts and executable release
locks remain open; sealed legacy references do not claim to implement them. This demonstrates the
authoring source of truth before investing in a visual editor.

## Product choices with recommended defaults

- Builder user: business administrator; reviewed code installation is an operator permission.
- V1 audience: existing clinic/salon and appointment-based service businesses; scheduling optional.
- Publishing: explicit authenticated decision; dual control where host/organization policy requires.
- Data scope: one business/store/runtime. Custom entity schema IDs are open, access remains scoped.
- Identity: anonymous/public steps allowed; protected operations choose an approved strategy meeting
  the block's floor. Name-plus-phone is not assumed sufficient to accept a quote or authorize repair.
- Scenario mode: deterministic fake-provider gates; live/provider/security/clinical acceptance is a
  separate deployment requirement. Do not advertise a synthetic pass as production approval.
- Retention: keep exact release/code/evidence while referenced by nonterminal work, plus the
  applicable audit policy. No universal retention period is chosen here.

## What was validated for this proposal

`python3 docs/architecture/business-harness/check_design.py` checks Python/JSON syntax, that the
signature methods remain unimplemented, and this example's references, forward graph and protocol
fixture. Three deliberately inconsistent examples are rejected. Local document links also resolve.
These are static document-consistency checks for the proposal, not an engine test. The later offline
compiler has its own [behavioral checks and scope](../../offline-business-packs.md#verification).
Neither validation path demonstrates runtime activation or live provider integration.
