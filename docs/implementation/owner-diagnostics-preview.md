# Owner diagnostics and draft preview (O21/O24)

## Usage and data shapes

Grounded in `AgentConfigAdmin`'s five guided steps, `configurationFor(draft)`,
`AgentConfigStore`'s immutable revisions and `ChatSession.__init__`'s existing
model/database/EHR/queue/profile injection. No second configuration editor is needed.

- The Review step submits its **unsaved** `{base_revision, configuration}` to
  `POST /staff/agent-config/preview`. It shows three bounded synthetic scenarios:
  public hours/location, a seeded opening, and a local staff handoff. Each result
  includes a status, safe next action, transcript and executed tool names.
- Preview validates the candidate business and tuning, then checks the current
  revision and active personal-admin membership. It does not require live model
  credentials: this is a scripted test, with a warning when credentials are absent.
- Every preview owns a temporary SQLite database, seeded synthetic records, an
  explicit `SqliteEhr`, a private escalation queue, a candidate `AgentProfile` and
  Demo-only model factory. It never captures or saves a real session, selects the
  configured EHR, dispatches connectors or mutates shared settings. Public-fact
  scripted answers use the real conversation tool's candidate organization data.
- `GET /staff/agent-config/history` pages revision metadata; `GET
  /staff/agent-config/revisions/{revision}` reads a snapshot. Selecting an old
  revision shows a guided field comparison and an explicit restore confirmation.
  `POST /staff/agent-config/restore` accepts `{base_revision, source_revision}`
  and creates a new revision using the normal admin validation/save path. Old
  snapshots and existing sessions remain unchanged. Connection restrictions,
  as with normal saves, affect subsequent dispatches.
- `GET /staff/diagnostics` is active personal-admin only. It returns timestamped
  configuration checks and a bounded process-local model observation list;
  fetching it does not probe providers. No observations after restart means
  **unknown**, not healthy. Credentials present is configuration evidence only.
- Observations contain a fixed provider, operation, timestamp and safe category:
  success, missing settings, rejected credentials, credit/quota exhausted, rate
  limited, unavailable model, timeout/network, unknown failure. Model identifiers
  are hashed internally to distinguish current selections from older calls; raw
  exception text, bodies, URLs, prompts and credentials never enter the store.
  Both normal and structured adapters record observations. Voice and connectors
  report configuration-only evidence, with live behavior explicitly unverified.

## Integration boundary

Backend registers the diagnostics router. Parent integration owns the standalone
diagnostics page/navigation and common frontend proxy allowlist. Mount the
`Diagnostics` component and permit the routes above (GET/POST exactly). The
configuration review panel is integrated here. No shared development server or
real provider is needed for verification.

| Method | Backend path | Request / result |
| --- | --- | --- |
| GET | `/staff/diagnostics` | `DiagnosticsView`: configuration checks, process start/check timestamps, bounded observations |
| POST | `/staff/agent-config/preview` | `{base_revision, configuration}` → `ConfigurationPreview`; no publication |
| GET | `/staff/agent-config/history?before_revision=…&limit=…` | `{revisions, next_before_revision}`; default 20, maximum 50, strictly descending revision cursor |
| GET | `/staff/agent-config/revisions/{revision}` | `{revision, saved_by, saved_at, configuration}` |
| POST | `/staff/agent-config/restore` | `{base_revision, source_revision}` → existing full configuration/setup view with a new revision |

Frontend clients use the same paths under `/api`. Add **only** these method/path
combinations to the parent's common proxy allowlist, including positive revision
selectors. Preserve Authorization, JSON bodies, pagination query parameters and
`no-store`. The backend diagnostics router is already registered in `main.py`;
preview/history/restore extend the existing registered configuration router.
No schema migration or new environment variable is required.

Mount `Diagnostics` in the parent's diagnostics route. It imports its standalone
stylesheet, starts signed out, keeps its credential in memory and exposes
`DiagnosticsHandle.signOut()` through a React 19 `ref`. Its optional
`onSessionChange(boolean)` lets the host show navigation/sign-out state. Call the
handle on workspace navigation. It supplies no `WorkspaceHeader` or route of its
own. The existing admin Review step already mounts `ConfigurationPreviewPanel`
and `ConfigurationHistory`. It submits `configurationFor(draft)` rather than the
saved view. Busy operations disable step/save/restore controls; stale results and
revision conflicts cannot silently publish a candidate.

