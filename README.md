# Heard Yes

An open-source front desk for businesses that take appointments, on the phone and in chat. It changes a booking only after it has read the change back and heard the caller's yes on the next turn. It then rereads the record before the assistant may say it worked. MIT licensed and self-hostable.

- **One booking path for voice and chat.** Identity checks and pending changes carry over when a caller switches between typing and talking.
- **Books against a record system.** An optional FHIR R4 adapter connects the same flow to an EHR through SMART Backend Services. Google Calendar is a staff-approved mirror, not a booking source.
- **Staff stay in the loop.** A staff workspace handles callbacks, handover, approvals and recovery when an outcome is uncertain.
- **No account needed to try it.** A keyless demo runs the whole booking flow with scripted replies.

The language model chooses which tool to use. Code owns every booking change.

Six starter profiles ship: clinic, salon, restaurant, bar, school and university. Restaurant and bar starters handle host reservation requests; school and university starters handle public visits and administrative appointments. See [supported scope and limits](docs/business-profiles.md).

The default clinic, Meridian Health, is fictional. Local development uses synthetic records in SQLite. The FHIR adapter is covered by offline contract tests; no vendor EHR has been validated.

## What you need

| To try | You need |
|---|---|
| The scripted demo | Python 3.12 or newer, uv and Node.js. No account and no key. |
| Real typed conversations | One model key: Anthropic or OpenAI. |
| Voice in the browser | LiveKit (its local dev server works) and a Deepgram key. A Cartesia key adds the agent's voice; without it the browser speaks replies. |
| Phone calls | The voice setup with Cartesia, plus a LiveKit phone number or SIP trunk. |

Each provider bills separately. Speech providers are adapters, so you can [use your own](docs/voice-providers.md).

## Run locally

