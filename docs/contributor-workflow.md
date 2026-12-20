# Make your first contribution

Start with the [keyless quickstart](quickstart.md), then choose a focused change from the
[starter issues](contributing/starter-issues.md). Comment on the GitHub issue before you start;
an issue is not reserved until the maintainer replies. Confirm scope with the repository maintainer before
starting a substantial feature. Read the [architecture walkthrough](architecture.md) first
for changes to identity, confirmation, writes or recovery.

## Pick a contribution

Documentation, synthetic reproductions, accessibility checks and SDK examples are useful
contributions. Keep your first PR small enough for a reviewer to trace the behavior.
Avoid combining a provider integration, visual redesign and schema migration in one PR.

The [maintainer policy](../MAINTAINERS.md) describes review ownership and support boundaries.
Use the [private security process](../SECURITY.md) for vulnerabilities. Do not post real
customer records, credentials, session IDs or unreviewed transcripts in issues or PRs.

## Work on a branch

Create a branch from the intended PR base. For ordinary work, use the latest default branch.
For work that depends on an unmerged PR, name that dependency and use its branch as the PR base.

Install dependencies from the repository root:

```sh
uv sync --locked --project backend
npm ci --prefix frontend
```

These commands update shared dependency trees. Stop servers using this checkout before
reinstalling. For an already-installed checkout with running servers, use the demo's
`--no-install` option and unused ports.

Edit the real source tree. The disposable quickstart copies frontend source at startup;
restart it to include your frontend edits. For continuous hot reload, use the manual
development setup in the README with your own synthetic development database.

## Verify the behavior you changed

For a backend fix, run the relevant synthetic test before and after your change. Identity,
consent, booking, authorization and recovery fixes need behavior evidence. A model's reply
alone is not proof of an appointment or connector write.

The standard backend checks are:

```sh
cd backend
uv run --locked ruff check .
uv run --locked pytest -q
```

Full discovery includes the independent connector SDK tests. PostgreSQL contracts skip
without the disposable harness. To run those from the repository root:

```sh
python3 scripts/check_postgres.py --contracts-only
```

This requires Docker and creates/removes only its owned database container.

For frontend changes, run these from `frontend/`:

```sh
npm test
npm run lint
npm run build
```

For scripts or docs, run these from the repository root:

```sh
python3 -m unittest discover -s scripts/tests
python3 scripts/check_docs.py
python3 scripts/check_release.py
```

`python3 scripts/verify_quickstart.py` tests a committed source export with synthetic
conflicting environment files, before/after source hashes, a cold cache and owned cleanup.
It records the tested platform; it does not count as an unfamiliar person's walkthrough.

When you add or move a public guide, update `docs/navigation.json`, then regenerate the
index with `python3 scripts/check_docs.py --write`. Review the generated diff.
The checker validates navigation and inline local file/heading links. It makes no external
requests and does not validate remote URLs or every Markdown extension.

## Submit a reviewable PR

Explain the user-visible problem and resulting behavior. Include commands you actually ran,
the source revision or evidence where useful, and any untested provider or platform boundary.
Separate synthetic checks from live-provider evidence. Note changed configuration and migrations.

Do not include provider keys in CI to make a test pass. CI runs offline application tests,
dependency audits, source checks and synthetic container journeys. A runner billing or
service error is not a passing result. Report it separately from local checks.

Reviewers may request a smaller change or a reproducible case. No response-time guarantee
or maintainer assignment is implied by an issue label. See [CONTRIBUTING](../CONTRIBUTING.md)
for adapter and dependency-specific rules.
