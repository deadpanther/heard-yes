# Guided workspace with Obsidian UI

The staff workspace uses a small fork of ObsidianUI's MIT Dashboard Shell. The caller remains
focused on the conversation; a footer link makes the staff entry point discoverable.

## First-time journey

Open `/getting-started` to see the access requirements and the setup path:

1. Add public business facts and conversation preferences in `/admin`.
2. Configure the existing local providers' actual bookable time in `/booking`.
3. Enroll individual staff in `/team`.
4. Save setup and start a new conversation in `/client`.

These numbered instructions do not claim completion or readiness. Demo responses are scripted;
real AI, voice and external services still require operator configuration. Vendor schedules
remain managed in their own source system.

The first-admin command is under an expandable operator help section. Staff without access
are directed to their administrator. Credentials remain page-local; navigating away clears
them. Business setup and booking rules retain their existing unsaved-draft prompts.

## Components and ownership

`frontend/src/components/obsidian/` contains the adapted shell, stylesheet, full upstream
license and pinned source/registry provenance. `WorkspaceShell` supplies application routes,
labels and auth callbacks; the shell handles layout, navigation and focus. The caller-only
header no longer contains unused staff navigation. No package or lockfile changes are needed.

The shell groups Getting started, Daily work and Manage your front desk. Management links
are available before sign-in and to personal admins; every destination still enforces its
own access. An active-route click does not clear the credential. All other sidebar, brand
and caller-preview links run the page's existing navigation callback.

The overview explains each attention panel and keeps unavailable values distinct from zero.
The business wizard uses a horizontal step bar; its current mobile step scrolls into view.
Next is the primary action while moving through setup, and Save setup is primary on Review.
No uptime history, session-revocation UI, fake charts or demo analytics data were added.

## Verify

From `frontend/`:

```sh
npm test
npm run lint
npm run build
```

Use the [disposable owner fixture](../owner-workspace.md#check-the-actual-routed-pages) for
real browser checks. Run a separate frontend against that fixture, then from the repository root:

```sh
node frontend/tests/workspaceShell.browser.mjs /path/to/tools/node_modules dist/owner-preview-access.json http://127.0.0.1:3001 dist/obsidian-ui-check
```

The script requires Playwright/Chromium in the tools directory, refuses non-loopback targets
and checks the synthetic-fixture marker before reading access. It tests real routed navigation,
drawer focus wrap/Escape/resize, keyboard resizing, active-route sign-in, desktop/mobile dirty
draft protection, scripted preview/save, caller opening, booking leave confirmation and browser-back
credential clearing. Screenshots and a report stay in the ignored output directory. Failed
screenshots mask password inputs; errors omit tokens, arbitrary DOM and Playwright call logs.

Next can keep earlier routes mounted but hidden, and leave the previous screen visible
during a transition. Wait for the destination's form, then scope labels to its visible main
landmark rather than matching inputs in an inactive or departing page.

The earlier frozen developer-preview archive predates this UI change. Do not describe that
archive as containing this interface; create a new candidate after the UI release is reviewed.

## Recorded local validation

The tested frontend tree is `763231b682be9462ffeea2f74bf313a807cde7df` on macOS ARM64.
The 144 frontend tests, lint, TypeScript/production build, documentation navigation/link
checks and release-file checks passed. Gitleaks passed over the staged implementation diff.
No backend application code was changed; the full backend suite was not rerun for this UI change.

The real production browser journey passed 29 checks, including caller layout and the
320/768/960/1280px sweep for team, booking, diagnostics and request review. The existing
five-owner-page 390px browser check passed separately. An earlier sweep exposed clipped
request-review tabs/metric cards at 320px; the final run confirms that correction.

The [evidence manifest](obsidian-workspace-evidence/manifest.json) identifies the frontend
tree and hashes the [browser report](obsidian-workspace-evidence/browser.json),
[existing owner-page report](obsidian-workspace-evidence/owner-pages.json),
[build output](obsidian-workspace-evidence/build.txt) and [lint output](obsidian-workspace-evidence/lint.txt).
Screenshots remain in ignored `dist/obsidian-ui-final/`. These are local synthetic checks,
not hosted CI or live-provider acceptance.
