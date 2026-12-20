# Release preparation validation

Validated on 2026-11-08. These checks describe the prepared source tree and synthetic test environment. They do not establish clinical safety or validate a live EHR.

| Check | Result |
|---|---|
| `python3 scripts/check_postgres.py` | 1053 passed, 3 live HAPI tests skipped; includes SQLite regressions and 13 real Postgres contracts |
| `uv run ruff check .` in `backend/` | Passed |
| `npm test` in `frontend/` | 60 passed |
| `npm run lint` and `npm run build` in `frontend/` | Passed |
| `npm audit` with development dependencies included | No known vulnerabilities reported |
| `python3 scripts/audit_python.py` against locked runtime requirements | No known vulnerabilities reported |
| Git history secret scan | No unresolved findings; covers committed history only, with narrow offline JWT and historical negative-authentication fixture exceptions |
| Extracted source archive secret scan | No findings |
| Release file checks and their regression tests | Passed |
| `actionlint .github/workflows/ci.yml` | Passed |
| Backend and frontend Docker builds | Passed |
| Production container smoke test | Passed on linux/amd64 with SQLite and with the optional Postgres application store |

The container smoke test uses the production compose settings with temporary synthetic credentials and an HTTP gateway bound to a random loopback port. It verifies gateway password checks, private application ports, session creation, staff bearer auth, backend readiness, and rate limits that resist forged client IP headers. It also completes medication reconciliation through the public proxy with personal nurse and clinician identities, refuses nurse approval, and checks that operator views omit source evidence. It also verifies personal callback acknowledgement, scheduled sandbox reminder delivery by the running worker, a generic sandbox staff alert, and an opted-out message that is refused before execution. The inbound SMS increment adds a signed callback through the public proxy and verifies that number-level suppression refuses an SMS without contacting a provider. The smoke backend has no internet egress. It forces an upstream failure and checks that gateway error logs omit the session credential. It makes no paid provider calls and removes its temporary containers, networks, and volumes.

The local ARM Debian image cache failed to execute its dynamic loader even in an unmodified base container. Validation used fresh amd64 images without resetting the Docker daemon or changing unrelated images and services. ARM runtime execution was not verified on this host. The Dockerfiles do not force an architecture.

Medication reconciliation tests exercise SQLite and the FHIR HTTP adapter with synthetic resources. They cover saved evidence access after completion, immutable snapshots, reuse of identical evidence, clinical roles, edits that clear approval, permission failures, missing coverage, changed source versions and content, restart, and concurrent workflow edits. Frontend checks execute the reconciliation component with React and validate its API boundaries. No browser interaction or visual comparison was performed for this increment.

The container smoke uses locally provisioned personal staff tokens and the legacy operator token. It does not test a live OIDC issuer. The extracted source archive scan covers the new untracked files; the Git history scan cannot cover them until committed. The source bundle must be regenerated after final edits.

Still unverified: public certificate issuance and DNS, live model behavior, voice-provider quality and latency, vendor EHR integration, operator credential rotation, strong patient authentication, and clinical acceptance of medication reconciliation. A local HAPI integration was exercised in the previous run, but it does not establish a production vendor integration. See [production readiness](production-readiness.md) before patient use and [deployment](deployment.md) for the tested setup.

Re-run the checks on the revision you publish. Future dependency advisories can change audit results.

Postgres verification uses a disposable container and an unprivileged application role. Application records and the local EHR remain separate. Startup refuses to silently abandon existing SQLite application data. No existing records are migrated automatically. Shared session, rate-limit, and voice coordination and multi-business routing remain future phases; one business and one backend worker remain required. See [Postgres setup and limits](postgres.md).
