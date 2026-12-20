# Configure the front desk from the admin view

Open `/admin` to configure the agent, and `/client` to use the client chat and voice view.
The original `/` entry point continues to work.

The panel now follows a [guided business setup](guided-business-setup.md), including
business type planning, public facts, use-case focus and connection controls.

## Provision admin access

Use the existing staff enrollment command on the server:

```bash
cd backend
uv run --locked python -m app.workflows.cli add-user --id your-admin --role admin
```

Store the personal token securely, then enter it in the admin view. An enrolled OIDC
bearer token with a locally assigned admin role also works. The shared operator token
does not grant admin access. There is no public account-creation endpoint.

The page keeps credentials in memory. Sign out before sharing a device; navigating from
the admin page through its workspace links clears that page's sign-in.

## Save settings

1. Sign in at `/admin`.
2. Follow Business details, Use case & knowledge, Voice & AI, Connections, and Review.
3. Select **Save setup**. The page shows the saved revision and recent changes.
4. Open `/client` and start a new conversation to use the settings.

Leave the welcome message empty to use the business profile's standard welcome. Leave
the Deepgram end-of-turn values empty to use provider defaults. Use a voice UUID available
to your configured Cartesia account and an exact model ID supported by your provider.
The welcome message is used in browser conversations and incoming calls. Outgoing calls
keep their code-owned identity-check greeting.

If another admin saved first, your save is refused and your edits remain visible. Select
**Discard edits & reload** to load the latest values before editing again. Failed requests
are never automatically retried.

## What changes and what stays on the server

Saved settings apply to new conversations. Existing conversations retain their captured
settings through cache eviction, voice reconnects and ordinary persistence/reload. A
session that cannot be persisted remains subject to the existing session-write limits.
Legacy conversations without a captured profile use the environment baseline until their
next successful persistence; they do not adopt the current admin revision.

Per-role model overrides and effort are server-managed and visible as read-only routing.
Staff drafting uses server model settings, independently of client conversations.
Speech model/version, transport addresses, credentials, rate limits, business identity,
staff authority, clinical policy, plugins, and confirmation/safety rules are not editable.

Configured-service badges report credential presence only. They do not verify provider
access, credits, voice availability or delivery. Adding or rotating API credentials still
requires server configuration. The admin view does not return them to the browser.

In development, `demo:demo` needs no API key, including in saved configurations and
per-role overrides. Production refuses admin saves and new conversations that select
the demo provider.

The configuration history is append-only through the application API and scoped to the
current business. Database administrators can still change database contents directly.

If a selected provider loses its credential, conversation readiness becomes unavailable.
The admin API remains usable directly, but a load balancer that removes every unready
backend can also block the repair screen. Keep authenticated management access separate
from conversation-readiness routing, or restore the provider credential on the server
before using the UI. Do not weaken public readiness checks to regain admin access.

## Run locally on separate ports

If port 8000 is occupied, run the backend on 8100:

```bash
cd backend
uv run --locked uvicorn app.main:app --host 127.0.0.1 --port 8100
```

In another terminal:

```bash
cd frontend
BACKEND_URL=http://127.0.0.1:8100 npm run dev
```

Open `http://localhost:3000/admin` and `http://localhost:3000/client`. Voice also needs the
configured LiveKit and speech services; see the [voice runbook](runbook.md).

Use one business per process and match the frontend's `NEXT_PUBLIC_BUSINESS_PROFILE` to
the backend's `BUSINESS_PROFILE`. A production gateway still needs its existing access
controls. This feature does not make a deployment public or replace staff authentication.

## Upgrade and rollback

Startup adds the configuration table without changing existing revisions or model choices.
With no saved revision, new conversations use the server defaults. Back up the app database
before upgrades. Drain active calls before rolling back to code that predates captured
settings; that code ignores admin configuration and uses its environment settings.
Captured model routing also fixes the role list for a conversation. After an upgrade
adds an agent role, start a new conversation to use it; old conversations do not silently
adopt a new model route.
