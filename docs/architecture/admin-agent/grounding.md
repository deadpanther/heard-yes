# Admin agent configuration: where it attaches (Phase A explainer)

I made no changes, called no providers and ran no tests. Base is `main@45740dd`, branch `feat/admin-agent-configuration`.

## Overview

Every behavior knob you want to configure is read today from one module-global object, `settings = Settings()` in `backend/app/core/config.py:182`. That object is built from env once per process, for one business. Callers import it by name and read it lazily, at different moments: when a session is built, on each turn, on each utterance, on each idle-loop tick, or when an audio track is subscribed.

So the real question is not where to store the config. Storage is easy: one app-DB table. The question is **when a stored value is turned into the values the call sites read**. That choice gives two viable designs:

- **A, restart-applied:** overlay the stored config onto `settings` once, at startup.
- **B, per-session snapshot:** freeze the config into each session when it is created, and pass it to every call site.

Hot-mutating `settings` while the app runs is not viable. A live call would change halfway through, as explained under Gotchas.

## Key concepts

- **`Settings` / `settings`** (`core/config.py:7,182`): pydantic `BaseSettings` read from env. Tests change it with `monkeypatch.setattr(settings, ...)`, for example `tests/test_voice_filler.py:271`.
- **`ChatSession`** (`agent/runtime.py:122`): one conversation. It builds its models at construction: triage, supervisor and scheduling through `model_factory(name)`. It builds registered workflow agents **lazily**, in `_agent()` through `self._model_factory(name)` (`runtime.py:197-208`).
- **`SessionStore`** (`agent/session_store.py:19`): an LRU/TTL cache over the `sessions` and `session_turns` tables. A cache miss restores the session through `load_session()`, then calls `make_session(state)`. That means a restored session is a **new** `ChatSession`, built with whatever config is current at that moment.
- **Persistence** (`agent/persistence.py`): `SessionState` is stored as JSON in `sessions.state`. `load_state` uses `TypeAdapter.validate_json`, so fields added later fall back to their defaults. Agent LLM histories are never saved: a restored session replays the transcript to fresh agents.
- **Voice stack:**
  - `VoiceReceiver` (`voice/receiver.py:34`) owns the room, the idle loop and the greeting.
  - `VoiceBridge` (`voice/bridge.py:94`) owns turn grace, filler, and the call to `chat.send`.
  - `stt.transcribe` (`voice/stt.py:22`) runs Deepgram Flux end-of-turn detection.
  - `AgentSpeaker` → `services/tts.stream_pcm` → `_request` is the Cartesia path for voice calls.
  - `POST /chat/sessions/{id}/tts` → `services/tts.synthesize` is the browser fallback path.
- **Staff identity** (`workflows/auth.py`):
  - The `workflow_staff` table holds per-person tokens (stored as hashes) and enrolled OIDC subjects.
  - Roles come from the server: `operator|nurse|clinician|admin|auditor`.
  - The legacy `STAFF_API_TOKEN` always resolves to `role='operator'` (`auth.py:147`), so it can never be admin.
  - Admins are enrolled through the existing CLI, `workflows/cli.py add-user`. No signup path is needed.

## Global setting reads that matter

| Knob | Setting | Read at | When it is read |
|---|---|---|---|
| Model selection | `agent_model`, `supervisor_model`, `scheduling_model`, `triage_model`, `agent_role_models` | `agent/llm/factory.py:37-42` `model_for_agent` | At `ChatSession.__init__` (triage, supervisor, scheduling), and lazily per registered agent in `_agent()` |
| Model effort | `agent_effort`, `openai_reasoning_effort` | `llm/openai_model.py:50`, `llm/anthropic_model.py:43` | At model construction |
| Readiness | all model specs | `core/checks.py:31 model_specs`, `:204 missing_llm_keys` | At startup (`main.py:29,60`) and on `/ready` (`api/routes/health.py:28`) |
| Greeting (browser and inbound phone) | `business()` profile name | `agent/prompts.py:11 greeting()`, called from `runtime.py:213 greet()` | `POST /chat/sessions` (`api/routes/chat.py:32`); `voice/phone.py:122` |
| Greeting (outbound) | profile name | `voice/outbound.py:54 greeting(first_name)` → `chat.announce` | When an outbound call is placed. It is a separate pre-verification script. |
| Voice ID | `cartesia_voice_id` (and `cartesia_model`) | `services/tts.py:81-83 _request` | On every TTS request, on both the stream and the POST path |
| Voice idle | `voice_idle_timeout_seconds` | `voice/receiver.py:116,118`; **also** `voice/rooms.py:59` (LiveKit `empty_timeout`) | On every idle-loop tick, and at room creation |
| Filler | `voice_filler`; the text lives in `FILLERS` (`bridge.py:61`) | `voice/bridge.py:187 _start_filler` | Per turn |
| Turn-end grace | `turn_end_grace_ms`, `turn_end_grace_connector_ms` | `voice/bridge.py:85-87 grace_seconds()` | Per utterance |
| End-of-turn | `deepgram_eot_threshold`, `deepgram_eot_timeout_ms` (and `deepgram_model`) | `voice/stt.py:28-32`; `bridge.py:82 partial_timeout_seconds()` | Per track subscription (on reconnect too), and per partial |
| Next to these (not requested) | `barge_in_min_words` | `voice/speaker.py:40` | Per partial |

