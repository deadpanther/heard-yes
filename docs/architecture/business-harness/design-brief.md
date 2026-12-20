# Business-composition harness: design brief

Status: design and gap assessment only. The application at `a2f520c` is the baseline.
This branch must not introduce a runtime rewrite, alter production behavior or deploy anything.
The deliverable is a concrete architecture, usage sketch, core type/module contracts, example
domain declarations, a current-versus-needed map and an incremental migration/verification plan.

## User goal

Let people assemble an assistant for their business from reusable building blocks instead of
editing clinic-oriented core files for each domain. A business owner should be able to describe
the desired behavior, configure approved blocks, preview/test it and activate a reviewed release.
A developer should be able to supply a genuinely new capability through a documented extension
contract. These are different trust levels; neither lets a caller rewrite authority or policy.

## Grounding

- [Current architecture](current-architecture.md): source-backed runtime, extension and UI map,
  synthesized from two independent source explorers. A few explicit editorial clarifications
  distinguish backend-runtime isolation from host deployment, EHR storage from app storage, and
  definitive failures from uncertain outcomes.
- [Preserved constraints](preserved-constraints.md): confidence-labeled rationale and gaps from
  Git, comments, tests and decision/review docs. GitHub repository metadata was attempted and
  returned HTTP 404. No project-scoped external document/chat/infra/analytics evidence was supplied.

These artifacts are source-reading evidence, not tests of newly proposed behavior. Risks about
salon staff workflow availability, custom titles or plugin swapping are not proven incidents.
Keep the existing clinic baseline and live-provider/readiness limits explicit.

## What exists

Business profiles, 15 fixed logical agent roles, 13 fixed task kinds, six actor-role values,
constructor-injected session dependencies, prepare/confirm and booking verification, persisted
tasks and approvals, staff enrollment, opt-out/suppression, durable jobs/receipts/reconciliation,
SQLite/Postgres app stores, isolated one-business runtimes, SDK v1 communication connectors,
staff/caller UIs and a single synthetic clinic rehearsal.

Important limits: profiles filter caller roles and reword clinic-shaped contracts. They do not
add schemas, roles, intents, task kinds or policy. Scheduling is always on. EHR contracts require
patient/practitioner/insurance/clinical data concepts. SDK v1 plugins can narrow the existing
communication envelope; the strict host payload prevents adding arbitrary plugin fields. SDK
permission/destination declarations are not OS/network enforcement. Staff-side capability
availability needs its own server-side contract, not reliance on caller routing or UI hiding.

## Design questions to answer

1. What are the actual reusable blocks: entities/forms, capabilities/effects, agents, workflow
   recipes, adapter bindings, identity, policy references, presentation and scenario gates?
2. Which are reviewed executable code, which are validated data, and which rules stay in the host?
3. How does the owner compose and preview a business, and how does a developer add a new block?
   Show at least two realistic call sites and one readable business definition before the types.
4. Where is the authoritative registry? How do backend validation, model tool schemas, triage,
   UI forms and deployment manifests derive from it without hand-synchronized lists?
5. What replaces clinic-shaped data semantics? Distinguish party/customer, optional subject
   (patient, vehicle, pet), bookable resource, service and booking. Do not pretend word replacement
   handles service duration, ownership, age/eligibility, multi-resource scheduling or authentication.
6. How do workflows describe data collection, reads, prepare, confirm, approve, effect, receipt
   verification and handoff without becoming an arbitrary-code or unbounded automation engine?
7. How do publication, schema/dependency locks, sessions, pending actions, approvals, jobs and
   receipts bind to immutable definitions? What happens to existing work after an update,
   incompatible executor change, revocation or rollback? Pinning must not freeze revoked consent,
   disabled staff, channel opt-outs or current mandatory policy checks.
8. How does an explicit business runtime context reach tools, prompts, model threads and
   background/phone jobs? Preserve process isolation initially; do not mutate global settings
   per request or assume ContextVars reach ThreadPoolExecutor.submit.
9. How do secret references and adapter bindings stay business-scoped and outside model context?
   A data-only definition cannot install Python, import arbitrary modules or provide executable URLs.
10. What forms/catalog APIs, release/diff UI and simulator does a builder need? Existing clinical
    workbench labels and build-time branding are not a general business studio.
11. What stays compatible with SDK v1? If a new capability/domain SDK is needed, define that
    boundary explicitly rather than silently breaking the existing communication-handler contract.
12. What can users configure with existing blocks, what needs a new reviewed extension, and what
    requires a host safety release? Prompted natural language should produce a draft, not deploy code.

## Alternatives and delivery

Compare two structurally distinct whole-system shapes: a declarative pack compiler producing an
immutable runtime plan, and a code-first capability/plugin kernel with configurable reviewed recipes.
Do not average them into an unexplained hybrid. Judge interface depth and real extension cost,
not just a diagram. If candidates converge, still supply an explicit counterdesign and explain
the convergence. No new external framework is required unless a concrete missing capability
justifies it; a frontend canvas alone does not implement a workflow engine.

Initial deployment stays one active process per business, and runtime claims/manual crash recovery
stay unchanged. Preserve authorization, code-owned confirmation/consent, exact-effect approval,
claim-before-I/O, verified receipts, source/version checks, audit and uncertain no-replay. Domain
policy may narrow authorized actions; agent or workflow labels cannot grant clinical authority.
Clinical safety classifications and any professional privileges need host-controlled definitions.
Existing clinic safety responses and baseline must remain stable during migration; other locales
would require separately reviewed host safety policies, not tenant edits to emergency handling.

Give a phased migration whose first unit is independently verifiable. Prove the architecture by
reproducing clinic/salon and then introducing a non-healthcare scenario that needs new data and
workflow semantics (for example vehicle intake, an inspection booking and a staff-reviewed quote).
Distinguish composing existing blocks without core edits from implementing a genuinely new block.
End with explicit v1 scope, excluded capabilities, failure/refusal scenarios and open product choices.
