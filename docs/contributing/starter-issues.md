# Starter issues ready for maintainer review

These are issue drafts, not published or assigned work. The repository owner must confirm
scope and a willing reviewer before labelling an issue as available. Suggested labels describe
the work; they do not promise that a label or reviewer is configured on GitHub.

## Draft 1: write a salon profile walkthrough

Suggested labels: `documentation`, `good first issue`. Reviewer role: profile maintainer,
currently unassigned. Start at [business profiles](../business-profiles.md),
[`backend/app/profiles`](../../backend/app/profiles) and the salon case in
[`test_demo_mode.py`](../../backend/tests/test_demo_mode.py).

Explain how the existing salon profile supplies service names, fictional customers and
phone-based verification. Use the current interfaces. Add no new runtime pack loader.

Acceptance:

- A fresh checkout follows the commands without a model key.
- The example uses fictional salon records and avoids clinic-specific wording.
- The existing salon behavior test runs and the guide links its evidence.
- The guide appears in the documentation navigation.

## Draft 2: document the installed connector example

Suggested labels: `documentation`, `sdk`, `good first issue`. Reviewer role: connector
maintainer, currently unassigned. Start at the [SDK guide](../../backend/connector_sdk/README.md)
and its [installable example](../../backend/connector_sdk/examples/checklist_preview).

Create a newcomer walkthrough that installs the SDK and example in a fresh virtual environment,
runs its offline contract checks and explains operator registration in the host.

Acceptance:

- The example imports without `app.*` and uses no external credentials or delivery.
- The guide explains that plugin manifests do not sandbox installed Python code.
- It distinguishes sandbox receipts, staff approval and actual delivery.
- A reviewer can reproduce the commands in a disposable environment.

## Draft 3: check keyboard access through an owner form

Suggested labels: `accessibility`, `frontend`. Reviewer role: frontend maintainer,
currently unassigned. Start at [the disposable owner preview](../owner-workspace.md#check-the-actual-routed-pages)
and [`BookingSettings.tsx`](../../frontend/src/components/BookingSettings.tsx).

Check one complete booking-settings edit using keyboard navigation, including validation errors
and dirty-draft navigation. Report specific focus or label problems and fix only proven issues.

Acceptance:

- Use disposable synthetic staff and records.
- Record browser, assistive tooling if used and the exact tested sequence.
- Check focus order, labelled controls and error recovery.
- Add a behavior check for a proven fix. Do not claim general accessibility compliance.

## Draft 4: document a synthetic SQLite restore drill

Suggested labels: `documentation`, `operations`. Reviewer role: deployment maintainer,
currently unassigned. Start at [deployment](../deployment.md), [PostgreSQL separation](../postgres.md)
and [operations](../operations.md).

Turn the existing backup procedure into a worked local exercise that creates a fictional
database, backs it up and verifies a restored copy. Do not change a deployed database.

Acceptance:

- All paths belong to a new disposable directory.
- The restored copy retains source/business binding and the selected synthetic records.
- The guide distinguishes SQLite source backups from a PostgreSQL application-store backup.
- No production backup, credentials or customer data enter the issue or test artifacts.

## Draft 5: add a routed caller decline/expired-session browser check

Suggested labels: `testing`, `frontend`. Reviewer role: frontend/core maintainer,
currently unassigned. Start at [the keyless launcher](../quickstart.md),
[`scripts/dev.py`](../../scripts/dev.py) and [frontend tests](../../frontend/tests).

Drive a browser against the actual demo proxy. Decline a prepared booking, then test the
expired-session recovery message using a synthetic unavailable session. Keep the change scoped
to those caller paths; do not add live providers or change authorization to make the test pass.

Acceptance:

- A declined proposal produces no appointment write.
- Expired-session recovery offers a usable new conversation.
- Session identifiers and credentials stay out of exported screenshots and reports.
- The browser dependency and runtime setup are documented; report only the tested platform.