## How it works today

```mermaid
flowchart LR
  ENV[env / .env] --> S[settings global]
  B[Browser /] -->|POST /chat/sessions| C[chat.start_session]
  C --> SS[SessionStore.create] --> CS[ChatSession.__init__\nmodel_factory: triage/supervisor/scheduling]
  C -->|greet| G[prompts.greeting]
  B -->|POST .../voice| V[chat.start_voice]
  V --> R[rooms.ensure_room\nempty_timeout]
  V --> VR[VoiceReceiver\nidle loop]
  VR --> STT[stt.transcribe\neot params]
  VR --> BR[VoiceBridge\ngrace, filler]
  BR -->|get_session per turn| SS
  BR --> SP[AgentSpeaker → tts.stream_pcm\nvoice_id]
  S -.read lazily.-> CS & G & R & VR & STT & BR & SP
```

`VoiceBridge._turn` calls `get_session()` again on **every** turn (`bridge.py:250-253`). If the cache evicted the session, that call returns a freshly restored `ChatSession`. Phone (`voice/phone.py:122-126`) and outbound calls (`voice/outbound.py:92-97`) build their own sessions through the same store, then call `voice.start(..., **call)`. That function already forwards keyword arguments into `VoiceReceiver` (`receiver.py:265-270`).

Public responses carry no credentials:
- `StartChatResponse` = `{session_id, reply}`.
- `VoiceSessionResponse` = `{livekit_url, token: caller JWT scoped to one room, room}` (`schemas/chat.py:9,31`).

## Design candidates

### A: Restart-applied config (overlay at startup)

- **Storage:** add an `agent_config` table. It holds one row per `clinic_id`, with `revision`, `config JSON`, `updated_by` and `updated_at`. Add an append-only `agent_config_events` table, following the `staff_identity_events` pattern.
- **Apply:** in `check_startup()`, **after** `init_db`, load the row, validate it into a strict model, and `setattr` each field onto `settings`. Then **re-run** `config_errors` and `missing_llm_keys`.
  - This order matters: today `config_errors` runs *before* `init_db` (`main.py:29` vs `:34`). Without the re-run, a stored model whose provider key is unset would pass startup and fail only at `/ready`.
  - Validate before assigning: `BaseSettings` does not validate a `setattr`.
- **Call sites:** no change. Greeting needs one new setting that `prompts.greeting` reads, falling back to the current template.
- **Existing sessions:** a restart stops live receivers (`voice.stop_all()` in `lifespan`). After that, every session, new or restored, uses the active revision. A session restored with a different model works, because agents rebuild from the transcript anyway.
- **UI semantics:** the API stores a **pending** revision and reports the **active** revision, loaded at boot, beside it. The UI says "applies after restart".
- **Cost:** smallest diff, and existing tests keep working. Changes happen only when an operator restarts the process. The process restart drops in-flight calls.

### B: Immutable per-session snapshot

- **Storage:** the same table, but changes apply immediately to *new* sessions.
- **Snapshot:** add a frozen `AgentProfile` (non-secret fields only). In `SessionStore.create()` (and the phone and outbound paths, which also go through `create`), resolve env defaults plus the stored row into an `AgentProfile`. Store it on `SessionState` as `agent_profile: AgentProfile | None = None`.
  - Put it on the dataclass level, **not** inside the `extra="forbid"` `CallerDetails`. Otherwise a code rollback makes `load_session` return `None`, and the session is lost.
