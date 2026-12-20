# Pilot rehearsal

One command runs a synthetic front-desk journey through the real application code on disposable
data. It prints a redacted JSON evidence report and exits non-zero when any behavior gate fails.

> **Synthetic evidence only.** A passing rehearsal is not strong patient authentication. It does not
> validate a live model, EHR, voice or delivery provider. It is not acceptance for real patient use.
> Strong patient sign-in, real vendor EHR and voice testing, and a staffed pilot remain open gates.

## Run it

From `backend/`, after `uv sync`:

```bash
uv run python ../scripts/rehearse_pilot.py                      # report on stdout
uv run python ../scripts/rehearse_pilot.py --report /tmp/pilot-report.json  # also save it outside the checkout
echo $?                                                         # 0 pass, 1 gate failed, 2 refused, 3 error
```

| Option | Meaning |
|---|---|
| `--report FILE` | Also write the JSON report to `FILE`. Keep it outside the repository so it is never published. |
| `--work-root DIR` | Create the temporary work directory inside an existing `DIR` (default: system temp). |
| `--timeout SECONDS` | Stop the child after this long. The default is 300 seconds. |
| `--show-child-stderr` | Print the child's stderr for debugging. It contains synthetic data only, but it is **not** redacted. |

The command does not accept a database or connector option. Run it as often as you like. Each run
starts from a new empty store. Reruns cannot see each other's data.

| Exit | Meaning |
|---|---|
| 0 | Every gate passed. |
| 1 | A behavior gate failed. The report names it and gives a code-written reason. |
| 2 | Refused to start: unsafe configuration, a non-empty work directory, or missing backend dependencies. |
| 3 | Rehearsal error, timeout, missing report, or the work directory was not removed. |

## Isolation

- `scripts/rehearse_pilot.py` never imports the application. It creates a new empty temporary
  directory and starts `python -m app.pilot` there.
  - The child's environment is built from nothing. It holds only `PATH` (the OS default), `HOME` (a
    separate disposable home directory), `PYTHONPATH` (`backend/`), `PYTHONNOUSERSITE=1`, `PYTHONDONTWRITEBYTECODE=1`,
    `PYTHONUTF8=1`, `TZ=UTC` and `PILOT_REHEARSAL_WORKDIR`.
  - Your shell variables, `.env` files, `DATABASE_URL`, provider keys and proxies are never passed in or read.
- Before settings exist, the child (`app/pilot/__main__.py`) checks that its directory is the
  announced one and is empty. It then exports the only accepted configuration (`app/pilot/isolation.py`):
  - SQLite at `<workdir>/pilot.db`, development mode, clinic `pilot-rehearsal`, `CLINIC_TIMEZONE=UTC`;
  - workflows and automation on; staff alerts, phone calls and plugins off.
- `isolation.check` fails closed (exit 2, setting names only, never values) when any of these hold:
  - `DATABASE_URL` is set, or the database file already exists or lies outside the work directory;
  - a staff token or OIDC is configured;
  - any credential- or endpoint-looking setting is set (tokens, keys, SIDs, hosts, URLs, senders).
    The match is by name, so it also covers settings added later.
- `ANTHROPIC_BASE_URL` and `OPENAI_BASE_URL` point at a closed local port. An accidental provider
  client would fail locally.
- Models are scripted ports (`app/pilot/scripted.py`). They react to the real tool results, so
  slots and appointment IDs come from the application.
- The only connector used is `sandbox.message`. The integration hub's HTTP client is a transport
  that refuses every request.
- The work directory and its database are deleted when the run ends. The launcher reports
  `work_directory_removed` and exits 3 if removal failed.
  The separate child home is deleted too; interpreter or CPU-emulation caches cannot populate
  the rehearsal directory before its empty-directory check.

To exercise the same journey against a built Linux backend image:

```bash
docker build --platform linux/amd64 -t voice-agent-release-backend backend
python3 scripts/check_pilot_container.py
```

Run those commands from the repository root. The check mounts only the launcher, uses application
code and dependencies from the image, disables networking, and uses disposable temporary storage.
It supplies the installed `/app` code location to the launcher because image and checkout layouts
differ. It does not enter the production lifespan or contact a real provider.
The currently pinned backend base targets `linux/amd64`; this check requests that platform explicitly.
Native ARM images remain unverified. Each check names its own container and removes it on completion,
failure or timeout. `--timeout` defaults to 360 seconds. Failed checks print a redacted rehearsal
report when available; `--show-container-stderr` adds unredacted startup/debug stderr.

## What the journey drives

Everything runs through actual application routes and services. Fictional seed data comes from
the normal seed fixtures (`app.db.seed`) via the real startup checks. Staff identities are
enrolled through the same store the `app.workflows.cli` admin command uses. No appointment, job or
completion row is written directly.

The runtime claim is the `RuntimeOwner` used in production. Each runtime phase has its own claim,
EHR adapter, workflow service, automation worker and session cache over the same store. The
FastAPI lifespan is not entered, because it would start real models and a real-clock poller.

