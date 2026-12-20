# Try a scripted front-desk conversation

Use fictional clinic records to book and cancel a visit through the real application.
The demo uses rules, not an AI model. You need no provider key or paid account.

## Install prerequisites

The launcher is verified on macOS ARM and in a local Linux/amd64 Debian Bookworm container.
The Linux run uses Docker Desktop emulation on an ARM host; hosted Actions is separate evidence.
Use Python 3.12 or newer, [uv](https://docs.astral.sh/uv/),
and Node.js 22.18 or newer, including npm. uv installs the backend's pinned Python 3.12
environment. Initial dependency installation needs internet access.

Clone the repository, then run this command from its root:

```sh
python3 scripts/dev.py
```

The launcher checks prerequisites and ports, installs locked dependencies, then starts
the backend and frontend on loopback. Open the printed address, normally
`http://127.0.0.1:3000`. Keep the terminal open.

## Book and cancel a fictional visit

Send each message separately. Wait for the response before the next message.

1. Say `Find an appointment with Doctor Okafor.` The assistant offers openings.
2. Say `The first one.` The assistant reads back the proposed visit.
3. Say `I'm Maria Gonzalez, born March 14, 1978.` These are fictional seed details.
4. Review the named read-back. Say `Yes` to authorize the booking.
5. Find the appointment ID in the confirmation. Say `Cancel appointment APT-...`, using that ID.
6. Review the cancellation read-back. Say `Yes` to authorize cancellation.

The assistant must not book or cancel before the corresponding confirmation.
Maria starts with no active appointments in this disposable demo so the walkthrough
does not conflict with randomly seeded visits.

The script understands a small set of requests. Try `Which dermatologists do you have?`,
`Where are you located?`, or `I have a question about my bill.` Free-form conversations,
rescheduling and specialist roles need configured real models. Voice needs separate services.

## Stop or reset

Press Ctrl+C in the launcher terminal. It stops its own process groups and removes the
disposable database and frontend copy. The next run starts with fresh fictional records.
It preserves your environment files and existing application data, and never terminates unrelated processes.
Dependency installations in `backend/.venv` and `frontend/node_modules` remain available.

The install step updates those dependency trees. Stop servers using this checkout before
running that step, or pass `--no-install` to reuse their installed dependencies. Selecting
other ports alone does not prevent `npm ci` from replacing shared dependencies.

Ctrl+C, SIGTERM and terminal-close SIGHUP run owned-process and file cleanup. Repeated
interrupts are ignored during cleanup. Interrupted smoke runs exit nonzero and do not
report a passing journey. An abrupt SIGKILL or power loss can leave a `dist/quickstart-*` directory.
After confirming its processes have stopped, remove that specific demo directory. Do not
delete a database from your ordinary development or deployed installation to reset this demo.

## Check setup or change ports

If a port is occupied, choose two unused ports. The launcher never stops the port's owner.

```sh
python3 scripts/dev.py --check --frontend-port 3100 --backend-port 8100
python3 scripts/dev.py --no-install --frontend-port 3100 --backend-port 8100
```

This second command assumes dependencies are already installed. `--check` changes no files and installs nothing. Use
`--no-install` to skip reinstalling them. To verify the complete caller journey and exit:

```sh
python3 scripts/dev.py --no-install --smoke --frontend-port 3100 --backend-port 8100
```

The smoke command verifies the scripted greeting, frontend proxy, booking after confirmation
and cancellation after confirmation. It prints a synthetic report without a session token.
It is an HTTP check, not a browser accessibility test or a live-provider evaluation.

## Understand the isolation

The launcher starts the backend in a new directory with a filtered environment. It uses
the rehearsal isolation checks, forces every model role to Demo, and refuses credential
or external endpoint settings. Provider SDK base URLs point to an unused loopback port.
The frontend runs from a disposable source copy without environment files. A development-only
Turbopack additional root covers the installed checkout's frontend subtree, including dependencies reached through the symlink.
The primary root stays at the disposable frontend, without watching the whole repository.
Installation honors uv cache, package-registry, proxy and certificate configuration. Those
installation-only settings are excluded from both application server environments.

To reproduce source-export preservation and cleanup checks, run from a Git checkout:

```sh
python3 scripts/verify_quickstart.py --report dist/quickstart-verification.json
```

The harness exports the selected committed revision, adds documented synthetic conflicting
settings, installs dependencies and runs the caller smoke. Its report records fixture and
source-tree hashes, changed paths, cache use, port closure and temporary-directory cleanup.
It ignores uncommitted changes. The sibling `.txt` captures command output with path redaction.
Review both files before sharing them.

## Reproduce the local Linux check

Use a POSIX host with Docker and Buildx (`docker build --help` must list `--builder`),
connected through a local Unix socket. Run from a Git checkout:

```sh
python3 scripts/check_quickstart_container.py --report dist/linux-quickstart.json
```

The runner builds a pinned Python 3.12, Node.js 22 and uv toolchain with Git. That image
contains no application source. A shallow committed checkout with Git metadata is mounted read-only and copied
into an unprivileged container workspace. The runner executes the script tests and the source-export
verifier there. Installation needs network access for dependencies. No host ports are published.

Build, execution and cleanup use the same pinned local Docker endpoint. The owned container
is removed even after a failed run or timeout. Reports include the source commit/tree, toolchain
image ID, versions, script-test output, source/fixture hashes and cleanup results. The toolchain
image is retained as a local cache; it is not a published application image.
Each attempt first clears the previous JSON report and its known output siblings, so a failed
rerun cannot leave an old passing result. The snapshot's reflog/index can contain operator Git
identity and host file metadata; this is a trusted local check, not an anonymous archive.

The reference platform is `linux/amd64`. This is not native ARM Linux, every Linux distribution,
live voice or hosted-CI validation. See [platform evidence](implementation/linux-preview-validation.md).

Only caller chat is enrolled by this launcher. For owner/staff pages, use the separate
[synthetic owner preview](owner-workspace.md#check-the-actual-routed-pages) or configure
a persistent development installation and enroll personal staff through the documented CLI.

To edit source and retain development data across restarts, follow the README's manual setup.
For contribution checks, continue with the [contributor workflow](contributor-workflow.md).