The diagnostics outcome values are `success`, `missing_settings`,
`rejected_credentials`, `credit_quota_exhausted`, `rate_limited`,
`unavailable_model`, `timeout_network`, and `unknown_failure`. Unrecognized errors
remain unknown; no free-text vendor error is a response field. The store keeps
only provider/operation/category/time and a model hash. Returned observations
include `matches_current_model`; they do not expose even the hash. This match does
not prove that credentials are unchanged. Model SDK failures still raise the
existing `LLMError` handled by agents/triage, but its text and displayed traceback
exclude the provider payload. Consent, verification and read-back code is unchanged.

## Files

Backend implementation:

- `backend/app/agent/provider_observations.py`
- `backend/app/agent/llm/openai_model.py`
- `backend/app/agent/llm/anthropic_model.py`
- `backend/app/agent/configuration.py`
- `backend/app/services/diagnostics.py`
- `backend/app/services/config_preview.py`
- `backend/app/schemas/diagnostics.py`
- `backend/app/schemas/config_preview.py`
- `backend/app/api/routes/diagnostics.py`
- `backend/app/api/routes/agent_config.py`
- `backend/app/main.py` (route registration only)

Frontend implementation:

- `frontend/src/components/Diagnostics.tsx`
- `frontend/src/components/diagnostics.css`
- `frontend/src/lib/diagnosticsApi.ts`
- `frontend/src/components/AgentConfigAdmin.tsx`
- `frontend/src/components/admin/ConfigurationPreview.tsx`
- `frontend/src/components/admin/ConfigurationHistory.tsx`
- `frontend/src/components/admin/configuration-preview.css`
- `frontend/src/lib/agentConfigApi.ts`
- `frontend/src/lib/agentPreviewApi.ts`

Tests and handoff:

- `backend/tests/test_owner_diagnostics_preview.py`
- `frontend/tests/ownerDiagnosticsPreview.test.mjs`
- `frontend/tests/ownerDiagnosticsPreview.browser.mjs`
- `docs/implementation/owner-diagnostics-preview.md`

## Verification

- Full offline backend regression sweep: **1,349 passed, 22 skipped** (external
  FHIR/Postgres fixtures intentionally not selected). Final affected owner/configuration
  regression run: **77 passed**, including a regression ensuring that a successful
  public-information lookup without an actual public answer is not marked passed.
- Frontend suite: **114 passed**. `npm run lint` and `npm run build` passed with
  installed Next 16.4.5; the build includes the existing guided admin page.
- Focused backend Ruff and `git diff --check` passed.
- `git diff --cached --binary | gitleaks stdin --redact --no-banner` found no leaks.
- `node frontend/tests/ownerDiagnosticsPreview.browser.mjs
  /tmp/ofd-team-admin-browser-tools/node_modules` passed using an existing
  disposable Playwright/esbuild installation. The harness bundles the real guided
  setup and standalone diagnostics, scripts only the HTTP boundary, and drives
  draft submission, restore diff/cancel/confirmation, stale revision reload,
  unknown/quota diagnostic evidence, revoked access, credential clearing, late
  response rejection and 390px layout. No server starts; no network request is
  allowed. Next's navigation boundary is replaced by an anchor in this harness;
  final proxy/navigation integration belongs to the parent.
- Backend tests execute real `ChatSession`/conversation/scheduling/queue paths
  against temporary seeded SQLite files, forbid real provider constructors,
  configured FHIR construction, default EHR/model selection, external HTTP and
  connector dispatch, and compare the actual source database dump and settings
  before/after. Both adapter methods are exercised with success, refusal, network,
  credential, credit/quota, rate-limit, model and unknown errors. Secret-containing
  fake bodies/messages/URLs are absent from diagnostics and formatted failures.
- Restores check current membership, business isolation, revoked/forged roles,
  provider validation and stale bases. Tests read old snapshots back unchanged and
  verify an existing `ChatSession` retains its captured revision and welcome.

The backend regression commands run from `backend`:

```sh
env -u FHIR_TEST_BASE_URL -u TEST_POSTGRES_DSN -u TEST_POSTGRES_ADMIN_DSN .venv/bin/pytest -q
.venv/bin/pytest -q tests/test_owner_diagnostics_preview.py tests/test_agent_configuration.py
```

Frontend verification runs `npm test`, `npm run lint`, and `npm run build` from
`frontend`. The standalone diagnostics component is also bundled and exercised by
the browser script even though the parent has not added its page route yet.

## Limits

Synthetic preview is scripted and deterministic, not a model evaluation. It does
not validate live models/credits, voice, connector delivery, vendor EHR integration,
or clinical safety. Preview availability belongs to disposable seeded records,
not the business's actual schedule. Observations are bounded to this worker and
lost on restart; they do not establish continuous availability or billing status.
