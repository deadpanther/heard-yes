# Postgres application storage

## Boundary and usage

`DATABASE_URL` selects an optional Postgres application database. It is a secret runtime value and never appears in logs, health responses, or command examples with a password. When unset, the existing SQLite application database remains the default. An explicit database path continues to select SQLite for tests and the local EHR adapter.

`DATABASE_PATH` remains the local SQLite EHR file when Postgres holds application data. Sessions, holds, memory, callback tickets, staff identities, workflows, approvals, jobs, waitlist offers, consent, and clinical review evidence use the application database. The source EHR remains a separate authoritative adapter. One business and one worker per runtime remain enforced; the [multi-business stack](../multi-business.md) routes separate businesses to isolated runtimes.

The usage stays `with closing(connect(path)) as conn, conn:` with bound parameters. The database boundary owns parameter syntax, row decoding, identity-column schema declarations, and writer transactions. Business queries use common SQL, explicit `ON CONFLICT`, `RETURNING`, and small dialect helpers for JSON projection and schema inspection. SQLite-only SQL is not translated opportunistically.

## Alternatives considered

1. Run the SQLite-shaped app unchanged through a general SQL translator. Rejected because PRAGMA, JSON, exception recovery, triggers, and write-lock semantics cannot be made equivalent by string replacement.
2. Port application queries to shared SQL with an explicit driver boundary, while retaining the existing local EHR adapter. Chosen because it preserves domain behavior and makes dialect-specific operations visible and testable.
3. Replace all storage with an ORM and move the mock EHR too. Deferred because it would combine a storage migration, a domain rewrite, and EHR changes without helping the immediate Postgres requirement.

## Transactions and safety

SQLite writer transactions keep `BEGIN IMMEDIATE`. Postgres uses transaction-scoped advisory serialization for application writers, preserving the current one-writer invariants while row-locking refinements remain future work. This is a correctness-first baseline, not a scalability claim. External I/O stays outside workflow write transactions.

Schema setup is idempotent and transactional where supported. Clinical snapshot updates are rejected by a database trigger on both engines. Conflict handling and errors use the selected driver, never a fake SQLite exception for a Postgres failure. Readiness tests an actual rolled-back write without displaying the DSN or driver exception values.

The first verification increment uses a disposable local Postgres container and synthetic records. It covers restart, approval invalidation, duplicate dispatch, expired leases, SMS suppression, personal staff revocation, waitlist persistence, and session/hold storage. Existing SQLite behavior must remain green. No existing deployment database is copied or migrated automatically.

## Remaining phases

Moving data into Postgres does not distribute the live session cache, LLM histories, voice receivers, or call capacity. The coordination increment shares atomic rate budgets and prevents duplicate production runtimes through durable ownership claims. Hostname routing uses separate processes and stores for each business. Same-business active-active session routing and automatic failover remain unimplemented; enabling extra backend workers remains an error. See [the operational boundary and recovery procedure](../multi-business.md).
