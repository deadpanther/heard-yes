# Run the owner and staff workspace

The owner release adds operational pages around the existing front desk. Use synthetic
records for local evaluation. Real-patient deployment gates remain in [production readiness](production-readiness.md).

## Sign in

New owners can start at `/getting-started` for the setup path, prerequisites and first-admin
help. The shared sidebar separates daily work from business management. Use **Try caller view**
to open a new caller conversation after saving setup.

Open `/overview` with an operational staff credential. Personal admins also have business
setup, team access, local booking rules and diagnostics. Credentials stay in page memory;
moving between staff workspaces signs out the page you leave. No credential is put in a URL.

The operator enrolls the first personal admin using the existing CLI:

```sh
cd backend
uv run --locked python -m app.workflows.cli add-user --id your-admin --role admin
```

Use the correct clinic/business argument for a non-default installation. Store the resulting
credential securely. Shared operator access does not grant personal-admin controls. The
operator CLI remains the recovery path if access is lost.

## Choose a workspace

| Page | Purpose | Access |
|---|---|---|
| `/overview` | Callback totals, review backlog and failed/uncertain operation previews | Operational staff |
| `/staff` | Private history search, paging, acceptance, handover and resolution | Operational staff |
| `/workbench` | Exact revisions, approvals, receipts and role-appropriate reconciliation | Existing workflow permissions |
| `/team` | Enroll, revoke or rotate individual local staff access | Active personal admin |
| `/booking` | Current provider duration/buffers, windows and date exceptions | Active personal admin; local SQLite source |
| `/diagnostics` | Configuration evidence and recent model-provider outcomes | Active personal admin |
| `/admin` | Guided public facts/conversation setup, scripted preview, history and restore | Active personal admin |

## Follow up without losing ownership

The overview shows full counts of supported work for this business and at most five attention
items per section. An unavailable section has no fabricated zero count. Its timestamp is the
time it was checked, not a guarantee of continuous availability. Callback search covers history;
its text stays in the POST body rather than URLs or ordinary request logs.

An overview item opens the relevant callback or workflow after sign-in. Assignment asks the
recipient to take the work; it does not claim that they accepted it. A stale mutation returns a
conflict and must be reviewed against the new revision. See [operations](operations.md).

An uncertain external operation must be verified before reconciliation. The overview provides
no generic resend button. Workbench permissions and evidence requirements still apply.

## Manage staff access

Team administration shows active/revoked membership and recent access history, scoped to the
current business. Enrollment and local token rotation display the new credential once, masked
until explicitly revealed. Save it and share it directly through an appropriate secure channel;
the application sends no invitation email. Dismissal or sign-out clears the issued value.

Revocation stops subsequent access. Local token rotation invalidates the previous token.
OIDC credentials remain managed by their identity provider. The admin API protects the last
active personal admin; privileged operator recovery remains available through the CLI.

## Change bookable time

For the local source, choose an existing provider, edit duration, buffers and weekly windows,
then add closed days, special hours or time off as needed. Save the displayed revision.
Actual availability and final book/reschedule checks use the policy. Existing appointments keep
their stored times. A conflict or uncertain save preserves the draft and requires loading/reviewing
the latest revision before another save.

This source supports one service/duration per provider, not an independent multi-service catalog.
Windows use the runtime clinic clock, without per-provider timezone conversion or overnight rules.
Public opening-hours text is descriptive and separate. FHIR settings remain read-only here:
manage vendor schedules in their authoritative system.

## Preview or restore conversation settings

In guided Business setup, go to Review and run the scripted draft preview before saving.
It exercises public facts, a seeded opening and staff handoff against disposable records.
It does not publish the draft, use the configured EHR, call a live model or verify real voice/delivery.
Missing public facts produce an action to fix them rather than a fabricated passing result.

History lets an admin compare a saved revision and confirm a restore. Restoration creates a new
revision; it does not edit history or replace existing session snapshots. Connection restrictions
remain checked against current host policy before dispatch, including for older conversations.

## Read diagnostics honestly

Settings present is configuration evidence only. The model observation list contains at most
100 saved normal and structured call outcomes for the business, retained across restarts. No observation
means unknown. A past success does not establish current credit, availability or delivery.
Voice and connector checks here are configuration-only; loading the page never probes a vendor.

Provider adapters suppress the original SDK exception chain to keep request bodies, prompts,
URLs and credentials out of tracebacks. Use the fixed outcome categories in diagnostics;
provider traceback details are unavailable in application logs.

The overview refreshes when staff sign in or select **Refresh overview**. Each load audits the
callback read. Use the displayed check times to tell when the counts were last fetched.

## Reproduce the synthetic acceptance journey

From the repository root:

```sh
uv run --locked --project backend python scripts/rehearse_pilot.py --suite owner
```

The launcher removes inherited credentials, uses an empty temporary directory, drives the real
HTTP/services/source paths, prints a non-sensitive report and deletes its database afterwards.
It covers enrollment, separate handover acceptance, credential lifecycle, source-enforced booking
rules, scripted preview/immutable restore, unknown diagnostic availability and injected crash recovery.
It is backend/HTTP evidence; browser layout and live providers require their own checks.

### Check the actual routed pages

Start a separate disposable backend from the repository root:

```sh
uv run --locked --project backend python scripts/serve_owner_preview.py
```

It binds only to loopback on port 18003, starts from empty environment settings, uses
temporary synthetic records, and writes generated access to the private ignored
`dist/owner-preview-access.json`. It refuses to overwrite an existing access file and
removes its file/database on ordinary shutdown. It never loads your `backend/.env`.

Point a local frontend at that backend in another terminal:

```sh
cd frontend
BACKEND_URL=http://127.0.0.1:18003 npm run dev
```

Install Playwright and its Chromium runtime in a disposable tools directory, then run
the routed browser check from the repository root:

```sh
node frontend/tests/ownerWorkspace.browser.mjs /path/to/tools/node_modules dist/owner-preview-access.json http://127.0.0.1:3000 dist/owner-layout
```

The check refuses non-loopback targets and access files without the synthetic-fixture marker.
It signs in to the five owner pages, runs a scripted draft preview and checks actual 390px
layout. Screenshots and geometry evidence stay in the ignored output directory; credentials
are not printed. This optional check needs the real local frontend and backend, not mock fetches.
Stop the preview backend and restart the frontend with its normal `BACKEND_URL` afterwards.

Recorded source references, check results and review dispositions are in
[owner release validation](implementation/owner-release-validation.md).
