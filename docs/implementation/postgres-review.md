# Postgres storage review

Claude Opus 5.5 independently reviewed the optional Postgres increment and phone-storage integration. It found no proven release-blocking correctness or security defect. Its real-server and SQLite probes verified transaction rollback, writer serialization, source separation, role privileges, readiness privacy, and call setup ownership and shutdown.

The reviewer reproduced one medium issue: a NUL character in caller text could poison that session's Postgres transcript persistence. A shared validator now rejects NUL at the HTTP request and direct/voice runtime boundaries, before a caller turn or model call. Regression coverage rejects malformed input, sends a subsequent valid message through the real API, and verifies that the session transcript remains durable on Postgres. The production smoke checks the HTTP refusal too.

Remaining implementation limits:

- The ordinary regression suite remains SQLite-based. Only the dedicated Postgres contracts and Postgres production smoke exercise that engine. The full combined count is not a claim that every ordinary test was repeated against both engines.
- The SQL boundary supports the application's common SQL patterns, not arbitrary PostgreSQL syntax. PostgreSQL escape-string literals and SQLite-specific row lookup edge behavior are not interchangeable. No current query depends on those patterns.
- Development-mode driver errors can contain row values. Use synthetic data in development; the production logger omits exception values, and startup/readiness return only error types.
- The demo EHR binding identifies its backend and business profile, not a particular SQLite file identity. Do not repoint application records to a different local EHR dataset. Source binding, migration, and backup restoration need operator review.
- A caller leaving during setup can leave an unused session record. It has no active call and is handled by the normal retention policy.

The reviewer ran 21 Postgres/driver/privacy tests and 40 SQLite phone/driver/privacy tests on its initial candidate. The implementation author added the NUL regression afterwards. No second independent review was requested for that focused fix. Shared state, multi-worker operation, and multi-business routing remain outside this increment.