- **Plumbing:**
  - `ChatSession`: `model_factory = lambda name: model_for_agent(name, profile)`. Factory signature becomes `model_for_agent(agent_name, profile=None)`. This covers the lazy `_agent()` path too, so models are never mixed within one session.
  - `greet()` uses `profile.greeting`. Normalize it the same way `announce` does; `greet` currently appends raw text.
  - Voice: the route and the phone/outbound paths already hold `chat`. Pass `profile=chat.session.agent_profile` through `voice.start(**call)` into `VoiceReceiver`. From there:
    - `VoiceBridge(grace_ms, connector_ms, filler)`.
    - `stt.transcribe(audio, on_event, eot_threshold, eot_timeout_ms)` and `partial_timeout_seconds(eot_timeout_ms)`.
    - `AgentSpeaker` / `stream_pcm(..., voice_id)` → `_request(voice_id)`.
    - The idle loop, plus `rooms.ensure_room(room, empty_timeout)`.
  - The `/tts` route reads `voice_id` from the session's profile.
- **Existing sessions:** old blobs have no field, so they load as `None`. **Resolve `None` to the env baseline**, never to "current DB config". Otherwise old sessions would silently change on restore. A live call keeps its profile even if the admin saves mid-call, and even across cache eviction.
- **Cost:** about 10 signature changes across `factory.py`, `runtime.py`, `session_store.py`, `receiver.py`, `bridge.py`, `stt.py`, `speaker.py`, `services/tts.py`, `rooms.py` and `routes/tts.py`. Voice tests that monkeypatch `settings` need defaults that still read `settings` when no profile is passed.
- **Pinned model risk:** a snapshot can pin a model spec. If that provider key is later removed, restored sessions fail. Restricting choices to keyed providers (below) limits this.

## Admin API and frontend attach points (both designs)

**Backend:**
- New router `/staff/agent-config` (GET, PUT with `revision` for optimistic concurrency). Keep it **separate from `api/routes/workflows.py`**: that router's `_enabled()` dependency returns 404 when `workflow_enabled=False`.
- Copy the `_queue_actor` semantics from `api/routes/staff.py:19-27`: 404 when staff auth is off or the clinic doesn't match, 403 unless `actor.role == 'admin'`.
- Send `Cache-Control: no-store`. Audit every write under `actor.id`.
- **No secrets in or out:**
  - GET returns only the non-secret fields above.
  - Model choices are only specs whose provider passes `missing_llm_keys`. The API returns at most a per-provider "configured" boolean, never key values or env names.
  - This keeps credential and provider swapping out of scope.
- **Validation ranges:**
  - eot threshold 0.5–1.0; eot timeout 500–60000 ms (per the `config.py:48-49` comments).
  - Grace ≥ 0; idle > 0.
  - Greeting: capped length, plain text.
  - `voice_id`: a bounded ID string.
  - `parse_spec` must succeed on every model spec.

**Storage placement:** either `APP_SCHEMA` (`db/database.py:65`), or a module-owned `SCHEMA` like `StaffIdentityStore`. On Postgres, `executescript` translates `INTEGER PRIMARY KEY AUTOINCREMENT` (`db/backend.py:72`), so both styles work. I found no SQLite→Postgres copy script in `scripts/` that hard-codes table names.

**Frontend:**
- Add the route to the proxy allowlist `ROUTES` in `frontend/src/app/api/[...path]/route.ts:16`. If it carries an id, also add it to `pattern()`.
- Add a page that reuses the existing in-memory-token sign-in pattern (`StaffQueue.tsx:62,119`, `WorkflowWorkbench.tsx:151`) and `/staff/platform` for `actor.role`.
- Add a nav item to `PAGES` in `components/WorkspaceHeader.tsx:5-10`. Show it only to admins: the `Page` type and `Props` need a new member.
- The public client `/` (`lib/api.ts`, `useVoice.ts`, `useSpeaker.ts`) does not change. It never sees the config, only its effects.

## Migration behavior

