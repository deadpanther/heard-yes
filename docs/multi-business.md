# Several businesses on one host

The stack generator puts several businesses behind one HTTPS gateway. Each business has its own
backend process, frontend build, private networks, storage volume, environment file, and staff
credentials. Exact hostnames select the business. Paths and tenant headers do not select one.

The runtime continues to serve exactly one business. This lets different business profiles run together
without changing global settings while requests or live calls are in progress. It scales across
businesses; multiple active runtimes for the same business remain unsupported.

## Generate and review

1. Copy [the example manifest](../deploy/businesses.example.json) to a private directory. Set each
   business's unique `id`, exact DNS `domain`, `profile` (`clinic`, `salon`, `restaurant`, `bar`, `school` or `university`), IANA `timezone`, and
   `backend_env`. Relative environment-file paths resolve from the manifest's directory. The
   generator reads the manifest, never the contents of those secret files.
2. Create a different backend environment file for each business using
   [backend/.env.example](../backend/.env.example). Configure unique staff tokens or separately
   enrolled personal identities. Use distinct provider credentials, LiveKit projects, phone
   numbers, and webhook destinations. Do not share a LiveKit project between businesses: its
   signed events and deterministic room names are not a tenant boundary.
3. Generate into a new private directory:

   ```bash
   python3 scripts/business_stack.py secrets/businesses.json --output dist/businesses
   cp dist/businesses/.env.example dist/businesses/.env
   ```

4. Fill in each business's gateway username and bcrypt password hash in the generated `.env`.
   Generate hashes as described in [deployment](deployment.md). Set its `LIVEKIT_PUBLIC_URL` if
   using voice; this is baked into that frontend's CSP at build time. Never commit populated
   secret files or resolved Compose configuration.
5. Review the generated `compose.json` and `Caddyfile`. Each frontend must point only to its own
   backend, and only the gateway publishes ports. The generator refuses to overwrite an existing
   output directory. Regenerate separately and review changes when modifying the manifest.
6. Point each hostname's DNS to the host, then build and start after review:

   ```bash
   docker compose --env-file dist/businesses/.env -f dist/businesses/compose.json config --quiet
   docker compose --env-file dist/businesses/.env -f dist/businesses/compose.json up -d --build
   ```

The generated files refer to this checkout and the private environment files by absolute path.
Regenerate them on another host rather than distributing resolved configuration. Back up and
restore each business's volume separately. Removing a hostname does not delete its data volume.

## Storage and runtime ownership

The default `storage` is `sqlite`. The generator explicitly clears inherited `DATABASE_URL`
values and assigns a separate SQLite volume to every business. To use an existing private
Postgres database, set `storage` to `postgres` in that business's manifest and supply its generated
`<BUSINESS>_DATABASE_URL` variable in the private `.env`. Provision a separate database and
unprivileged role per business. Startup refuses an application database bound to another
business; it does not migrate, merge or copy existing data.

Production runtimes, and all runtimes using Postgres, claim their application store before starting agents, automation, or calls.
A competing runtime is refused, even if it is in another container. Normal shutdown releases
the claim after pending calls, voice receivers, automation, EHR and integration clients stop.
Startup initializes and migrates the schema, checks source/business binding, and seeds the demo
EHR before acquiring this claim. A refused duplicate can therefore perform startup schema work.
The claim prevents serving and execution overlap; it does not serialize upgrades. Stop the old
runtime before starting a new version.
Cancelled voice and phone operations wait for their synchronous tools and writes to finish.
Receivers that are still joining or closing remain tracked through shutdown. If a provider
operation cannot finish within the container's shutdown grace period, an OS kill leaves the
claim in place for recovery.
If shutdown fails, the claim remains. Claims have no automatic expiry: a paused process must not
be mistaken for a stopped process that can safely be replaced.
Monitor restart counts and readiness: an OOM kill, SIGKILL, or exhausted shutdown grace period
can leave a backend restarting unsuccessfully until its exact claim is recovered.

After a crash, stop **all** runtimes for that business, including any instance on another host.
Inspect and clear its exact claim using the same business environment and mounted storage:

```bash
docker compose --env-file dist/businesses/.env -f dist/businesses/compose.json stop backend-clinic
docker compose --env-file dist/businesses/.env -f dist/businesses/compose.json run --rm --no-deps backend-clinic python -m app.core.runtime_owner status
docker compose --env-file dist/businesses/.env -f dist/businesses/compose.json run --rm --no-deps backend-clinic python -m app.core.runtime_owner recover --owner <OWNER_FROM_STATUS> --confirm-all-runtimes-stopped
docker compose --env-file dist/businesses/.env -f dist/businesses/compose.json up -d backend-clinic
```

The recovery command cannot prove another host has stopped. Its confirmation is an operator
assertion, not a fencing mechanism. Never clear a claim while its runtime may resume. Clearing
uses the exact owner ID; an old recovery command cannot remove a replacement runtime's claim.
Do not clear claims by deleting the database or changing business IDs. Follow the existing
workflow reconciliation process for uncertain provider effects after a crash.

Rate budgets use atomic application-store transactions in production and whenever Postgres is
selected. They survive normal restarts and cover IP, session, webhook and failed-staff-login
limits. Keys are SHA-256 digests scoped to the business; session bearer tokens are not stored
in rate-limit rows. Refilled rows are removed on the next budget check after one minute. At capacity the store refuses new
keys until space frees rather than discarding a spent budget. Store failures return 503 and
never switch to a new in-memory allowance. Development SQLite keeps its in-memory budgets.

## Verification and remaining work

`scripts/smoke_businesses.py` exercises generated routing with synthetic credentials and no backend
provider egress. It defaults to clinic/salon; select another pair with `--profiles restaurant school`
after building `voice-agent-release-restaurant-frontend` and `voice-agent-release-school-frontend`. It checks profile builds, foreign staff
tokens and sessions, tenant-header spoofing, independent budgets, duplicate-runtime refusal,
and a normal restart. TLS issuance and real provider routing require deployment validation.

Same-business active-active operation still needs per-session ownership and fencing, persisted
model history semantics, owner-aware HTTP/WebRTC/SIP routing, shared call capacity and webhook
replay handling, and crash tests around external effects. This increment deliberately retains
the worker-count gate. There is no automatic failover or rolling overlap of a business's
runtimes. Stop the old backend before starting a replacement. The generator is a deployment
tool, not a public tenant-enrollment API or a hosted management console.

Before the first upgrade to claim-aware code, also stop older runtimes: older versions do not
participate in ownership coordination. Development SQLite does not claim the store; never point
a development process at a production volume.
