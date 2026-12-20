# Deploy on a server

This guide deploys one backend process, the frontend, and a Caddy HTTPS gateway. Chat access requires a password. The staff API requires its own bearer token. Use synthetic data until you have met the patient-use requirements in [production readiness](production-readiness.md).

For several businesses on one host, use the [isolated hostname-routed stack](multi-business.md).

## Prepare the host

Install Docker Engine and the Compose plugin. Point a hostname you control at the host. Allow inbound TCP ports 80 and 443, and optionally UDP 443 for HTTP/3. Do not publish backend port 8000 or frontend port 3000.

The currently pinned backend base image targets `linux/amd64`. ARM hosts need working amd64
emulation and explicit platform selection when building or running it. Native ARM production
images have not been verified.

Copy this repository onto the server. Use a dedicated account and restrict access to the checkout and Docker socket.

## Configure secrets

From the repository root:

```bash
cp backend/.env.example backend/.env
cp .env.production.example .env.production
chmod 600 backend/.env .env.production
```

Set the model provider key in `backend/.env`. Choose `AGENT_MODEL` and any per-agent overrides that your account supports. Set `STAFF_API_TOKEN` to a generated value if you need the staff queue:

```bash
openssl rand -hex 32
```

Generate a password hash interactively:

```bash
docker run --rm -it caddy:2-alpine caddy hash-password
```

Set these values in `.env.production`:

- `APP_DOMAIN`: your public hostname, without a scheme.
- `APP_USERNAME`: the username for the gateway login.
- `APP_PASSWORD_HASH`: the generated bcrypt hash, enclosed in single quotes to preserve dollar signs.
- `CLINIC_TIMEZONE`: the clinic's IANA time zone.

The root environment file configures Compose. The backend environment file holds provider secrets. Both stay out of Git and images. Do not print resolved Compose configuration in public logs because it contains runtime credentials.

For FHIR, follow [EHR configuration](ehr-integration.md) and use a dedicated database volume for that EHR source. Mount the SMART private key read-only through an operator-owned compose override at the path in `FHIR_PRIVATE_KEY_PATH`. Production mode requires HTTPS, SMART credentials, and your own appointment identifier URI.

## Build and start

Use the production file on its own. Do not combine it with the development compose file.

```bash
docker compose --env-file .env.production -f compose.production.yml up -d --build
```

Startup rejects debug mode, missing model keys, missing clinic time zone, disabled paid-endpoint rate limits, and insecure production FHIR configuration. Caddy obtains a certificate for your hostname. Open `https://YOUR_HOSTNAME` and sign in.

Only the gateway publishes ports. The frontend accepts client IP headers only from this isolated gateway configuration. Caddy overwrites incoming `X-Forwarded-For`; the frontend forwards a validated single address to the private backend. Do not enable `TRUST_PROXY_HEADERS` if callers can reach the frontend directly. Adding another load balancer or CDN requires a separate trusted-proxy design.

The gateway password protects the UI and chat APIs. `/api/staff/*` bypasses Basic authentication so it can use staff bearer credentials. Staff open `/staff` or `/workbench` and enter a personal token or an enrolled OIDC credential. Keep credentials separate from the gateway password. The legacy shared token remains an operator identity. Provision personal identities through `python -m app.workflows.cli` in the backend runtime.

Automatic callback alerts and reminder delivery stay off until explicitly enabled. Configure and test the worker, staff destination policy, and channel preferences using the [operations guide](operations.md).

## Check the deployment

```bash
docker compose --env-file .env.production -f compose.production.yml ps
docker compose --env-file .env.production -f compose.production.yml exec -T backend python -c \
  "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8000/ready').status)"
```

`/health` is process liveness. `/ready` checks local database writes and configured model keys, not live provider quota or remote EHR reachability. Expect `200` from readiness. An unconfigured voice service does not prevent text chat.

Verify these behaviors with synthetic data:

