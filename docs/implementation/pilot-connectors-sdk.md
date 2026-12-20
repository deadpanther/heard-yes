# Pilot, connector onboarding and public SDK increment

The next milestone prepares a reproducible administrative pilot and easier integrations.
Three implementation workers use separate worktrees. The coordinator owns combined CI,
release verification, integration, the decision trail and main-branch delivery.

## Shared boundaries

- Run only synthetic, provider-free tests. Never read developer secret files, use existing
  databases, send messages, place calls, publish packages or start an external deployment.
- The pilot rehearsal is evidence of synthetic behavior, not acceptance for real patient use.
  Strong patient sign-in, real vendor EHR/voice testing and a staffed pilot remain open gates.
- Google Calendar remains an appointment mirror. This increment adds refresh-token support and
  operator diagnostics; a calendar booking source and browser OAuth consent enrollment are later
  milestones. Operators provision credentials; no credentials are accepted from callers or models.
- Reviewed plugins remain trusted application code. A public SDK does not create an OS sandbox,
  prescribing authority, arbitrary URL execution or an unreviewed MCP installation path.
- No mutation is automatically retried. Preserve exact-revision approval, recorded consent,
  patient/business scope, uncertain outcomes and one active runtime per business.

## Parallel ownership and done predicates

| Slice | Owned files/modules | Done predicate |
|---|---|---|
| Pilot rehearsal | New `backend/app/pilot/`, `backend/tests/test_pilot_rehearsal.py`, `scripts/rehearse_pilot.py`, `docs/pilot-rehearsal.md` | One command creates only disposable synthetic data, drives real application behavior for booking, approved scheduled sandbox reminder and audited callback acknowledgement, proves restart durability and refusal of an unauthorized action, and emits a redacted evidence report. No direct appointment insertion or fake completed-task row may stand in for the journey. |
| Public connector SDK | `backend/connector_sdk/`, internal SDK imports, `hub.py` registration/extension/loader code, example plugin and plugin tests, backend dependency/build metadata, SDK documentation | A separately buildable/installable versioned Python package can implement the example without importing private `app` modules. The backend uses those public types. Unsupported API contracts, reserved capabilities, malformed input/receipt, sandbox delivery claims and missing consent fail before an unsafe action. A contributor can run offline conformance checks. |
| Google onboarding | New Google token/diagnostic modules, `hub.py` Google authentication path, Google settings and safe env examples, focused tests, `docs/google-calendar-onboarding.md` | Operator-provisioned refresh credentials obtain bounded cached access tokens through fixed Google endpoints. Concurrent callers share refresh work. Revoked/failed refresh fails before a write; mutations are never replayed automatically. Default diagnostics report configuration names/status only; explicit read verification uses a fixed provider read endpoint, omits event bodies and does not prove write permission. All provider paths have mocked tests. |

The SDK worker owns registration and extension methods in `IntegrationHub`; Google owns only
its Google auth setup and request path. The coordinator resolves any overlapping imports or
constructor changes while preserving both contracts. Other shared-file needs are reported,
not edited across ownership boundaries.

## Integration and verification

Each worker reports its commit SHA, exact checks, behavior added, remaining limits and any
interface deviations. Workers do not merge to main, push, publish packages or spawn children.
After reviewing their commits, the coordinator integrates all slices, updates CI to run the
new checks, runs appropriate SQLite/Postgres and container checks, refreshes the public source
bundle, and obtains an independent final review. Live-provider evidence remains a separate
operator-owned activity. Existing-data migration and same-business active-active remain open.
