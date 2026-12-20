# Release and production readiness

The repository supports local development and an operator-controlled HTTPS deployment. Public source availability and safe use with real patient data are separate release decisions.

See the source-referenced [owner release validation](implementation/owner-release-validation.md)
and [contributor preview validation](implementation/contributor-preview.md). The earlier
[release preparation record](release-validation.md) describes its historical source snapshot,
not proof that a later revision passed hosted CI.

## Checks you can reproduce

| Area | Evidence |
|---|---|
| Identity, consent, scheduling, triage, persistence, voice, EHR behavior, and connector SDK | `cd backend && uv run pytest -q` |
| Backend style and invalid code | `cd backend && uv run ruff check .` |
| Frontend API boundaries, proxy behavior, staff access, types, and build | `cd frontend && npm test && npm run lint && npm run build` |
| Private artifacts and release file selection | `python3 scripts/check_release.py` and `python3 -m unittest discover -s scripts/tests` |
| Guide navigation and local file/heading links | `python3 scripts/check_docs.py` |
| Fresh keyless caller setup and verified booking/cancellation | `python3 scripts/dev.py --smoke --frontend-port 3100 --backend-port 8100` |
| Local unprivileged Linux quickstart and script lifecycle cases | `python3 scripts/check_quickstart_container.py` with a local Unix-socket Docker context |
| Secrets in Git history | `gitleaks git --redact=100 --log-opts=--all` |
| Container startup, gateway auth, private application ports, rate limits, and staff API | `python3 scripts/smoke_containers.py` after building both images |
| Known package advisories | `npm audit` in `frontend/`; `python3 scripts/audit_python.py` from the repository root |

CI repeats the offline and container checks. Dependency and image scans report known advisories, not proof that all security defects are absent. Review CI on the exact revision you publish.

## Before a public release

1. Run the checks above and review the changes.
2. Scan both Git history and the source archive. Resolve every finding. The narrow Gitleaks exception identifies an offline test fixture in the original commit.
3. Rotate any credential previously shared in a transcript, log, or private issue. A clean repository scan does not verify rotation.
4. Review ownership and third-party license obligations. The project uses MIT; third-party services and packages retain their terms.
5. Enable GitHub private vulnerability reporting and branch protection for the required checks.
6. Publish the reviewed revision or the clean source export. Do not upload the workspace, local databases, recordings, or raw evaluation runs.

See [public release procedure](release.md).

## Before real patient use

The following work remains deployment-specific:

- Strong patient authentication and authorization. A name and date of birth match and a session bearer token are insufficient as the only controls.
- Enrolled individual staff identities, reviewed role membership, and a retention policy for tasks, clinical snapshots, and access audits. Personal tokens and OIDC membership are implemented. The legacy shared token records only an operator identity.
- Configure and validate staff notifications, delivery acknowledgement, and a fallback process. Generic alerts and reminders are implemented but disabled by default. In-memory tickets from database failures still require independent operator monitoring. See [operations](operations.md).
- Real clinic facts, scheduling rules, emergency handling, and legal and clinical review of the intended workflow.
- Provider contracts, data handling and regional controls, and applicable agreements for every processor receiving patient information.
- Vendor sandbox tests of FHIR search support, authorization scopes, slot conflicts, cancellation, and rescheduling recovery. Offline FHIR tests do not certify a vendor integration.
- Live conversation evaluation with the configured models. No current live success rate is claimed.
- Voice testing through the actual LiveKit, speech, browser, microphone, and network configuration. No current production latency claim is made.
- Operator-owned monitoring, spending limits, encrypted backups, restoration drills, and an incident response process.
- Clinical acceptance of any enabled medication reconciliation workflow. Source-bound review does not provide prescribing, medication-safety screening, or a complete chart. See the [workbench guide](medication-workbench.md).

Each business runs one active backend worker. Session caches and live voice receivers remain
process-local; production rate budgets are durable and a store ownership claim refuses a second
runtime. [Multi-business deployment](multi-business.md) routes separate processes and storage per
business. Same-business multi-worker routing and automatic failover are not implemented. Stop old
runtimes before upgrades and follow the documented claim recovery procedure after crashes.

The [synthetic pilot rehearsal](pilot-rehearsal.md), [public connector SDK](../backend/connector_sdk/README.md)
and [Google setup diagnostics](google-calendar-onboarding.md) provide reproducible development evidence.
They do not close the live-provider, real-patient authentication or staffed-pilot gates above.
