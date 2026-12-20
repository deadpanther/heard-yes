# Contributor preview validation

Scope: contributor onboarding and reversible launch packaging, authorized by the project
owner's November 14 request to proceed. This work builds on the owner release in PR #22.
It does not publish the repository, send outreach, enroll real staff or add native calendar booking.

Application/tooling source snapshot after review fixes: `575647585f55dff2c9bff19231a564a28f6bca28`.
Later evidence and policy documentation commits do not change launcher or frontend behavior.

## Delivered

- `python3 scripts/dev.py` checks tools and ports, installs locked dependencies and runs a
  keyless caller demo against disposable data. Environment files and existing data are preserved.
- `--check`, custom ports, `--no-install` and `--smoke` support diagnosis and repeatable verification.
- The frontend runs from a temporary source copy, with a development-only additional Turbopack
  root covering the installed checkout's frontend subtree, including its dependencies. Its primary root stays at the copy.
  Existing frontend config and generated files are not rewritten.
- The README starts with the keyless journey. The quickstart, contributor workflow and architecture
  walkthrough link actual source ownership and supported boundaries.
- A generated docs index and local-file/heading checker are part of CI. New top-level guides
  must appear in the navigation metadata.
- Maintenance/review guidance, unreleased release notes and five scoped starter-issue drafts
  are prepared. No people are assigned review roles without acceptance.
- A fresh-checkout feedback form distinguishes human walkthroughs from automated smoke results.

## Reproduce the checks

| Check | Result | Evidence |
|---|---|---|
| Script behavior, including real main lifecycle and installer signals, repeated interruption, startup failure, surviving children, environment exclusion and docs drift | 49 tests passed | [Output](contributor-preview-evidence/scripts.txt) |
| Existing Demo, owner rehearsal and preview lifecycle regressions, on the unchanged backend tree | 13 focused backend tests passed at `4c33eb4` | [Output](contributor-preview-evidence/backend-focused.txt) |
| Frontend behavior, on the unchanged frontend tree | 141 passed at `3e47d37` | [Output](contributor-preview-evidence/frontend-tests.txt) |
| Frontend lint and production build | Passed | [Lint](contributor-preview-evidence/frontend-lint.txt), [build](contributor-preview-evidence/frontend-build.txt) |
| Fresh source export with locked dependency installation and no Git metadata | Passed on macOS ARM | [Report](contributor-preview-evidence/fresh-source.json), [command output](contributor-preview-evidence/fresh-source.txt) |

The committed `scripts/verify_quickstart.py` harness injected conflicting model, EHR, database, plugin and frontend settings.
It also placed fictional `.env` files and an existing-data fixture in the source export.
The caller journey still ran in isolated Demo mode. The report records equal source-tree
digests, hashes for all three synthetic fixtures, no changed or added source paths outside
documented generated directories, removed demo directories and closed ports. It also proves
that an initially absent installer cache is populated, preventing the setup-uv post-step
failure. No model or delivery provider was used.

The frontend env fixture confirms file preservation; its two keys overlap the launcher's
explicit process overrides, so that fixture alone does not prove dotenv exclusion. The
frontend-copy test separately proves that environment files are excluded. Inventory excludes
the named generated folders at any depth; it does not establish absence of writes inside them.
Scenario flags describe how the harness runs. A zero child exit confirms that its locked
install commands and caller smoke succeeded, not an independent audit of every installed package.

The [manifest](contributor-preview-evidence/manifest.json) records the source and hashes of
captured output. Personal filesystem paths and task temporary-directory prefixes are redacted.
Trailing whitespace is normalized. The script suite includes expected negative cases; its
`OK` result and zero exit status establish the outcome.

Run the standard checks from the repository root:

```sh
python3 -m unittest discover -s scripts/tests
python3 scripts/check_docs.py
python3 scripts/check_release.py
python3 scripts/dev.py --smoke --frontend-port 3100 --backend-port 8100
python3 scripts/verify_quickstart.py --report dist/quickstart-verification.json
```

`scripts/check_docs.py --write` regenerates the index. The checked metadata separates
operator/developer guides from internal implementation records and design proposals.

The existing decision-log writer emitted CRLF, which failed Git's whitespace check.
The new behavior test reproduced that failure before the writer was changed to LF.
Journal cell contents and timestamps were preserved.

## Independent review findings and fixes

Claude Opus 5.5 reviewed `aec8329` and returned **NOT VERIFIED** because the installer
dropped `UV_CACHE_DIR`, leaving setup-uv's cache path absent on a cold CI run. It also
proved several nonblocking lifecycle and documentation issues. The following fixes are
included in the source snapshot above. The completed follow-up verdict is recorded below.

