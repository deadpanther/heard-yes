# Design comparison and synthesis

Design-only candidates over baseline `a2f520c`; neither implements an engine.

| Candidate | Commit | Preferred shape |
|---|---|---|
| X, Claude Opus 5.5 | `a282e67fd550c192707592f6bbacd24c9648b2a4` | Data-first compiler, explicit profile export and phased migration |
| Y, GPT-6.1 Sol | `fb7a0d8a37066ff562ab9c0f33f7d7b6dd4be949` | Data-first compiler, deeper execution facade and immutable per-actor context |

Both also developed a distinct code-first counterdesign: business application packages own forms,
tools, prompts and reviewed recipe code; owner configuration selects recipes and parameters.
That shape is useful for implementing domain algorithms, but gives owners less composition without
a code release and spreads form/tool/recipe derivation among packages.

## Judgment, not a benchmark

The independent cross-judge was a fresh Claude Opus 5.5 agent, a different family from the parent.
The judge's family also authored X; this overlap is explicit. It scored six rubric criteria 0–4:

| Criterion | X | Y |
|---|---:|---:|
| One source of composition truth | 3 | 3 |
| Host policy authority | 2 | 3 |
| Exact effect/code binding and live revocation | 2 | 3 |
| Non-healthcare semantics | 3 | 2 |
| Migration feasibility | 3 | 1 |
| Interface depth | 2 | 3 |

These subjective scores are architectural judgments, not measured performance or validated behavior.
Both totaled 15/24. The judge recommended X's migration structure as the base; the parent agrees
with that structure while rejecting several contracts in both candidates.

## Chosen synthesis

Use X's compiler-first migration and limited v1, graft Y's deep action boundary, separate per-actor
scope, private binding identity and block/binding revocation, and fix the issues below. Domain code
owns reviewed quote/eligibility/booking semantics; pack data owns their bounded composition.
This is a deliberate boundary, not two competing runtime engines.

| Issue found in comparison | Final design decision |
|---|---|
| X assumes old communication tasks use only built-ins | False at baseline: SDK v1 plugins already exist. Legacy external work without attested code/binding identity needs re-preparation, including mutable built-in aliases. No connector-name exemption. |
| X exposes gate → claim → effect coordination to callers | Keep those stages in one host-owned execution service; no public `Proceed(effect)`. |
| X omits live binding comparisons and identity implicit in secrets | Attest provider principal/source/environment and implementation; compare current versus pinned fingerprints. Unknown identity changes block. |
| Y permits effects through both agent capability lists and recipes | Derive tools from recipe reachability. Mutations use only the action protocol. |
| X lets authors classify `affects`; Y privacy is freely authored | Compiler derives effect relevance; privacy/field ownership cannot weaken registered floors. |
| Both use weak/missing anonymous, proof-expiry and role models | Explicit anonymous/verified/staff/delegated states; fresh/current checks; no role hierarchy or agent-name authority. |
| Y closes subject/staff-event kinds in core literals | Registered namespaced schema/event IDs. |
| Wrapper/dependency hashes omit parts of Python execution | Complete runtime-image/build artifact pin for existing-code wrappers; no claim that config references reveal arbitrary Python imports. |
| X stores a magic signed override in pack data | Reviewed host content referenced by catalog digest; no unimplemented trust key or user-authored regex override. |
| Quote fields/lifecycle are underspecified or generic setters | Explicit staff findings, reviewed quote creation/calculation and exact offer action. No generic arbitrary status setter or quote acceptance in v1. |
| V1 messaging default is clinic-specific | Supply an explicit message subject in general packs; do not change the SDK v1 schema. |

Additional parent decisions: single-resource v1; optional scheduling; no mandatory second-person
publisher unless host policy requires it; explicit publish versus deployment activation; data-plan
retention only when this runtime can actually execute it; no inference of live readiness from scenarios.

## Validation and remaining uncertainty

Candidate artifacts were checked for JSON/Python syntax and manually traced. The cross-judge found
real contradictions in design claims but executed no engine. The final artifacts receive syntax,
reference/graph consistency and documentation checks only. Nothing demonstrates an implemented
compiler, live integration, policy enforcement or tenant migration.

Source-level concerns about salon staff kinds, custom provider titles and plugin replacement remain
unexecuted risks, not newly demonstrated production defects. External repository history was
inaccessible (GitHub HTTP 404); unrelated document/chat/infra sources were not inspected.