1. Unauthenticated chat requests return `401`.
2. Text chat can find and book a fictional appointment after a read-back and confirmation.
3. Staff API requests fail without the staff token.
4. A backend restart preserves the conversation and appointment.
5. Your model and speech accounts have the expected spending limits.

The production file uses read-only application filesystems, temporary writable caches, dropped application capabilities, restart policies, and bounded Docker logs. Logs intentionally omit HTTP access paths containing session tokens. Production exception logs retain exception types and stack locations without exception values or source lines. Speech provider error bodies are not logged.

## Add voice

Use a production LiveKit server with TLS, valid credentials, reachable media ports, and TURN as required by your network. Set `LIVEKIT_URL`, `LIVEKIT_PUBLIC_URL`, the LiveKit keys, and `DEEPGRAM_API_KEY` in `backend/.env`. Set the same public `wss://` URL in `.env.production` before building the frontend. Rebuild after changing that URL because it is part of the browser's content security policy.

Local `devkey` credentials and the loopback LiveKit configuration are for development only. Test microphone permissions, interruption, reconnects, and time to first audio from the actual client network before using voice operationally. Voice turns share the text session's message budget.

## Back up and restore

Stop writers before making a raw SQLite volume backup. Do not delete the volume with `down --volumes` during normal operations.

```bash
docker compose --env-file .env.production -f compose.production.yml stop frontend backend
docker compose --env-file .env.production -f compose.production.yml run --rm --no-deps \
  -T --entrypoint python backend -c \
  "import sys; from pathlib import Path; sys.stdout.buffer.write(Path('/app/data/ehr.db').read_bytes())" \
  > ehr-backup.sqlite3
docker compose --env-file .env.production -f compose.production.yml start backend frontend
```

The backup contains sensitive records and conversation data. Encrypt it and store it outside the checkout with restricted access. If backup fails, restart the stopped services before leaving the host.

To restore, stop the same writers and copy the backup into the backend volume as `/app/data/ehr.db`. Preserve ownership for container UID 10001, then start the services and check readiness. Test restoration with synthetic data before relying on it. Restoring an older FHIR app database also requires reconciling its appointment number counter against the EHR before accepting new bookings.

## Upgrade

Back up first. Review changes to configuration and database behavior, then rebuild the production stack with your selected revision. Migrations run at startup. A code rollback may require a compatible database backup; do not assume every schema change is reversible.

Stop the old backend before starting its replacement, including when first upgrading from a version
without runtime claims. Production claims prevent a second runtime from serving the same store.
They are released after a normal shutdown. After a crash or failed shutdown, stop every runtime
using that store and inspect the claim before explicitly recovering it:

```bash
docker compose --env-file .env.production -f compose.production.yml stop backend
docker compose --env-file .env.production -f compose.production.yml run --rm --no-deps backend python -m app.core.runtime_owner status
docker compose --env-file .env.production -f compose.production.yml run --rm --no-deps backend python -m app.core.runtime_owner recover --owner <OWNER_FROM_STATUS> --confirm-all-runtimes-stopped
docker compose --env-file .env.production -f compose.production.yml up -d backend
```

Include `-f compose.postgres.yml` in each command when using that overlay. The confirmation cannot
stop an old runtime on another host. Claims never expire automatically; see the
[ownership and recovery limits](multi-business.md#storage-and-runtime-ownership). Production rate
budgets also persist across restarts. Recovering ownership does not reset budgets or reconcile
uncertain provider effects.

## Reproduce the container check

From a clean checkout with Docker running:

```bash
docker build -t voice-agent-release-backend ./backend
docker build -t voice-agent-release-frontend ./frontend
python3 scripts/smoke_containers.py
```

The smoke check uses isolated containers, temporary credentials, and synthetic records. It checks gateway protection, private app ports, session creation, staff authorization, readiness, and rejection of client IP spoofing. It removes only its own temporary resources. It does not make paid model calls, obtain a public TLS certificate, or test a live EHR.