The focused follow-up review at `e412177` returned **VERIFIED locally**, with no proven
blocker. The reviewer independently ran all 48 then-current script tests on Python 3.12
and 3.14, reconstructed the source/fixture digest, verified the evidence hashes and scanned
the source export. Hosted CI and Linux were **INCONCLUSIVE**, because no job executed.
After that review, the parent added a committed installer-interruption test, retained native
TLS/XDG/Python-cache settings for installation only, and masked repeated signals while the
source verifier waits for child termination. The parent reran the 49 script tests and the
cold-cache source verification at the source snapshot above. No third agent review is claimed.

| Finding | Disposition |
|---|---|
| Installer cache directory dropped, causing setup-uv's post step to fail | Installation has a separate environment retaining uv cache, registry, proxy and certificate settings. Runtime server environments remain filtered. A real cold-cache export run proves the cache is created and populated. |
| SIGHUP or repeated Ctrl+C can leave servers behind | POSIX runtime handlers cover SIGINT, SIGTERM and SIGHUP. Cleanup masks repeated signals through process termination and directory removal. Committed tests drive real `main()` with stub tools and actual readiness responses. |
| Interrupted smoke can return success | Signals return nonzero exit statuses. An interrupted smoke prints no passing journey. |
| Dropped readiness connection aborts startup | Transient HTTP disconnects and connection errors retry within the startup deadline. A real dropped-connection test passes. |
| Installs drop corporate network configuration | Package tools receive installation-only proxy, certificate and registry settings. Application servers receive none of these settings. |
| Default installation can disrupt other checkout-based servers | Guides distinguish process cleanup from dependency-tree updates and require `--no-install` when reusing installations under running servers. |
| Stock macOS Python crashes before a prerequisite message | Postponed annotations allow the old interpreter to reach the explicit Python 3.12+ check. The system interpreter now refuses cleanly. |
| Linux support was stated without execution evidence | Guides state macOS ARM verification and pending Linux execution. The CI job is prepared, not claimed passed. |
| Whole repository used as Turbopack root | Primary root remains the disposable frontend. A development-only additional root covers the installed frontend subtree. Actual compilation and caller smoke pass. |
| Preservation assertions came from an uncommitted harness | The source-export harness, fixture contents, per-fixture hashes, before/after tree digests and changed-path lists are committed and reproducible. |

Lifecycle testing also caught a restart issue: a strict bind probe rejected sockets in
TIME_WAIT. A reusable bind alone can coexist with a wildcard listener on macOS, so preflight
first refuses live TCP listeners, then probes a reusable bind/listen. The six wildcard/reuse
cases and immediate same-port restarts pass. No existing listener is terminated.

The initial decision entries record working-tree checkpoints before their containing commits.
The source snapshots and captured outputs here supersede those provisional evidence pointers.

## Conduct reporting contact

The policy was a draft during the two implementation reviews. The owner subsequently asked
the agent to choose the recommended default. [CODE_OF_CONDUCT.md](../../CODE_OF_CONDUCT.md)
first named an existing configured maintainer address. On December 20, 2026 the owner replaced it
with `shah.neel66.ns@gmail.com`, the address chosen for publication. The repository owner, @deadpanther, is
assigned responsibility for ensuring that the address is monitored and for handling reports.

No test email was sent, and no new mailbox, forwarding rule or email-account permission was
configured. Delivery and monitoring are untested. The owner is responsible for operating the
chosen channel. The policy includes recusal and a GitHub Support
route for GitHub-policy violations when the initial responder is involved.

The draft was promoted to the root policy and all current guide/navigation links were updated.
Documentation, release-file and secret checks cover this documentation-only followup;
implementation review and runtime-test claims above apply to their recorded source snapshots.

## Outstanding launch inputs

Starter issues are drafts with unassigned reviewer roles. The repository owner must confirm
review capacity before publication. No CODEOWNERS file assigns people without acceptance.

Three unfamiliar-developer walkthroughs have not been performed. Subsequent
[local Linux/amd64 verification](linux-preview-validation.md) passed, including the script
lifecycle suite and caller/source-preservation journey. Hosted execution remains separate.
The last owner-release
Actions runs were refused before startup because GitHub reported an account billing or
spending-limit block. [PR #23's initial run](https://github.com/deadpanther/open-front-desk-dev/actions/runs/43658633636)
was also refused before any of its six jobs executed. [The captured status](contributor-preview-evidence/hosted-ci.json)
is not passing hosted or Linux evidence.

Public name selection, reporting-channel delivery/monitoring verification, repository settings, publication approval,
release creation and outreach remain separate launch actions. Live provider, vendor EHR,
real voice and clinical readiness retain their existing deployment gates.
