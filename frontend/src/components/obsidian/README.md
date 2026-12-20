# Obsidian Dashboard Shell adaptation

`DashboardShell.tsx` and `dashboard-shell.css` derive from ObsidianUI's MIT-licensed
Dashboard Shell, retrieved November 17, 2026. The full upstream license is in `LICENSE`.

- Repository: https://github.com/Atharvsinh-codez/ObsidianUI
- Source commit: `09d0abb42c1938af10d1cccf36a685b6081a7082`
- Source: `src/components/block/dashboard-shell.tsx` and `dashboard-shell.css`
- Registry: https://www.obsidianui.dev/r/dashboard-shell.json
- SHA-256 of the registry at that commit: `27b3d7e32c4f006db42b16475bb128429e6448b57daadb67d4c9f66f962f55ac`

This fork retains the grouped navigation, content shell, button primitive, keyboard/pointer
sidebar resizing, drawer focus wrap, focus restoration and resize-close behavior. It uses
the application's existing Next Link, icons and palette. `WorkspaceShell` supplies page
labels, role-aware navigation and the existing sign-out/dirty-draft callbacks.

The fork omits upstream menus, popovers, tabs, demo data and generic component APIs that
the application does not use. CSS transitions replace Motion; no upstream runtime
dependencies are added. The docking breakpoint is 960px and controls have at least
40px hit areas. It does not save navigation size, credentials or setup progress in browser
storage. Numbered setup cards are instructions, not a claim that a step is complete.

Do not copy upstream Status Bars' missing-day health defaults or Active Sessions' local-only
revoke behavior into operational pages. These components are not included in this fork.

Run `npm test`, `npm run lint` and `npm run build` from `frontend/`. The routed browser
check in `frontend/tests/workspaceShell.browser.mjs` uses the disposable owner fixture;
see its usage header and `docs/owner-workspace.md`.
