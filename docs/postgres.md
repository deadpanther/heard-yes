# Run application storage on Postgres

Postgres is optional. SQLite remains the default. Each application database supports one business and one active backend worker, using the existing local EHR or FHIR adapter. The [multi-business stack](multi-business.md) can route several isolated businesses to their own runtimes and databases.

## Configure a new deployment

Set `DATABASE_URL` in the backend's protected runtime environment. Use a PostgreSQL URI with URL-encoded credentials. Use TLS with certificate verification for a remote database, or an isolated trusted service network. Do not print the completed URL in logs, screenshots, issue reports, or public Compose output.

`DATABASE_PATH` still identifies the local SQLite EHR file when `EHR_BACKEND=sqlite`. Application sessions, holds, staff identities, approvals, jobs, waitlists, consent records, and audits live in Postgres. With FHIR, appointment-number allocation also uses Postgres. The EHR and application records remain separate authorities.

For the included private database service, configure `POSTGRES_ADMIN_PASSWORD`, `POSTGRES_PASSWORD`, and `DATABASE_URL` in `.env.production`, then run:

```bash
docker compose --env-file .env.production -f compose.production.yml -f compose.postgres.yml up -d --build
```

The database has no public port. Its dedicated volume stores Postgres data; the backend data volume still stores the local EHR. A deployment binds its app database to one clinic and EHR source. Use a separate application database and local EHR file for each business.

Use the `app` role and `app` database in the application URL. The bootstrap administrator has a separate password. The initialization script grants the app role schema creation privileges needed for startup, without superuser, role-administration, or database-creation privileges. It runs when a new database volume is initialized. Changing environment variables later does not rotate existing credentials; use a reviewed database credential-rotation procedure instead of deleting the volume.

## Preserve existing records

Do not switch a live SQLite deployment to an empty Postgres database. Startup refuses an existing SQLite file that contains application records, including consent, identities, sessions, and workflows. This release does not copy them automatically or provide a flag to discard them. Keep the original database and backups until a reviewed data-copy procedure and restoration test are complete. Use a separate EHR-only SQLite file after migration when retaining the local EHR adapter. Back up both stores.

Use `pg_dump` and `pg_restore` with operator-managed credentials for the application store. Test restoration into a separate database, including business/source binding, staff revocation, consent, pending approvals, and uncertain jobs. A successful startup against an empty database is not a data migration or a recovery drill.

## Verify the implementation

Run the full backend suite with real Postgres contracts:

```bash
python3 scripts/check_postgres.py
```

For the database contracts only:

```bash
python3 scripts/check_postgres.py --contracts-only
```

The script creates a unique local container on a random loopback port, generates synthetic credentials, and removes that container and its anonymous volume afterwards. Each Postgres contract uses a separate temporary schema. It never changes an existing database service. Ordinary tests remain SQLite-based and cannot inherit the developer's `DATABASE_URL`; the Postgres contracts opt in explicitly.

Contracts exercise actual Postgres schema initialization, committed and rolled-back writes, writer serialization, duplicate-send prevention, approval invalidation, consent, callback auditing, staff revocation, session persistence, holds, waitlist schema, expired leases, and the medication snapshot trigger. The real application lifecycle also creates a durable chat session. No model, speech, phone, or messaging provider is called.

Typed and transcribed caller input rejects NUL characters before processing. Postgres text fields cannot store them; rejecting malformed input prevents a session from repeatedly failing to save later turns. Other supported text, including line breaks, is preserved.

## Deployment limits

Application writer transactions serialize with a [Postgres transaction-scoped advisory lock](https://www.postgresql.org/docs/current/functions-admin.html#FUNCTIONS-ADVISORY-LOCKS). This preserves the current SQLite-style correctness guarantees; it is not a throughput improvement. Connections use bounded connect, statement, and lock timeouts. Readiness performs a rolled-back write and returns an error type without the URL or driver exception values.

Atomic rate budgets live in the application store. Durable ownership claims refuse a second runtime
using the same store; after a crash, an operator must stop old runtimes before recovering the exact
claim. Sessions, LLM histories, voice receivers and call-capacity state remain process-local, and
extra workers are still rejected. There is no automatic failover or same-business active-active
routing. Multi-business hostname routing uses separate processes and stores rather than changing
global configuration inside one process. See [runtime recovery](multi-business.md#storage-and-runtime-ownership).

Quiesce writers before a recovery backup. A dump taken while a runtime is active includes its
ownership claim. After restoring, inspect that claim and follow the recovery procedure before
starting the replacement runtime. Never run a restored clone against live EHR or delivery providers
alongside the original deployment.
