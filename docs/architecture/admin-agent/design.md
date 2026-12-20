# Admin configuration for new conversations

An enrolled business admin opens `/admin`, signs in, edits the welcome message, default
model and voice controls, and saves. The save response says that the revision applies
to new conversations. `/client` and `/` use the same chat and voice component.

```python
view = AgentConfigStore().view(actor)
saved = AgentConfigStore().save(actor, base_revision=view['revision'], configuration=edited)
# SessionStore captures once for a new conversation; restores use the persisted profile.
profile = AgentConfigStore().capture()
```

## Synthesis decision

Use candidate B's per-conversation semantics with candidate A's small append-only store
and POST save. Root scored A/B as 3/3 for authorization, 2/4 for conversation consistency,
3/3 for ownership, 1/4 for admin usability, and 3/2 for compatibility. The cross-judge scored
A/B 15/14 overall but also recommended B's semantics with A's shape because an admin save
that requires a separate operator restart does not meet the intended workflow well.

Candidates: A `c8cc39c`, B `e8347d9`. The
[cross-judge](t3-thread://v2/915d6db7-1101-49e9-81d7-95a7cf696fd5/thread:delegated-task:command%3Amcp%3A596f2394-553f-45d6-b05e-96d80a1ae9ea%3Adelegate-task%3A8fd3e272-1f26-430b-b065-19f0e23c214e)
was Claude Opus 5.5, the same family as A, and disclosed that overlap. Both alternatives
were read end to end. No runtime claims are made for candidate stubs.

Grafts from A: one append-only revision table; canonical model specs using the existing
parser; POST through the existing proxy; optional constructor parameters that preserve
the existing offline factory seams. Keep B's frozen nested values and persisted session
profile. Reject global live mutation, restart controls, three configuration tables,
public credential editing, new staff authority, and new provider retry behavior.

## Ownership and interfaces

`agent/configuration.py` owns immutable tuning/profile types and `AgentConfigStore`:
`view`, `save`, and internal `capture`. The app schema creates one
`agent_config_revisions` table keyed by clinic and revision. A row contains the entire
bounded non-secret configuration, author and timestamp; the rows are the audit history.
No update or delete API exists. The writer transaction checks membership and the expected
revision before appending. A stale save returns 409 and cannot overwrite another admin.

`SessionState.agent_profile` is optional only for old data and direct/offline construction.
The production session store captures the current configuration for a new session.
`ChatSession` uses one profile for eager and lazy model construction and the greeting.
The existing persistence path stores the profile with the session JSON. Restores retain
that profile. A legacy missing field uses the environment baseline, never the current
admin configuration, and acquires a pin on its next successful ordinary persistence.
The existing best-effort session-write behavior is unchanged; this increment does not
claim a durable session when the database rejected its writes.

Model routing is captured from the existing role-override precedence. Only the default
model is editable. Per-role overrides and effort are server-managed, and their effective
values are visible to admins. Staff drafts continue using server model settings and are
explicitly outside conversation configuration. Canonicalization accepts the bare model
names already supported by `parse_spec`. No model is changed during implementation tests.

The voice route, inbound and outbound calls pass the profile's tuning to the receiver.
Receiver idle, LiveKit room timeout, STT end-of-turn settings, bridge grace/filler, and
both Cartesia request paths use it. Optional keyword arguments keep existing standalone
speech helpers usable. Production conversation paths always supply the captured values.
Non-editable transport endpoints, credentials, speech model/version, effort, sample rate,
rate limits, phone transfers and capacity remain server-owned deployment settings. A
deployment changing these is outside the promise that UI saves preserve existing calls.

## API and UI

GET and POST `/staff/agent-config` require an active personal or enrolled OIDC admin of
the current clinic. Disabled staff authentication or another clinic returns 404; other
roles and the shared operator token receive 403. The API works independently of the
workflow feature flag. All responses use no-store. It returns only explicit non-secret
fields, credential-presence booleans and recent revision metadata.

POST accepts `base_revision` and a complete strict configuration. Save validation bounds
the welcome text and model/voice identifiers, rejects control characters and non-finite
numbers, and checks the model's configured provider. Existing valid environment values
are not rejected on startup because admin bounds apply only on save. The view flags any
environment fields outside those bounds. The shared request-body middleware remains the
size boundary. There is no custom JSON parser or duplicate stream-limiting layer.

The admin form holds the staff token only in memory, clears it on sign-out or revoked
authentication, preserves unsaved edits on errors, and offers explicit reload on a stale
revision. It shows the business, revision, configuration status, editable conversation
and voice controls, server-managed model overrides, and recent changes. A client link
opens the existing public experience. The public view never receives the configuration
document, server credentials, staff identities or role claims.

Admin provisioning uses the existing local CLI; no public signup/bootstrap route is
added. The server remains one business per process. Business identity, storage, clinical
policy, confirmation/read-back rules, safety prompts and plugins are not editable.

## Implementation gates

1. Configuration types, append-only CAS, active-admin/clinic enforcement, key-presence
   checks and no-secret API responses. Include SQLite and real Postgres contracts.
2. Persist/reload the profile, keep default clinic behavior unchanged, and prove eager
   and lazy models plus voice/STT/TTS consume captured values after another save.
3. Admin/client pages, proxy allowlist, revoked/denied/stale states, lint, build and
   browser checks on isolated synthetic records. Keep the chosen model; live AI remains
   blocked by exhausted credits. Speech-provider tests are distinct from AI tests.

Root revises this boundary if implementation exposes repeated workarounds. The sketch
in `interfaces.py` is documentation only; the application implements its own typed code.
