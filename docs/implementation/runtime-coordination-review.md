# Runtime coordination review

Claude Opus 5.5 independently reviewed the runtime-coordination and multi-business routing
candidate. It reproduced one merge-blocking regression: a timed voice stop could cancel receiver
cleanup while a synchronous tool drained, skipping room disconnect and deletion.

The implementation author reproduced the defect with a regression using the real receiver,
fake room, blocked synchronous turn, timed stop, and application shutdown. The test failed on
the reviewed code. The correction shields and drains the entire cleanup operation before
propagating cancellation, retaining both room cleanup and the runtime ownership boundary.
The focused correction is regression-tested; it has not had a second independent review.

After the correction, the combined suite passed 1,070 backend tests with three live HAPI skips,
including 15 real Postgres contracts. All three rebuilt container checks passed, including the
competing application's full startup. The unchanged frontend passed 60 tests; 13 script tests,
Ruff, actionlint and release-file checks also passed.

The reviewer also identified startup schema work before ownership acquisition. This ordering
is now documented explicitly, and the container smoke checks a competing application's full
startup rather than only calling the claim helper. Ownership does not serialize migrations;
stop the old runtime before upgrading.

The review verified SQLite budget concurrency, namespaces and rate changes; cancellation
draining; tracking of closing receivers; exact-owner recovery; network and storage separation;
and generated Caddy HTTP redirects and unknown-host refusal. It did not rerun Postgres. The
author's dedicated real Postgres contracts and production smoke cover that engine. The ordinary
regression suite remains SQLite-based, not repeated entirely against both engines.

Remaining deployment limits:

- One active runtime per business. Session histories, voice receivers and call capacity remain
  process-local. Same-business active-active routing and automatic failover are not implemented.
- Claims never expire. OOM kills, SIGKILL, failed shutdown or cleanup failures can require manual
  recovery. Monitor container restart counts and readiness; confirmation cannot stop another host.
- Every budget check writes through the application's writer transaction. Contention can return
  503; a full budget table refuses new keys instead of evicting a spent allowance.
- Separate environment-file paths do not detect copied staff tokens or provider credentials.
  Operators must use distinct LiveKit projects, credentials, phone numbers and webhook destinations.
- The private generated Compose environment file centralizes the businesses' Postgres URLs.
  Restrict and protect it as a privileged deployment credential file.
- The placeholder LiveKit public URL supports a text-only build. Configure the actual public URL
  before building for voice. The container smoke uses HTTP and blocks backend provider egress;
  it does not verify ACME issuance, live SIP, provider credentials or production network routing.

The decision-trail review confirmed the November 9 evidence and the logged late-filler correction.
Two checkpoint timestamps lagged process completion; subsequent correction rows retain the actual
failures and successful reruns. Log timestamps describe when rows were appended, not when every
referenced command finished. The reviewer left two small synthetic probe directories in system
temporary storage after its cleanup was denied; neither is part of the source bundle.
