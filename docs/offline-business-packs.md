# Offline business packs

The first harness increment exports the installed clinic, salon, restaurant, bar, school or university metadata and compiles a data-only
draft into an inspectable plan. **Plans are non-executable.** There is no runtime loader, activation
API or builder UI. Editing a pack does not change the running application.

This implements the first slice of the [business harness design](architecture/business-harness/README.md).
Dynamic prompts, release locks, attested connection/code identity, migration and execution integration
remain future work. The repair-shop pack in the design is illustrative and is not accepted here.

## Try it

From the repository root, with the backend dependencies installed:

```sh
uv run --locked --project backend python scripts/business_pack.py export salon --output /tmp/my-salon-pack --business-id my-salon
uv run --locked --project backend python scripts/business_pack.py compile /tmp/my-salon-pack/pack.json --output /tmp/my-salon-plan.json
```

Choose new paths: export refuses an existing directory, and compile refuses an existing output file.
The first command writes `catalog.json`, `pack.json` and `plan.json`. The second re-captures installed
metadata and checks the pack's catalog digest; it never trusts a catalog file provided by the author.
With unchanged code and inputs, the plan bytes are identical. Digests cover canonical JSON without
the file's trailing newline. Any application Python, SDK Python or backend lockfile change invalidates
the catalog pin; export again and review the resulting draft. This broad fingerprint is an offline
staleness check, not an executable release lock or a claim about provenance.

The exporter starts a fresh subprocess with an environment built from nothing, an empty working
directory and a separate temporary home. It does not load the repository's `.env`, configured plugins,
credentials or existing database. Models, EHR and workflow services are inert while the installed
code produces prompts and tool definitions. Socket connections are refused during capture. This is
isolation for known installed application code, not an OS sandbox for untrusted plugins.

## What can be composed

The unstable `business-pack.offline/1` format accepts these blocks:

| Block | Available behavior |
|---|---|
| Form | Reference an installed caller or staff payload schema; tighten required fields, string length, integer bounds or privacy |
| Recipe | Up to 16 forward-only collect, action and terminal nodes; at most three collection reasks |
| Request action | Reference an enabled caller request kind and its host-owned confirmation protocol |
| Staff message action | Reference the existing exact-message approval protocol and a business-scoped binding slot |
| Policy restriction | Select a subset of a capability's existing actor roles |

For example, replace a form's empty `restrictions` list with:

```json
[
  {"field": "body", "max_length": 120, "privacy": "sensitive"},
  {"field": "subject", "required": true}
]
```

Use this with `caller.communication` or `staff.communication`. Both the derived form and recipe
tool schema receive the same constraints. Only fields in the referenced schema are accepted.
Length/bound restrictions currently support unformatted direct string/integer properties. Date,
date-time and other formatted fields cannot receive length/bound overrides. Nullable unions cannot
be made required or receive length/bound overrides. The compiler inspects JSON schemas; it does
not execute the underlying Pydantic validators or prove that every form can be filled. Existing
cross-field checks, such as the waitlist date window, remain host-owned. Packs cannot add custom
validators. Privacy starts at the installed schema's private/sensitive floor and may only tighten.
There are no public fields in this increment.

Recipes refer to forms by ID. An action's form must have been collected on every path leading to it,
and its schema must match the registered action. Action protocols come from the catalog; a pack
cannot replace confirmation or approval with its own policy. Failed or declined transitions may
only end in refusal or handoff. Missing, cyclic, ambiguous and unreachable graph references fail
compilation. Collection reasks are a bounded metadata budget, not executable loops.

A collection-only or terminal-only recipe may also compile. Its `completed` outcome means that
recipe ended, not that an external effect occurred. Missing failure/decline edges are left implicit
in this offline format; an execution contract must define them before activation can exist.

`request.refill`, for example, describes recording a caller's request for staff review. It does not
grant prescribing authority. `communication.send` is staff-only metadata with a required
`communication.legacy_v1` binding slot. The slot contains no credentials, provider account or
execution permission; no connector is called. Neither form privacy nor recipe policy alters the
live workflow service in this phase.

Non-clinical authoring catalogs expose seven agent roles and five request kinds: intake,
communication, billing, knowledge and waitlist. They omit clinical schemas. Live staff routes now
enforce each installed profile's allowed kinds as well. Authored pack restrictions remain offline;
applying those custom restrictions at execution still belongs to the integration phase.

## Inspect the artifact

`offline-business-plan/1` always contains `executable: false` and separates:

- `legacy_reference`: the existing prompts/tool schemas, preserved as compatibility evidence.
  It includes raw registered role prompts even for disabled roles; these are not availability grants.
- `views`: forms, recipe tools, recipe graphs, enabled role catalog and effective action contracts
  derived from the draft and installed metadata.
- Source, catalog and pack digests, business/profile identity, binding slots and restrictions.

Legacy prompts are not regenerated for authored recipes. The compiler does not claim that these
new tool views can yet be supplied to a live agent. New roles, schemas, custom fields, domains,
identity strategies, code modules, URLs and executors need later reviewed implementation. The
format is internal and has no public SDK compatibility promise; Connector SDK v1 stays unchanged.
Recipe tool IDs are logical references; provider-compatible tool names and outcome handling still
need an adapter in the execution-integration phase.

Failures return a nonzero exit status and JSON with fixed diagnostic codes and field/index paths.
Authored values, unknown key names, catalog contents and captured subprocess logs are not echoed.
Output paths are local authoring artifacts; keep them out of a public release if they contain your
private draft metadata.

## Verification

```sh
cd backend
uv run --locked pytest -q tests/test_business_pack_compiler.py tests/test_business_profiles.py tests/test_salon_profile.py
```

The clinic retains its original byte-for-byte flow baseline. A new fixed-date salon capture checks
booking, cancellation, a communication request and escalation with scripted models, synthetic data
and blocked network access. Tests compare compiled references with actual model prompts/tools,
check deterministic outputs and refusal cases, and exercise the CLI in a hostile inherited
environment. These are offline/compiler checks, not evidence for live-provider or patient use.
