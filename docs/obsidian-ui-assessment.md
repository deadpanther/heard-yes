# Obsidian UI component assessment

Checked November 16, 2026 using the live documentation, registry source and repository license.
The preview DOM was readable; screenshot automation reported no screenshot frames. This is
a source/documentation assessment, not visual or accessibility certification in our application.

## Fit with this frontend

Obsidian UI publishes React/TypeScript components styled with Tailwind CSS. Our frontend
uses Next.js 16.4.5, React 19.3.1 and Tailwind 4. The November 16 assessment established
the stack fit without installing components. The November 17 implementation below records the integrated fork.
Keep our existing Tailwind/Turbopack configuration instead of recreating the project or
replacing it with the site's generic installation scaffold.

## Implementation on November 17

The application now uses a trimmed, attributed fork of Dashboard Shell and its button primitive.
It provides grouped workspace navigation, keyboard/pointer sidebar resizing, a mobile drawer,
focus containment and the app's existing palette. CSS replaces Motion and unused menus,
popovers and tab APIs are omitted, so no runtime dependencies were added. The source is pinned
to upstream commit `09d0abb42c1938af10d1cccf36a685b6081a7082`; its MIT license, registry hash
and adaptation notes live in `frontend/src/components/obsidian/`.

The new `/getting-started` route explains access and leads owners through business setup,
booking rules, team enrollment and a caller test. The overview, setup wizard and sign-in help
use the shared shell. Existing credential clearing, draft confirmation, revision checks and
server-owned actions remain in their page components. Status Bars, Active Sessions and the
analytics demo have not been installed.

See [the implementation and verification guide](implementation/obsidian-workspace.md).
The earlier source archive remains frozen; these UI changes require a later candidate before publication.

The [repository license](https://github.com/Atharvsinh-codez/ObsidianUI/blob/main/LICENSE)
is MIT. Preserve its copyright/license notice when copying substantial source. The
[site terms](https://www.obsidianui.dev/terms) distinguish source code from demo media and
separately licensed templates. Replace preview assets with our own; check dependencies' licenses.

## Recommended uses

| Component/pattern | Application use | Required adaptation |
|---|---|---|
| [Dashboard Shell](https://www.obsidianui.dev/docs/dashboard-shell) | Owner/staff navigation, mobile drawer, consistent page header and filter toolbar | Keep our route permissions, sign-out-before-navigation and dirty-draft checks. Use actual existing pages, not the demo table/actions. |
| [Analytics Dashboard](https://www.obsidianui.dev/docs/analytics-dashboard) card/table/details-panel composition | Clearer `/overview`, callback list and workbench detail presentation | Use existing backend projections, private server search/paging, revisions and verified actions. Do not ship engineering metrics, demo data or generic bulk-delete behavior. |
| [Status Bars](https://www.obsidianui.dev/docs/status-bars) visual vocabulary | Clear diagnostics and connection-state presentation | Start with current-state cards. Historical uptime needs durable measurements and explicit unknown days. |
| [Active Sessions](https://www.obsidianui.dev/docs/active-sessions) loading/error/confirmation patterns | Improve team-access action feedback | Our backend manages personal credentials, not a per-device session inventory. Device-session controls require a separate API and authority design. |

The Dashboard Shell registry currently includes a large client component, its stylesheet,
four Radix primitives, Motion, Lucide, class-variance-authority, clsx and tailwind-merge.
It is not a small dependency-free replacement for `WorkspaceHeader`. Our app does not currently
declare those packages directly. Review a pinned source snapshot and add only needed dependencies.
[Registry source](https://www.obsidianui.dev/r/dashboard-shell.json).

## Two behavior mismatches to avoid

The status documentation's `fillStatusDays` helper treats missing entries as operational,
and its uptime calculation treats degraded minutes differently from downtime. Our provider
observations are bounded and worker-local, disappearing on restart. Missing observations are
unknown, so those defaults must not produce a healthy history or uptime percentage here.
[Status semantics](https://www.obsidianui.dev/docs/status-bars).

Active Sessions updates only its local list when revoke handlers are absent. Its buttons do
not create backend session security. Our `/team` endpoints revoke/rotate staff credentials;
caller chat session IDs are bearer credentials, not an admin-visible account-device registry.
Use server-confirmed actions and preserve error states. [API integration](https://www.obsidianui.dev/docs/active-sessions).

## First implementation pass

1. Prototype a compact admin/staff shell around the existing workspace contents and auth callbacks.
   Compare the sidebar and mobile drawer with the current navigation before choosing the full block or a smaller adaptation.
2. Map upstream theme variables to our existing `--ink`, `--muted`, `--green`, `--line`,
   `--cream` and `--soft` palette. Retain semantic success/error/unknown distinctions.
3. Improve overview cards and callback/workbench row/detail spacing. Keep priority ordering
   and pagination server-side. A sorted loaded page must not become a false full-history result.
4. Add consistent pending, unavailable, empty, conflict and retry presentation. Respect reduced
   motion and verify keyboard focus, Escape behavior and mobile widths through actual flows.
5. Run existing frontend tests, lint and build, then the routed synthetic owner check and
   the affected credential-clearing, handover, booking and configuration-save paths.

Defer historical uptime, real device-session management and new analytics until their data
contracts exist. Keep decorative cursor, marquee, parallax and text effects out of operational
forms and caller confirmation flows. They are candidates for a separate marketing page.

The [upstream CLI](https://www.obsidianui.dev/docs/cli) uses the shadcn registry. No new MCP
server is needed to copy reviewed source. Before any registry install, inspect its files,
dependencies and overwrites on an isolated branch; preserve this app's security headers and
local assets. Source-level reduced-motion hooks and accessibility descriptions are useful
starting points, not substitutes for testing our integrated forms and navigation.
