# Callback search and ownership

## Usage sketch (implementation contract)

Use the staff bearer token in the Authorization header. Keep it in tab memory. These endpoints return `Cache-Control: no-store`, including errors.

```text
POST /staff/tickets/search
{"status":"open","urgency":"priority","ownership":"unacknowledged","query":"Gonzalez 4155550142","page":1,"page_size":25}
→ {tickets, total, page, page_size, pages, has_previous, has_next}

GET /staff/roster
→ {actor: {id, role, personal}, members: [{id, role}]}

POST /staff/tickets/ESC-0001/acknowledge
{"revision":1}
→ ticket with revision 2 and the authenticated actor's acceptance

POST /staff/tickets/ESC-0001/handover
{"revision":2,"assignee_id":"casey","reason":"Next shift will return this call"}
→ revision 3, assigned_to casey, acknowledged_at/by null (awaiting Casey's acceptance)

POST /staff/tickets/ESC-0001/acknowledge  (Casey's personal credential)
{"revision":3}
→ revision 4, assigned_to casey, acknowledged_by casey

POST /staff/tickets/ESC-0001/resolve
{"revision":4}
→ revision 5, status resolved
```

Search combines status, priority, ownership and whitespace-separated terms across all saved tickets and this worker's unsaved fallback tickets. Open precedes resolved, then emergency/urgent/routine, then oldest creation time and stable ticket identity, before paging. Pages are one-based; size defaults to 25 and is bounded to 100. A page beyond the end returns an empty list with the exact total and page count; the UI returns to the last available page. Filter changes return to page one. Polling keeps the selected page unless it disappears.

Search ignores case and Unicode combining accents and matches formatted/normalized phone digits. Terms are literal substrings, never SQL patterns. Only ticket references, reason, requested action, safe caller details and staff ownership identifiers are searched. Session bearer IDs, transcripts and verified patient IDs are excluded from search. The HTTP body must not be logged by deployment middleware. GET /staff/tickets remains a bounded compatibility list, but the callback UI uses POST search exclusively.

Status/priority/order indexes support SQL filtering and paging without a text query. Arbitrary Unicode substring search streams the SQL-filtered history and counts matches in the application; it is not a full-text index and can be slower for large histories. It retains only a page of matches plus the in-memory fallback list. SQLite and Postgres use the same SQL operations through the application-store wrapper. One business and one active worker per runtime remain required.

Every HTTP change requires the displayed revision; mismatches return 409 and the UI reloads rather than replaying an intent. Active operational members of this business are the only assignees. A personal staff member can hand over a ticket they accepted; a personal admin can assign/reassign with a reason. Assignment clears current acceptance and retains the old ownership in the audit event. Only the designated assignee can accept an assigned ticket. Unrelated staff cannot take it. Shared legacy credentials can continue triage of unassigned work, but cannot hand over or impersonate an enrolled member. Safe roster lookup exposes no credential, hashes, enrollment subject or administration controls.

Revocation, clinic scope and operational role are checked at the HTTP boundary and rechecked in the write transaction. Revision changes, ticket mutation and the ownership audit commit together. Unsaved fallback mutations require a durable audit write before memory changes; if storage is still unavailable the change fails and the fallback remains available to the worker.

## Integration steps

1. Cherry-pick the callback implementation commit. Resolve only additive `app/db/database.py` migration overlap with the other owner-release units. `init_db` adds revision/assignment fields, audit details and callback ordering indexes on SQLite and Postgres; existing acknowledgements remain intact.
2. Allow `POST /api/staff/tickets/search`, `GET /api/staff/roster` and `POST /api/staff/tickets/{ticket_id}/handover` through the frontend proxy. Preserve JSON bodies, Authorization and no-store behavior. The main backend router already mounts this staff router.
3. Update non-UI HTTP mutation callers to read the ticket's current `revision` and send `{"revision": current_revision}`. In particular, `backend/app/pilot/rehearsal.py` (`Journey.acknowledged`) should take the revision from its existing list response, and `scripts/smoke_containers.py` should supply the revision returned when reading its synthetic ticket. Neither caller is owned by this unit. Missing revisions intentionally return 422. The legacy GET list remains compatible; trusted internal queue helpers remain available.
4. Rerun the integrated offline suite and synthetic pilot/container journey after updating those callers and wiring the proxy. The callback DOM exercise below uses a synthetic fetch boundary; it does not validate the integrated proxy.

