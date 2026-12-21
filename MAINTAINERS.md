# Maintenance and review policy

The GitHub repository owner, [@deadpanther](https://github.com/deadpanther), controls repository
administration. Additional module maintainers and automatic review assignments are not declared.
Add named owners only after they accept responsibility. This project has no guaranteed support
response time or commercial service-level agreement.

## Review changes

Contributors propose focused changes through PRs. An authorized maintainer reviews behavior,
scope, tests and configuration before merging. Changes to identity, consent, source writes,
workflow approval and uncertain recovery need a reviewer who understands those boundaries.
A passing model transcript is insufficient evidence of a completed operation.

Maintainers can request a smaller PR or defer an integration without a willing operator and
maintainer. Broad feature suggestions belong in a design discussion before implementation.
Use the [architecture walkthrough](docs/architecture.md) and [contributor workflow](docs/contributor-workflow.md).

## Handle dependency and release changes

Commit lockfile changes and review licenses and advisories. Keep synthetic checks free of
live-provider secrets. Security fixes target the latest default branch. Old deployments are
not separate maintained release lines.

Release the reviewed source revision only after its checklist is complete. Keep developer
preview claims separate from live-provider and clinical readiness. The application preview
is published as pre-releases, most recently `v0.1.1`; [CHANGELOG](CHANGELOG.md) describes its scope and limits.

## Report problems

Use the issue templates for reproducible bugs and feature proposals with fictional data.
Use [SECURITY](SECURITY.md) for private vulnerability reporting. Private conduct reports use
the project maintainer's address in [CODE_OF_CONDUCT](CODE_OF_CONDUCT.md).
The repository owner, @deadpanther, is the initial responsible responder and is accountable
for monitoring the address and handling reports. The policy describes conflicts of interest.

No CODEOWNERS entries are assigned to people who have not accepted a maintenance role.
Repository rules and required checks must be verified by an administrator on the plan in use.
As of December 20, 2026, `main` refuses force pushes and deletion, keeps a linear history and
requires the `backend`, `frontend`, `quickstart`, `release`, `postgres` and `containers` checks
on PRs. The repository owner can bypass these rules.
