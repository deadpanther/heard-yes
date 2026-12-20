# Personal admin team administration (O29)

Scope: individual local credentials, existing staff roles, revocation and local token
rotation. No email, invitations, role editing or identity-provider configuration.
CLI enrollment remains the operator recovery path, including the first admin.

## API and data shape

All requests use `Authorization: Bearer <personal credential>` and `Cache-Control:
no-store`. The runtime's current business is authoritative; there is no writable
business, actor, OIDC subject or token field. The endpoints work independently of
`WORKFLOW_ENABLED`.

- `GET /staff/team`: safe snapshot, including inactive members.
- `POST /staff/team/members`: `{ "staff_id": "alex-desk", "role": "operator" }`.
  Creates an active personal local credential. Roles: operator, nurse, clinician,
  admin, auditor. Use a stable staff identifier, never a credential or clinical data.
- `POST /staff/team/revoke`: `{ "staff_id": "alex-desk", "revision": 1 }`.
- `POST /staff/team/rotate-token`: same body. Only active local credentials qualify;
  OIDC credentials remain under their identity provider's control.

Snapshot sketch:

```json
{
  "clinic_id": "synthetic-business", "actor_id": "owner",
  "allowed_roles": ["operator", "nurse", "clinician", "admin", "auditor"],
  "members": [{"id": "owner", "role": "admin", "active": true,
    "auth_method": "local_token", "revision": 1,
    "created_at": "2026-11-13T12:00:00+00:00"}],
  "history": [], "history_limit": 50
}
```

Mutations return `{ "member": <safe member>, "event": <safe event> }`;
enrollment (201) and rotation also return `issued_token`. An event contains `id`,
`staff_id`, `actor_id`, `action` (created/revoked/token_rotated), and `created_at`.
Older or CLI events have a null actor and are labelled accordingly. History is the
newest 50 events, not an audit export. No list/history includes token hashes,
credentials, OIDC issuer or subject. The raw issued token is never persisted.

Every service call rechecks active personal admin membership and business scope.
Every mutation takes the database writer transaction before checking authority,
revision and last-active-admin count. Both SQLite and Postgres use the existing
`begin_write` abstraction. CLI mutations use the same transaction lock. A stale
revision or last-admin revocation returns 409; a missing/inactive or wrong-business
target returns 404; insufficient authority returns 403. Errors never echo inputs,
validation internals or driver messages. A lost enrollment/rotation response cannot
be replayed to retrieve a token: reload, then deliberately rotate the credential.

## Frontend integration

Mount `TeamAdministration` inside the parent's team route. It imports its own CSS
and uses existing global palette variables; it does not render WorkspaceHeader.
Add `staff/team` and its three fixed POST paths to the frontend proxy allowlist.
The client uses `/api/staff/team…` with the credential only in the header, and
target identifiers only in JSON request bodies.

Use a client wrapper if passing a ref or callback. The component owns its sign-in,
list, confirmation, pending/error and one-time
credential state in memory. Pass a React ref of `TeamAdministrationHandle` and call
`ref.current?.signOut()` before navigation or parent sign-out. Optional
`onSessionChange(signedIn)` lets the header show its sign-out button. Unmount and
sign-out invalidate pending completions; neither can restore a cleared session.
Credentials are masked by default, can be explicitly revealed, and are discarded
on dismissal/sign-out/unmount. No browser storage, URL credential, auto-copy,
screenshots or email delivery is used. Rotating one's own token updates only the
in-memory authenticated session; revoking one's own access clears that session.

After ambiguous failures the UI requires a reload before another mutation. A
successful operation updates the safe member and event in the current snapshot;
reload reads fresh server state. The last active admin is visibly protected, and
the server enforces this rule independently, including concurrent administration.

Verify with synthetic, disposable databases and credentials. Parent integration
must exercise the routed panel through its proxy; this unit leaves navigation,
WorkspaceHeader and page/proxy wiring to the owner integration unit.

## Verification commands

From `backend`, run `.venv/bin/pytest tests/test_team_admin.py
tests/test_staff_auth_platform.py -q`. The optional disposable Postgres harness
must also run `tests/test_team_admin_postgres.py` alongside `tests/test_postgres.py`;
the existing harness's `--contracts-only` option selects only the latter module.
The team contracts verify actual credentials, audit, restart persistence and
competing revocations on both database engines. No live identity provider is used.

From `frontend`, run `npm test`, `npm run build` and `npm run lint`. The normal
suite includes parsing, projection, request/privacy and rendered control tests.
The optional real-browser lifecycle check uses Playwright and esbuild from a
disposable installation, leaving the app's dependencies and lockfile unchanged:

```sh
team_tools="$(mktemp -d)"
npm install --prefix "$team_tools" --no-audit --no-fund --no-package-lock playwright esbuild
PLAYWRIGHT_SKIP_BROWSER_GC=1 node "$team_tools/node_modules/playwright/cli.js" install chromium --only-shell
node tests/teamAdministration.browser.mjs "$team_tools/node_modules"
```

That script bundles the real component, uses an in-memory synthetic HTTP boundary
and checks native forms/dialogs, pending confirmations, one-time dismissal,
self-rotation, self-revocation, stale-result reload, narrow mobile layout and
sign-out/unmount during pending responses. It starts no server and saves no
screenshots or credentials. The parent still needs to verify the real page and
proxy against the integrated backend with disposable identities.