## Verification commands

From `backend/`:

```sh
uv run pytest -q tests/test_callback_operations.py tests/test_staff_queue.py tests/test_escalation_persist.py tests/test_automation.py tests/test_staff_auth_platform.py
uv run ruff check app/agent/escalation.py app/api/routes/staff.py app/schemas/staff.py app/db/database.py tests/test_callback_operations.py tests/test_callback_postgres.py
```

The focused SQLite run covers 101 behaviors, including a 354-record history, a second keyset scan batch, Unicode/phone search, literal substring patterns, combined filters, unsaved-page merging, CAS races, atomic audits, revocation, access boundaries and query-free logs. `tests/test_callback_postgres.py` reuses the existing disposable `TEST_POSTGRES_DSN`/`TEST_POSTGRES_ADMIN_DSN` schema fixtures. It can be included alongside `tests/test_postgres.py` in the disposable-container runner; it must never target a live store. The callback and existing Postgres contracts passed together (20 tests).

From `frontend/`:

```sh
npm ci --ignore-scripts
npm test
npm run lint
npm run build
# Optional mounted-React DOM exercise; this changes no dependency manifests.
npm install --no-save --package-lock=false --ignore-scripts jsdom
node --experimental-strip-types tests/callbackInteractions.mjs
npm ci --ignore-scripts
```

The frontend suite passes 97 tests, with lint, TypeScript checks and the production build passing.

The standalone DOM exercise mounts the actual callback component and drives sign-in, private search/paging, polling, page disappearance, handover and recipient acceptance, concurrent/stale submissions, sign-out during a transcript read and a delayed search after a query change. It uses disposable synthetic responses with no server, provider credentials or accounts. It tests DOM behavior, not browser layout or screen-reader output.

The pre-integration full offline run completed with **1325 passed, 23 skipped, 6 failed**. All six failures are in `tests/test_pilot_rehearsal.py`: its shared `Journey.acknowledged` still posts without a revision, returning 422 instead of accepting the synthetic callback. The caller update in integration step 3 is required; the revision check is not bypassed for rehearsal.

## Files in this unit

| Before | After |
| --- | --- |
| Search filters only the loaded GET window. | `backend/app/agent/escalation.py`, `backend/app/api/routes/staff.py` and `backend/app/schemas/staff.py` add validated private search, exact totals, full-history paging and priority-first ordering. Search excludes session credentials and unsafe caller keys. |
| Ticket updates have no displayed revision or handover state. | The same backend files add assignment, separate acceptance, transaction-time authorization, revision checks and ownership audit details. `backend/app/db/database.py` adds portable fields, audit metadata and ordering indexes. |
| The callback page filters up to 200 records locally. | `frontend/src/lib/staffApi.ts` sends private POST searches and validates responses. `frontend/src/lib/staffQueue.ts`, `frontend/src/components/StaffQueue.tsx` and `frontend/src/components/CallbackFilters.tsx` add pagination, page resets, stale-response protection and role-aware handover controls. The existing header receives the authenticated admin flag. |
| Callback controls use only the shared stylesheet. | `frontend/src/app/staff/callbacks.css` adds scoped handover and paging styles with focus indicators, mobile layouts and tabular counts. `frontend/src/app/staff/page.tsx` imports it. |
| Callback tests cover a bounded list and first acknowledgement. | `backend/tests/test_callback_operations.py` and `backend/tests/test_callback_postgres.py` add history, search, paging, access, race and recovery contracts. Callback cases in `backend/tests/test_staff_queue.py`, `backend/tests/test_automation.py` and `backend/tests/test_postgres.py` send explicit revisions. |
| UI tests exercise local filtering. | `frontend/tests/staffApi.test.mjs`, `frontend/tests/staffQueue.test.mjs` and the callback case in `frontend/tests/automation.test.mjs` cover the new API, request races and ownership controls. `frontend/tests/callbackInteractions.mjs` drives the mounted callback UI with synthetic responses. |

This usage sketch, limits, commands and integration checklist are in `docs/implementation/callback-operations.md`. No proxy, WorkspaceHeader, shared roadmap or decision-log file changes are included.
