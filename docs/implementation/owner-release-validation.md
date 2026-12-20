# Owner release validation

Application source: `70d537963403f12c5c34949ba4b6a2b236fbb8b4`, based on main
`e4cf896999d5dee0f7d5f71bee88271ec217d9c3`. Validation tooling adds
`f6a35d6d9a4b2b7c3553178eb5d64b77fec0b325`, which preserves full container
rehearsal reports. Later documentation commits do not change the application.

The [evidence manifest](owner-release-evidence/manifest.json) records source trees,
image IDs and output hashes. Text files contain command output with source references.
Trailing whitespace is normalized. Personal filesystem paths and generated temporary-directory
prefixes are removed if present. All checks used synthetic records.
No live model, EHR, voice or delivery acceptance is claimed.

## Results

These are local results. Hosted GitHub Actions did not execute: the initial
[PR #22 run](https://github.com/deadpanther/open-front-desk-dev/actions/runs/43538188755)
at `282294e` failed before any job step because GitHub reported recent payment
failures or a spending limit. The API annotation is captured in
[hosted CI evidence](owner-release-evidence/hosted-ci.json). Hosted CI is not green;
the account owner must restore Actions availability before the checks can run.

| Check | Command and working directory | Result | Evidence |
|---|---|---|---|
| Full backend discovery, including the connector SDK and offline eval schemas | `uv run --locked pytest -q` in `backend/` | 1,461 passed, 28 skipped | [Output](owner-release-evidence/backend.txt) |
| Disposable PostgreSQL contracts | `uv run --locked --project backend python scripts/check_postgres.py --contracts-only` at root | 25 passed | [Output](owner-release-evidence/postgres.txt) |
| Frontend behavior | `npm test` in `frontend/` | 141 passed | [Output](owner-release-evidence/frontend-tests.txt) |
| Frontend lint | `npm run lint` in `frontend/` | Passed | [Output](owner-release-evidence/frontend-lint.txt) |
| Frontend production build | `npm run build` in `frontend/` | Passed | [Output](owner-release-evidence/frontend-build.txt) |
| Backend lint | `uv run --locked ruff check .` in `backend/` | Passed | [Output](owner-release-evidence/backend-lint.txt) |
| Offline eval schemas, separately as in CI | `uv run --locked pytest -q evals` in `backend/` | 5 passed; also included in full discovery | [Output](owner-release-evidence/offline-evals.txt) |
| Script behavior | `python3 -m unittest discover -s scripts/tests -q` at root | 26 passed | [Output](owner-release-evidence/scripts.txt) |
| Locked Python runtime dependency audit | `python3 scripts/audit_python.py` at root | 85 runtime requirements audited; no known advisories reported | [Output](owner-release-evidence/python-audit.txt) |
| Frontend dependency audit | `npm audit --audit-level=moderate` in `frontend/` | No known vulnerabilities reported | [Output](owner-release-evidence/npm-audit.txt) |
| Standalone connector SDK install | `uv run --locked python connector_sdk/verify_install.py` in `backend/` | Imports and conforms without the application | [Output](owner-release-evidence/sdk-install.txt) |
| Linux owner rehearsal | `python3 scripts/check_pilot_container.py --suite owner --report REPORT.json` at root | 7 gates passed | [Complete report](owner-release-evidence/linux-owner.json) |
| Linux pilot rehearsal | `python3 scripts/check_pilot_container.py --suite pilot --report REPORT.json` at root | 11 gates passed | [Complete report](owner-release-evidence/linux-pilot.json) |
| Production container smoke | `python3 scripts/smoke_containers.py` at root | Passed | [Command output](owner-release-evidence/container-smoke.txt) |
| Routed mobile layout | `frontend/tests/ownerWorkspace.browser.mjs` | Five pages at viewport/content width 390px | [Geometry](owner-release-evidence/browser-390.json) |
| Release files and secret scans | `scripts/check_release.py`; Gitleaks branch-history and staged-source export scans | Passed | [Output](owner-release-evidence/security.txt) |
| Restored local services | Loopback readiness/HTTP checks | Backend, frontend and LiveKit returned 200; backend demo mode confirmed | [Snapshot](owner-release-evidence/local-runtime.json) |

The skipped backend cases require an explicit disposable PostgreSQL or other opt-in
test configuration. The separate PostgreSQL command above executes its contracts.
The script output includes an expected negative test for refusing an existing stack file;
the unittest result and exit status establish the outcome.

The Linux backend image was rebuilt from the application snapshot for `linux/amd64`.
Its revision label is in the manifest. The frontend image and routed layout check use
the frontend from `d491b34`; the frontend tree is unchanged in the application snapshot.
Container smoke prints one aggregate success line after its assertions; the rehearsal
JSON files preserve individual gate results, isolation checks and cleanup results.

## Independent review and dispositions

Claude Opus 5.5 (`claude-opus-5-5`) reviewed `d491b34` and returned **VERIFIED** for
backend correctness, security and recovery, with no proven blocker. The reviewer ran
the full backend discovery and owner-focused tests. The parent ran frontend and browser
checks; those were not independently rerun by the reviewer.

| Review flag | Disposition |
|---|---|
| Booking decoded a provider's whole appointment history inside a writer transaction | Fixed in `70d5379`: bound occupancy to possible conflicts, include both appointments' buffers and the duration beyond a narrow search window, and index provider/end time. Five added boundary cases cover spanning appointments and exact buffer contact. |
| No real PostgreSQL application-store preview test | Fixed in `70d5379`: the HTTP preview runs with all external entry points forbidden, compares every existing application table and the local SQLite source before/after, and verifies the draft was not saved. Included in the 25 PostgreSQL contracts. |
| Provider observation wrapper suppresses the SDK exception chain | Retained to keep provider request data out of ordinary tracebacks. Fixed safe diagnostic categories remain available. Documented in [owner operations](../owner-workspace.md#read-diagnostics-honestly). |
| Each overview poll writes a callback-read audit event | Retained for access accountability. The guide documents about 2,880 events per day per continuously open tab and the need for a private retention/storage policy. |
| Earlier test totals and one-line container evidence were insufficiently tied to the final source | Superseded by this record, source references and complete rehearsal reports. The 1,435-test command at `d491b34` omitted 21 SDK tests; the earlier 1,434 count also preceded the lifecycle regression. Full discovery here includes the SDK and five new booking cases. |
| Some decision rows recorded earlier work together or cited code instead of output | Log timestamps record checkpoints, not precise action times. The final verification row points here. Historical Aside viewport and orphan-cleanup observations remain transcript evidence; the committed geometry and real SIGTERM regression provide reproducible checks for the resulting behavior. |
| Secret scan and frontend lint/build had no decision-log entry | Final scan/file results and raw frontend outputs are recorded alongside this document and in the appended decision rows. |
| Consent read-back fix was outside the numbered feature list | Retained as a booking correctness fix with `test_rebound_readback.py`; the implementation report and decision log identify it. |

Post-review application changes were made by the parent and verified with the focused,
full-suite and PostgreSQL checks above. They were not sent through a second independent
review. Earlier decision rows are preserved; subsequent verification rows supersede
their incomplete evidence pointers and provisional results.

## Scope still open

O09 remains partial for an independent multi-service catalog and provider/location
enrollment. Native calendar booking sources, browser OAuth, extra channels, payments,
live provider acceptance and clinical readiness remain separate work. See the
[owner roadmap](../owner-feature-roadmap.md) and [production readiness](../production-readiness.md).
