# Pilot, public SDK and Google onboarding review

Claude Opus 5.5 independently reviewed candidate `d8c6bd4` against `1859af8`. It found no
blocking correctness or security bug. Its own checks passed 95 focused tests, the isolated
host rehearsal, and all 11 gates in an image built from the committed backend source with
networking disabled. It verified that the SDK was installed independently of the application.

The review reproduced three smaller issues. The implementation author addressed each:

- Static conformance accepted host-owned connector IDs that startup correctly refused. The SDK
  now owns the reserved ID set used by both validators. The host checks that new built-ins are
  represented in that contract. Conformance regressions reproduced six false passes before
  the fix and now refuse all eight built-in IDs.
- The rehearsal captured only application message text, missing structured `extra` fields.
  Capture now uses the production JSON formatter, including structured fields, with exception
  values omitted. Regression cases reproduced the missing fields at INFO and WARNING before
  the fix. Documentation explicitly scopes this gate to `app.*`; library logs are not covered.
- The container runner could leave its container alive after a timeout and hid failure details.
  It now names and removes only its own container in `finally`, reports failed rehearsal JSON,
  offers explicit stderr diagnostics, and fails if cleanup cannot be confirmed. Unit checks and
  an actual hanging-container timeout probe verify removal.

These focused corrections were verified by the author, without a second independent review.
The original review confirmed the Google endpoint, refresh locking, expiry, failure hold and
single-attempt mutation behavior; unchanged communication schema; raw-payload consent checks;
pilot isolation and real tool/EHR use; and local-package dependency-audit coverage.

Deployment limits remain:

- The rehearsal uses scripted models, disposable SQLite data and same-process service/cache
  reconstruction. It skips the production lifespan and advances the reminder clock. It does not
  validate strong patient authentication, live models/EHR/voice/delivery, actual process crashes,
  real-patient use or a staffed pilot.
- Google remains a calendar mirror. Refresh credentials are operator-provisioned; browser consent,
  encrypted token storage and live-provider acceptance remain open. A 401 on a duplicate-create
  follow-up read does not invalidate the cached token; later approved attempts may need recovery.
- The SDK is built and installable locally, not published to an index. Plugins remain trusted
  Python code; manifests and conformance are not an OS or network sandbox.
- The pinned backend base targets linux/amd64. Native ARM production images remain unverified.
- One active runtime per business and explicit recovery of crash-held ownership claims remain.
- Hosted CI was not observable through the current GitHub account. Local checks do not establish
  hosted check status or real-provider connectivity.

The review audited the increment's decision rows against the parent transcript, confirming the
test and smoke evidence and the logged corrections. It noted the premature packaging checkpoint
and its later explicit superseding row. It did not rerun the full Postgres, deployment-smoke,
frontend, actionlint or secret scans, and relied on the recorded parent outputs for those.
