# Local Linux developer-preview validation

The committed quickstart passed on Linux/amd64 in a local, unprivileged Docker container.
This closes the local Linux execution gap. It is separate from hosted GitHub Actions,
independent human walkthroughs, live-provider acceptance and production/clinical readiness.

## Source and environment

- Tested commit: `4623a8b6819f63b0ccfa8d1de730e4194efafcbd`.
- Git tree: `5355e21dfc4a3b0220d0afcd3b98d6715c74c747`.
- Toolchain image: `sha256:9635103cf9ecba3a330715b209881dd2add411207b4331c55eeaa1f6215e88c7`.
- Dockerfile digest: `4847a1ab6918893f9e5474b57784da59dd75ee4d530b745c839f1d198cc3ad29`.
- Reference userland: Debian Bookworm, Python 3.12.16, Node.js v22.23.4,
  uv 0.12.9 (x86_64-unknown-linux-musl) and git version 2.39.5.
- The Docker engine runs locally on an ARM host through a Unix socket. The requested
  `linux/amd64` platform uses emulation. The runner and application are unprivileged.
- No application source or credentials are baked into the toolchain image. A shallow
  committed checkout with Git metadata is mounted read-only, then copied into the container's owned workspace.
  Installation needs network access. No host ports are published.

## Results

| Check | Result | Evidence |
|---|---|---|
| Linux script and lifecycle tests | 59 passed; zero exit status | [Raw output](contributor-preview-evidence/linux-amd64-tests.txt) |
| macOS controller tests | 59 passed | [Raw output](contributor-preview-evidence/host-script-tests.txt) |
| Static checks for changed verification tools | Passed | [Raw output](contributor-preview-evidence/linux-tooling-lint.txt) |
| Fresh source export and locked dependency install | Passed without Git metadata in the demo export | [Structured report](contributor-preview-evidence/linux-amd64.json) |
| Installer cache miss | Initially absent cache populated successfully | [Caller/install output](contributor-preview-evidence/linux-amd64.txt) |
| Source and synthetic fixtures | Equal before/after hashes; no changed or added source paths outside listed generated folders | [Structured report](contributor-preview-evidence/linux-amd64.json) |
| Caller booking and cancellation | Both occurred only after their later confirmation | [Four-gate caller result](contributor-preview-evidence/linux-amd64.json) |
| Owned resources | Demo ports closed, demo directories removed, owned container removed | [Structured report](contributor-preview-evidence/linux-amd64.json) |

The Linux lifecycle suite exercises terminal-close SIGHUP, SIGINT/SIGTERM, repeated
interruption, interrupted smoke status, startup failure, installer children, wildcard
listeners, immediate restart and dropped readiness connections. Docker cleanup tests
also refuse incomplete evidence and a failed container-removal result.
The `FileExistsError` line in the script output is an expected negative test; the unit
runner's `OK` result and zero exit status establish the outcome.
The synthetic toolchain-build-failure line also comes from a negative regression test.

The primary Turbopack root remains the disposable frontend. Its development-only additional
root covers the installed frontend subtree. This actual Linux run compiled the UI and
exercised the frontend API proxy. No live language model, speech or EHR provider was used.

## Reproduce

From a committed Git checkout with Python 3.12+ and local Docker:

```sh
python3 scripts/check_quickstart_container.py --report dist/linux-quickstart.json
```

The runner resolves the effective Docker context, refuses non-Unix endpoints and pins the
selected Unix endpoint for build, execution and cleanup. It does not change the parent's
Docker context. Configured remote Buildx overrides are removed and the engine's default
builder is selected explicitly. It writes a JSON result and sibling install, script-test and build outputs.
The local toolchain image is retained as a cache. The owned application container is removed.

The image bases are pinned, but apt packages are resolved at build time. Image IDs describe
the tested cached build, not a promise of byte-identical future image rebuilds. The snapshot
includes reflog/index metadata that can carry the operator's Git identity and host file stats.
Only the inner demo export omits Git metadata. This is not an anonymity or hostile-code sandbox.

Cleanup, port-publication and transport flags describe controller construction and cleanup
return status. UID and Linux results are reported by the executed code, not a separate
out-of-band attestation service.

## Independent review

Claude Opus 5.5 reviewed `5b93d36` and returned **VERIFIED**, with no proven blocker.
It independently ran 57 macOS tests, reconstructed the archive, checked all 557 file blobs
and executable bits, checked normalized metadata and reran the extracted-source secret scan.
The reviewer verified the default-builder run and reproduced the old override regression.

The review found a nonblocking stale-output defect: a failed rerun could retain an old passing
JSON report. The parent reproduced that failure, now clears the JSON and three known sibling
outputs before preflight, and added failed-build/preflight tests. The failed-build test also
asserts the actual `--builder default` argument. These small post-review fixes are verified by
the parent; no further agent review is claimed.

Historical decision pointers are resolved at immutable revisions: the earlier `3ef6c86`
Linux result is at `0ca2cdc:docs/implementation/contributor-preview-evidence/linux-amd64.json`.
The subsequent `f8f8872` result is at the same path in `5b93d36`. Current evidence files can
advance to a newer tested snapshot. The original `0ca2cdc` candidate manifest was overwritten;
its retained archive and checksum are local historical artifacts, not the current candidate.

Source archives exclude ignored development data and environment files. The copied source
gets synthetic conflicting fixtures inside the container, not real operator settings.
Inventory skips the generated directory names listed in the report, at any depth. The
hash result does not establish absence of writes inside those excluded directories.

## Hosted check retry

The owner-release run was retried once. Attempt 2 of
[run 43538582769](https://github.com/deadpanther/open-front-desk-dev/actions/runs/43538582769)
had all five jobs refused before their first step. The annotation again reports recent
payment failures or a spending limit. [Captured status](contributor-preview-evidence/hosted-ci-retry.json).
This local run does not mark hosted checks green or waive required checks.

## Prepared source candidate

The active local candidate is frozen at `d7f39886f5d9de344bf119b3febfa4550eb8385c`.
Its archive is `open-front-desk-source-d7f39886f5d9.tar.gz`, with SHA256
`4548b4c3602798a87737ef62f7cbc8305608915855ae4d3cb0eb4eb010b3bddb`.
[Candidate metadata](contributor-preview-evidence/release-candidate.json) and
[extracted-source scan](contributor-preview-evidence/release-candidate-scan.txt) are preserved.

Every one of its 557 files matches the frozen revision's Git blob and executable bit.
Archive owners and timestamps are normalized, and its backend/frontend/scripts/deploy
trees match the Linux-tested snapshot. The later audit-summary commit only records this
result; it is not silently substituted for the frozen artifact's source revision.

The archive, checksum and active `manifest.json` are generated locally under
`dist/release-candidate/`. Only the active archive stays at that directory's top level.
The earlier `0ca2cdcc7314` and `5b93d36e8164` archives/checksums are isolated under
`superseded/` and are not publication targets. The 5b93d36 original manifest was retained;
the older 0ca manifest was not preserved and is not claimed as available evidence.

This is an unpublished developer-preview candidate, not an approved public release.
The reporting contact email in the source is publicly visible once the source is published.
The owner chose the published address on December 20, 2026.

## Remaining launch work

The stack in PRs #22 and #23 remains unmerged pending hosted verification. Three walkthroughs
by unfamiliar developers, reporting-inbox delivery/monitoring verification, final public-name
and publication review, and release publication remain outstanding. Public source publication
and real-patient operation are separate decisions. No visibility, tag, release or outreach
change is performed by this verification.