- **New tables:** `CREATE TABLE IF NOT EXISTS`. An empty table means env defaults, so there is zero behavior change for existing deployments.
- **A:** the first boot after the first save is when the change becomes visible.
- **B:** old `sessions.state` blobs have no `agent_profile`, so they load with the default `None`, which resolves to the env baseline. If you roll back the code, the extra field is ignored only if the model allows extras. Verify this for the dataclass `TypeAdapter`, or keep the field optional and test a round trip both ways.
- **Both:** `bind_clinic` already ties the DB to one `clinic_id`. Key the config row by `settings.clinic_id` anyway, to match the staff tables.

## Test seams (small, no provider calls)

1. A pure `resolve(settings, row) -> AgentProfile` that covers validation, ranges, the keyed-provider allowlist, and "empty row equals env".
2. `model_for_agent(name, profile)` in `tests/test_llm_factory.py`. Assert the spec passed to a stub instead of building real clients; keep `openai:gpt-5.4-mini` as the test default.
3. `ChatSession(model_factory=recorder)` (`runtime.py:125`): assert triage, supervisor, scheduling **and** a lazy `_agent('intake')` all received the same profile (B).
4. A `dump_state`/`load_state` round trip with an old blob that has no `agent_profile`, giving `None` and then the env baseline (B).
5. `SessionStore(make_session=...)`: a profile change after create does not alter a restored session (B), or does after a simulated restart (A).
6. Pure voice functions: `grace_seconds(text, ms, connector_ms)`, `partial_timeout_seconds(eot_ms)`, and `services.tts._request(..., voice_id)` with a fake key. Each builds its request body without calling the network.
7. API: legacy token gets 403, operator gets 403, cross-clinic gets 404, admin GET returns no secret-shaped keys, and a stale `revision` PUT gets 409.
8. A, startup: a stored spec whose provider key is missing makes `check_startup` fail in production.

## Where things live

- Config and checks: `backend/app/core/config.py`, `backend/app/core/checks.py`, `backend/app/main.py` (`check_startup`, `lifespan`)
- Models: `backend/app/agent/llm/factory.py`, `openai_model.py`, `anthropic_model.py`
- Sessions: `backend/app/agent/runtime.py`, `session_store.py`, `persistence.py`, `state.py:272`
- Greeting: `backend/app/agent/prompts.py:11`, `voice/outbound.py:54`
- Voice: `backend/app/voice/receiver.py`, `bridge.py`, `stt.py`, `speaker.py`, `rooms.py`, `phone.py`; `backend/app/services/tts.py`; `backend/app/api/routes/chat.py`, `tts.py`
- Auth and DB: `backend/app/workflows/auth.py`, `workflows/cli.py`, `api/routes/staff.py`, `db/database.py`, `db/backend.py`
- Frontend: `frontend/src/app/api/[...path]/route.ts`, `components/WorkspaceHeader.tsx`, `components/StaffQueue.tsx`, `components/WorkflowWorkbench.tsx`, `lib/staffApi.ts`

## Gotchas

- **Why hot-mutating `settings` fails.** A live call reads grace per utterance, filler per turn, end-of-turn on every STT reconnect, and idle on every tick. Registered agents are built lazily. A save mid-call would therefore mix configs within one session. So A applies only at boot, and B freezes per session.
- **`settings` is imported by name** in about 30 modules. Rebinding it does nothing; only in-place `setattr` reaches them. That is why A mutates once at boot and B passes values explicitly.
- **Idle timeout is read in two places:** `rooms.py:59` sets the LiveKit `empty_timeout` and `receiver.py:116` runs our idle loop. Both must get the configured value.
- **Cache eviction re-creates the `ChatSession`.** `get_session` runs per turn, so in B the voice profile must come from persisted state, not from module state.
- **Greeting reach:**
  - In scope: the browser and inbound-phone greeting (`chat.greet`).
  - Separate: the outbound greeting (`outbound.greeting`) is a pre-verification script. Leave it out, or treat it as its own field.
  - The supervisor prompt assumes the caller "already heard the greeting" (`prompts.py:60`). Changing the wording is fine; dropping the greeting is not.
  - The filler *text* (`FILLERS`) is a constant. Only the on/off switch is a setting.
- **Single process per business:** `worker_count() > 1` refuses to start (`main.py:24`), so a process-local overlay (A) cannot drift between workers.
- **Session id is a bearer token.** Never log it, and never put it in admin responses.

Of the two, A is the smaller diff. B is the one that actually gives "future sessions get the new config, existing sessions stay predictable" without a restart.