| Gate | Evidence it requires |
|---|---|
| `disposable_synthetic_setup` | Real startup checks seeded a new store. No sessions, tickets or runtime claim existed. Personal staff identities are enrolled; one is revoked. |
| `booking_read_back_before_commit` | `POST /chat/sessions/{id}/messages`: the patient is verified and the code-written read-back is in the reply. The slot is held, the ledger is empty, and the EHR is unchanged. |
| `single_active_runtime` | The active runtime owns the store. A second `RuntimeOwner.acquire()` is refused. |
| `booking_confirmed_after_restart` | A fresh runtime restores the session from storage. The caller's "yes" books exactly one appointment. The ledger entry is `verified`. An EHR read-back matches the patient, doctor and start. The hold is released. |
| `reminder_approval_bound_to_appointment` | Through `/staff/workflows*` with personal bearer tokens: a consented `sandbox.message` reminder for the booked appointment.<br>Refused without side effects: auditor approval (403), another clinic scheduling (404), sending the scheduled job by hand (409), and binding another patient's reminder to this appointment (422).<br>The approval is bound to the exact content revision. The job's evidence equals the booked appointment. Nothing is dispatched before it is due. |
| `escalation_ticket_created` | "Could I speak to someone…" creates an open callback ticket for the verified patient with no model call. |
| `session_and_task_state_survive_restart` | Another fresh runtime restores the transcript, verified ledger and ticket. The task is still approved and its job is still scheduled. The caller cannot see staff-only tasks. |
| `reminder_delivered_once_after_restart` | The workflow clock reaches the due time. The real automation worker runs the job once. A second sweep runs nothing. The workflow has a `sandbox`/`sandboxed` receipt and exactly one `execution_started` and one `execution_completed` event. |
| `unauthorized_queue_actions_refused` | Acknowledging the ticket with no credentials (401), a revoked identity (401), an auditor (403) or another clinic (404) changes nothing and writes no acknowledgement audit. |
| `staff_acknowledgement_audited` | The personal operator lists and acknowledges the ticket. `acknowledged_by` is that identity. `staff_queue_events` holds exactly that read and acknowledgement. No session credential appears in the responses. |
| `report_redaction` | Always runs. It scans the report, including JSON-escaped content, and `app.*` logs at INFO and above for every session ID, staff token, utterance, reply, read-back, reminder text, recipient and patient name or date of birth used. Records use the production JSON formatter, including structured `extra` fields. Failed reports scrub known sensitive values before output. Library logs outside `app.*` are not covered by this gate. |

After a failed gate, the remaining journey gates are reported as `not_run`.

## Report

The JSON report on stdout has these fields:
- `result` (`pass`, `fail`, `refused` or `error`) and `synthetic_only: true`;
- `scope`, `run_id`, `started_at`;
- `model.provider` (`pilot-scripted`) with call counts per role;
- `gates`, each with `status` and either `evidence` (IDs, counts, statuses, booleans) or a `reason`;
- `not_validated` and `portability_limits`;
- `launcher`, the isolation facts added by the launcher.

The report never contains session bearer IDs, staff tokens, provider keys, caller utterances,
assistant replies or message bodies. Application logs are captured in memory, scanned and discarded.

## Tests

`backend/tests/test_pilot_rehearsal.py` checks the rehearsal itself:
- two launcher runs from a hostile caller environment (decoy `.env`, `DATABASE_URL`, provider keys,
  staff token) both pass, both start at `ESC-0001`, leak no decoys and remove their directories;
- the child refuses a missing work-directory marker, a non-empty directory, or a live connector setting;
- unsafe in-process settings refuse before any data is created;
- an uncertain provider result leaves one `uncertain` job and one execution start, never a replay;
- an application change that logs a session ID fails `report_redaction` while the report stays clean;
- deliberate breakage fails the matching gate, while every earlier gate still passes:
  - dropped turn persistence fails `booking_confirmed_after_restart`;
  - auditors allowed to approve fails `reminder_approval_bound_to_appointment`;
  - an uncertain provider fails `reminder_delivered_once_after_restart`;
  - revoked tokens still authenticating fails `unauthorized_queue_actions_refused`;
  - a suppressed queue audit fails `staff_acknowledgement_audited`.

```bash
uv run pytest -q tests/test_pilot_rehearsal.py
```

## Limits

- SQLite only. Postgres application storage, containers and migrations of existing data need the
  coordinator's Postgres and container checks.
- Not validated: strong patient authentication, live models, vendor EHR/FHIR, real message delivery
  and callbacks, voice and telephony, crash recovery of a held runtime claim, and same-business
  active-active (unsupported).
- The reminder due time is reached by moving the workflow clock forward five minutes. Booking
  times depend on the seeded schedule relative to the current date.
- Runtimes are composed in-process from the application's services rather than through the
  FastAPI lifespan. The launcher's child process is the boundary for settings and global state.
