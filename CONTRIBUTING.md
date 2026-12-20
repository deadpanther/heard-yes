# Contribute

Bug fixes, adapter implementations, documentation, and synthetic test cases are welcome. Contributions are licensed under the repository's MIT license.

## Set up a checkout

Start with the [keyless quickstart](docs/quickstart.md) and
[first-contribution workflow](docs/contributor-workflow.md). The [docs index](docs/index.md)
groups operator guides, integration references and design records. See the
[architecture walkthrough](docs/architecture.md) before changing consent or write behavior.

Fork and clone the repository. Use Python 3.12 and Node.js 22.18 or newer.

```bash
cd backend
uv sync --locked
cd ../frontend
npm ci
```

No provider keys are needed for the offline tests. To run chat without a key, copy `backend/.env.example` to `backend/.env` and set `AGENT_MODEL=demo`: scripted replies drive the real tools (see the README). For real conversations, configure your own provider key. Keep credentials and patient data out of commits, issues, screenshots, and CI artifacts.

## Make a change

1. Open an issue for substantial behavior or architecture changes. Use the private security reporting process for vulnerabilities.
2. Create a branch and make a focused change.
3. Add a behavior test for a safety, identity, booking, or recovery fix. Use fictional fixtures.
4. Run the checks below and describe what you verified in the pull request.
5. Update the relevant setup instructions when configuration changes.

From `backend/`:

```bash
uv run ruff check .
uv run pytest -q
```

From `frontend/`:

```bash
npm test
npm run lint
npm run build
```

From the repository root:

```bash
python3 -m unittest discover -s scripts/tests
python3 scripts/check_docs.py
python3 scripts/check_release.py
```

Frontend agent instructions live in `frontend/AGENTS.md`. The installed Next.js documentation describes this repository's framework version.

The [maintainer policy](MAINTAINERS.md) defines review ownership. The
[starter issues](docs/contributing/starter-issues.md) are open on GitHub; comment on one before
you start so work is not duplicated. Follow the [code of conduct](CODE_OF_CONDUCT.md),
including its private reporting route and conflict-of-interest procedure.

## Evaluate live conversations

Live evals cost money. Use your own provider account and synthetic records. Never point an evaluation at a real EHR.

From `backend/`:

```bash
EHR_BACKEND=sqlite uv run python -m evals.run_golden --repeats 2
```

Results stay in the ignored `backend/evals/runs/` directory. Share a reviewed summary rather than raw transcripts or provider responses. Offline checks do not substitute for a live eval after changing prompts or routing.

## Add an EHR adapter

Implement `backend/app/ehr/port.py` and test the shared contract. Verify ownership, consent, conflict handling, idempotency, rollback, and uncertain writes through the agent. Keep vendor-specific booking operations in the adapter. Document unsupported vendor features and sandbox evidence.

## Review dependencies

Use `uv lock` for Python changes and `npm install --package-lock-only` for frontend metadata or dependency changes. Commit lockfiles. Review their licenses and security advisories. Do not bypass checks with broad secret-scanner exclusions or add live provider secrets to a workflow.
