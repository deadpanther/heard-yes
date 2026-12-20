# Set up the operator, admin and caller interfaces

Use this guide for a persistent local installation with owner and staff access.
The separate [one-command quickstart](quickstart.md) is a disposable caller demo; it does
not enroll an admin in your normal database.

Use `feat/obsidian-workspace` or a later revision containing these changes. The UI branch
builds on the owner release and contributor preview in PRs #22 and #23, which are unmerged.

## Prepare a fresh checkout

If this checkout's servers already run, skip dependency installation and startup below.
Reinstalling dependencies updates shared environments and can disrupt running servers.

Install Python 3.12+, uv and Node.js 22.18+, then run from the repository root:

```sh
uv sync --locked --project backend
npm ci --prefix frontend
cd backend
test -e .env || cp .env.example .env
```

For a new fictional clinic installation, edit `backend/.env` with these settings:

```dotenv
DEPLOYMENT_MODE=development
BUSINESS_PROFILE=clinic
CLINIC_ID=default
CLINIC_TIMEZONE=America/Los_Angeles
AGENT_MODEL=demo
```

Keep existing clinic, profile and source/database settings for an established installation.
Changing them does not migrate data. A different business type needs an isolated workspace.

Demo replies are scripted. For real AI, configure `AGENT_MODEL=provider:model` and its matching
server-side key using a model your account supports. Review existing per-role overrides.
Provider keys, SMTP/Twilio settings and vendor credentials belong on the server, not in public
business knowledge or frontend variables. Voice additionally needs LiveKit, Deepgram and
optionally Cartesia; see [deployment](deployment.md) and [the runbook](runbook.md).

## Start the persistent application

In the backend terminal:

```sh
uv run --locked uvicorn app.main:app --host 127.0.0.1 --port 8002 --workers 1 --no-access-log
```

In a second terminal, from the repository root:

```sh
cd frontend
BACKEND_URL=http://127.0.0.1:8002 npm run dev -- --hostname 127.0.0.1 --port 3000
```

Confirm `http://127.0.0.1:8002/ready` returns 200 before provisioning access. Start the
backend successfully once so it initializes and binds its configured storage.
The UI is at `http://127.0.0.1:3000`.

The existing development services may have process-only Demo overrides. To activate real
models, stop that backend through its terminal/process supervisor and restart with the
normal command above, without those overrides. Saving a real model in the UI cannot remove
a host-forced Demo mode. Do not start a second worker over the same business store.

## Create the first personal admin

There is no default admin password or public admin registration. In a third terminal:

```sh
cd backend
uv run --locked python -m app.workflows.cli add-user --id owner-admin --role admin
```

Use the same settings/database as the running backend. The CLI takes its default clinic
from `CLINIC_ID`. A custom global `--clinic` argument goes before `add-user` and must match
the runtime. With PostgreSQL, run against the configured application store rather than
pointing the CLI at the local EHR file.

The command prints a personal bearer token once. Store it privately. Do not paste it into
chat, issues, URLs or screenshots. If the identity already exists, use its credential or
intentionally rotate it through the operator recovery procedure; rotation invalidates the old token.
A shared `STAFF_API_TOKEN`, gateway password or model-provider key does not grant personal-admin access.

For a deployed container, provision inside that runtime after successful startup:

```sh
docker compose --env-file .env.production -f compose.production.yml exec backend python -m app.workflows.cli add-user --id owner-admin --role admin
```

Use the matching Compose overlays for your deployment. Internet-facing deployment requires
the separate [HTTPS deployment procedure](deployment.md); development commands are loopback-only.

## Configure the business in the admin UI

Start at `/getting-started` for an in-app walkthrough of access, setup and daily-work pages.
The sidebar groups daily work separately from business management. The caller footer links
back to this workspace entry point.

1. Open `http://127.0.0.1:3000/admin`. Enter the personal token in **Admin credential**.
   Select **Continue to business setup**.
2. In **Business details**, enter the business name, public contacts, address, opening-hours
   description and published services. Select another type only when planning a separate workspace.
3. In **Use case & knowledge**, choose the primary purpose and enter public FAQs.
4. In **Voice & AI**, set the welcome and conversation style. Use advanced settings for
   model routing and voice parameters after the operator supplies the corresponding services.
5. In **Connections**, inspect server configuration, permissions and destinations. Enable
   only the intended connections. Configuration present is not proof of credit or delivery;
   credentials and OAuth enrollment remain operator-managed.
6. In **Review & publish**, run the scripted synthetic preview, inspect its results, then
   select **Save setup**. This publishes settings for new conversations, not a public software release.
7. Open `/booking` as a personal admin. Select an existing provider and save duration,
   buffers, weekly windows and date exceptions. These control actual local SQLite availability.
   Public opening-hours text and service descriptions alone do not change bookable time.
   FHIR schedules remain vendor-managed.
8. Open `/team` to enroll individual staff, normally with the `operator` role for front-desk
   work. Store/share each one-time credential securely. No invitation email is sent.
9. Open `/diagnostics` to inspect configuration evidence and worker-local model observations.
   Unknown is expected when no live call has been observed. It is not a green health guarantee.

Switching staff workspaces clears the page's credential. Sign in again on the next page;
save or explicitly discard dirty drafts when prompted. Existing conversations retain their
captured settings. Start a new one to test a newly saved setup.

## Use the caller and staff UI

Select **Open saved client**, or open `/client` or `/` for a new caller conversation.
For the fictional clinic, ask for Doctor Okafor, choose an offered time, provide the fictional
Maria Gonzalez identity and review the named read-back. Only a later **Yes** authorizes booking.
Verify the receipt, then request cancellation by appointment ID and confirm separately.

Staff sign in to `/overview` for attention items, `/staff` for callback search/acceptance/handover,
and `/workbench` for authorized request review and recovery. An assigned callback still needs
recipient acceptance. Verify an uncertain external operation before reconciliation or another send.

For a disposable owner/staff UI exercise, follow the separate [owner-preview instructions](owner-workspace.md#check-the-actual-routed-pages).
Real-provider, voice, vendor EHR and real-patient acceptance remain in [production readiness](production-readiness.md).