For the keyless caller demo, install Python 3.12 or newer,
[uv](https://docs.astral.sh/uv/) and Node.js 22.18 or newer, then run from the repository root:

```sh
python3 scripts/dev.py
```

Open the printed address. The launcher installs locked dependencies, uses disposable fictional
records and starts both servers on loopback. It preserves existing environment files and data.
Press Ctrl+C to stop its servers and remove its demo records. It uses scripted replies, not AI.
The launcher is verified on macOS ARM and in a local Linux/amd64 container. See the
[platform evidence](docs/implementation/linux-preview-validation.md) for scope and source references.
If servers already use this checkout's dependencies, add `--no-install` and choose unused ports.
Dependency installation otherwise updates `backend/.venv` and `frontend/node_modules`.

Follow the [booking walkthrough and troubleshooting](docs/quickstart.md). Browse the
[docs index](docs/index.md), [architecture walkthrough](docs/architecture.md) and
[first-contribution guide](docs/contributor-workflow.md). Voice and real models are separate setup steps.

For owner/admin access, follow [operator and UI setup](docs/setup-admin-and-ui.md).
In the running app, open `/getting-started` for access help and the guided owner setup path.

### Keep a persistent development installation

Install Python 3.12, [uv](https://docs.astral.sh/uv/), and Node.js 22.18 or newer.

In your first terminal:

```bash
cd backend
test -e .env || cp .env.example .env
uv sync --locked
# Set ANTHROPIC_API_KEY in .env, or choose AGENT_MODEL and its provider's key.
# No key? Set AGENT_MODEL=demo for scripted replies (see "Try it without a key").
uv run fastapi dev app/main.py
```

In a second terminal, from the repository root:

```bash
cd frontend
npm ci
npm run dev
```

Open `http://localhost:3000`. Text chat needs one configured model provider. Voice is optional and needs LiveKit and Deepgram. Cartesia provides optional voice output.

Try "Which dermatologists take Aetna?" or "Find an appointment with Doctor Okafor. I'm Maria Gonzalez, born March 14, 1978."

### Try it without a key

Set `AGENT_MODEL=demo` in `backend/.env`. A rule-based stand-in replaces the language model and drives the real tools. So you still get the read-back, the later yes, identity checks, slot holds, the reply verifier and staff tickets. It is not an AI and says so in the greeting. It understands only a few requests:

- finding providers and open times ("Which dermatologists do you have?", "Anything with Doctor Okafor?");
- booking an offered time ("The first one", then "I'm Maria Gonzalez, born March 14, 1978", then "Yes");
- listing or cancelling appointments;
- locations, hours and parking;
- staff requests such as "I have a question about my bill", which create a ticket.

Moving a visit, specialist request roles and anything free-form need a real model. Startup refuses demo mode when `DEPLOYMENT_MODE=production`.

For a local container deployment, copy `backend/.env.example` to `backend/.env`, set the provider key, then run:

```bash
docker compose up --build
```

Open `http://localhost:3100`. The development containers bind to loopback. For a server with HTTPS and access controls, follow [Deploy on a server](docs/deployment.md).

## What the code handles

- The model chooses tools; Python owns appointment writes and state.
- Each change requires a read-back and a later confirmation from the caller.
- Temporary holds reduce competition between callers. Confirmation rechecks the selected EHR.
- A deterministic verifier rereads completed changes before allowing success claims.
- Rule-based and model-based triage route emergencies and requests for staff help.
- Text and voice share one conversation, including verification and pending changes.
- Sessions and curated patient memory survive restarts in the app database.
- Staff can work escalation tickets through `/staff` and versioned requests through `/workbench`.
- The [owner workspace](docs/owner-workspace.md) at `/overview` connects needs-attention counts to callbacks and recovery, with personal-admin team access, local booking rules, diagnostics and scripted draft previews.
- Admins use a [guided setup](docs/guided-business-setup.md) at `/admin` for business details, use-case focus, public knowledge, voice and connection preferences. Saved conversation settings apply to new sessions in `/client` or `/`; connection restrictions are checked before dispatch. Other business types use isolated workspace plans.
- Specialist roles collect intake, refill, records, referral, billing, results, and monitoring requests for staff review.
- Personal staff tokens or locally enrolled OIDC identities restrict clinical access and approvals by role.
- Reviewed communication connectors support consent, approved revisions, durable receipts, and optional signed Twilio delivery callbacks.
- Opt-in [callback alerts and appointment reminders](docs/operations.md) provide audited acknowledgement, scheduled delivery, channel opt-outs, and explicit uncertain outcomes.
- Optional signed inbound SMS opt-outs suppress shared phone numbers safely, with replay protection and staff-verified resumption.
- An opt-in [medication reconciliation workbench](docs/medication-workbench.md) binds clinician review to versioned medication and allergy evidence.
- SQLite and FHIR adapters implement the same interface. Tests cover both.
- A provider-free [pilot rehearsal](docs/pilot-rehearsal.md) checks booking, restart durability, approved reminders, authorization refusals, and staff acknowledgement through the real application.
- [Connectors](docs/connectors.md) send staff-approved messages by email, text, Slack or a signed webhook, and mirror appointments to a calendar.
- The [public connector SDK](backend/connector_sdk/README.md) provides a versioned installable package, an independent example plugin, and offline contract checks.
- [Google Calendar setup](docs/google-calendar-onboarding.md) supports operator-provisioned refresh credentials and read-only diagnostics.

These checks reduce specific failure modes. They do not establish clinical safety or regulatory compliance.

## Adapt it

Application storage can use SQLite or optional [Postgres](docs/postgres.md). The local EHR stays separate. [Multi-business deployment](docs/multi-business.md) runs isolated clinic, salon, restaurant, bar, school and university services behind one hostname-routing gateway. Each business retains one active worker, with durable production rate budgets and duplicate-runtime protection.

See the [agent and plugin roadmap](docs/agent-platform-roadmap.md) for implementation status and remaining work. The [ecosystem research](docs/ecosystem-research.md) describes related projects and reuse options.

An initial [offline business-pack compiler](docs/offline-business-packs.md) exports metadata for all six profiles and validates form, tool and recipe projections. Its plans are non-executable; the broader [building-block harness](docs/architecture/business-harness/README.md) remains in progress.

| Change | Where to start |
|---|---|
| Business-specific front desks (six starters ship) | [Business profiles](docs/business-profiles.md), `backend/app/profiles/` |
| Clinic locations, hours, policies, and fictional records | `backend/app/agent/clinic.py`, `backend/app/db/seed.py` |
| Prompts, routing, and model providers | `backend/app/agent/`, `backend/.env.example` |
| EHR connection | [FHIR integration and recovery](docs/ehr-integration.md) |
| Voice and turn-taking | `backend/app/voice/`, [runbook](docs/runbook.md) |
| Another speech-to-text or text-to-speech provider | [Voice providers](docs/voice-providers.md), `backend/app/voice/providers.py` |
| Interface and staff queue | `frontend/src/` |
| Medication reconciliation | [Workbench guide](docs/medication-workbench.md) |
| Reviewed installed connectors | [Connector contract and example](backend/app/integrations/README.md) |
| Hosting, backups, upgrades, and access | [Deployment guide](docs/deployment.md) |

Keep the EHR adapter and code that checks consent separate from model prompts when changing the assistant's domain.

## Verify changes

Run offline backend checks:

```bash
cd backend
uv sync --locked
uv run ruff check .
uv run pytest -q
```

From the repository root, run the synthetic pilot journey without provider credentials:

```bash
uv run --locked --project backend python scripts/rehearse_pilot.py
```

The rehearsal uses a disposable SQLite database and scripted models. Its report separates synthetic evidence from the live-provider and real-patient acceptance gates.

Run frontend checks in another terminal:

```bash
cd frontend
npm ci
npm test
npm run lint
npm run build
```

From the repository root, check public-release contents:

```bash
python3 -m unittest discover -s scripts/tests
python3 scripts/check_docs.py
python3 scripts/check_release.py
```

The offline tests use synthetic fixtures and scripted providers. They make no live model or EHR calls. Live conversation evals are separate, bill the configured model provider, and must use the SQLite backend. See [Contributing](CONTRIBUTING.md).

CI runs tests, release file checks, secret scanning, and container smoke tests. See [current validation and launch requirements](docs/production-readiness.md).

## What the tests cover

These are deterministic tests with scripted model output, run offline by `uv run pytest -q`.

| What must not happen | Tests | Where |
|---|---|---|
| A booking change without a yes to a read-back the caller just heard | 31 | `test_consent_heard_turn.py`, `test_rebound_readback.py`, `test_review_consent.py` |
| Acting for a caller who is not verified, or leaking who is on file | 19 | `test_review_identity.py`, `test_verification_handoff.py` |
| The assistant saying a change worked when the record disagrees | 108 | `test_verifier.py`, `test_review_verifier.py`, `test_review_round2_verifier.py` |
| A text message to someone who opted out | 13 | `test_sms_consent.py` |

No results from live model conversations are published yet. `backend/evals/run_golden.py` runs 51 golden cases against a real model on your own provider account.

## Before using real patient data

The included password-protected deployment is suitable for an operator-controlled installation and synthetic demonstrations. Real patient use requires stronger patient and staff authentication, authorization and audit design, tested staff notification, validated clinic rules, provider agreements, and live EHR and voice evaluation. A name and date of birth match is not strong patient authentication.

See [security boundaries](SECURITY.md) and [launch requirements](docs/production-readiness.md). No live vendor EHR validation or clinical safety certification is claimed.

## Contribute and reuse

Read [CONTRIBUTING.md](CONTRIBUTING.md) for setup and pull requests. Report vulnerabilities through the private process in [SECURITY.md](SECURITY.md).

Review ownership and support boundaries are in [MAINTAINERS.md](MAINTAINERS.md).
Community standards and private conduct reporting are in [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md).
[Release notes](CHANGELOG.md) describe the developer preview releases.

The [MIT license](LICENSE) allows use, modification, redistribution, and commercial reuse with its notice retained. Third-party packages, models, and hosted services retain their own licenses and terms. This independent project is not affiliated with or endorsed by an organization with a similar name. It was first published as Open Front Desk and renamed on December 20, 2026, because an unrelated project already uses that name.
