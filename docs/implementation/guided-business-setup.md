# Guided business setup implementation

The user found the voice-first admin panel confusing and asked for business type, use
case, details and better connections. The replacement is a five-step business setup
with explicit current-workspace boundaries and real runtime effects.

## Experience changes

| Before | After |
|---|---|
| Model and voice IDs were the main form | Business, purpose/knowledge, voice, connections and review steps. |
| No business-type choices | Six installed types, a current-workspace badge and a separate-domain deployment planner. |
| No editable business facts | Name, description, website, public contacts, hours, services and FAQs, with captured per-conversation data. |
| No use-case focus | Reviewed, domain-compatible primary purposes; unavailable workflows stay disabled. |
| Business edits did not reach the client | New-session name, introduction, default welcome, title, agent context and information-tool facts use published setup. |
| Technical voice tuning was always prominent | Welcome and pacing presets first; technical model/voice/EOT settings in advanced controls. |
| Only generic service-presence badges | Actual connector cards with server prerequisite state, workspace restrictions, setup fields, declared permissions and destinations. |
| No workspace connection controls | Persisted negative restrictions, checked fresh at catalog/dispatch; older approved tasks can be blocked before sending. |
| No setup-plan export/import | Admin-only ZIP with a compatible isolated-stack manifest, blank credentials, importable business details and operator instructions. |
| A single technical screen | Numbered navigation, draft summary, native focus-contained dialogs, explicit save/reload, a review screen, responsive cards and compact mobile chrome. |

## Scope and safeguards

Business type, clinic ID, data binding, clinical permissions and provider credentials do
not change through business facts. Other types require separate deployments; exporting
a plan does not activate one. Current workspace records are not rewritten. Public hours
and services do not change record-system availability or appointment locations.

Primary purpose is conversation focus, not a new authority grant or a tool-permission
editor. Administrative facts are framed as data beneath host safety rules. Existing
greetings/prompts remain unchanged when no business setup is published. Outgoing-call
identity verification remains code-owned.

Connector preferences can restrict host-configured channels but cannot configure a
missing provider, install code, enable clinical eRx or bypass consent/approval/opt-outs.
Dispatches already underway cannot be recalled. Declared plugin permissions are not an
OS/network sandbox. Legacy client saves preserve newly introduced optional fields.

## Evidence and limits

Focused tests cover all six default profiles, unsafe details, pinned metadata, primary
focus, public facts, client compatibility, real stack-generator compatibility, admin
download scope, fresh connector restrictions and a blocked older approved request.
The real Postgres contract now round-trips nested business facts and connection policy.

An existing salon waitlist wording test failed with date-dependent seeded appointments.
The failure was reproduced on base `8292e71` in an isolated archive. That test now clears
the verified test customer’s random visits before checking offer wording. Production
waitlist logic and the existing baseline fixture were not changed.

Browser verification uses a fresh synthetic QA store and separate frontend/backend
ports. It published a test business name, website, information focus and public knowledge;
tested SMTP setup guidance/native-dialog dismissal; disabled local preview; opened a
restaurant deployment plan without changing the current healthcare type; and verified
the new client header, introduction and greeting with no staff navigation. The user’s
existing workspace configuration was not modified by those QA saves.

The shared preview snapshot helper timed out twice; Aside supplied desktop captures for
all five steps and 390/320 CSS-pixel viewport checks. Captures are ignored artifacts in
`dist/guided-ui/`. These are viewport captures, not stitched full-page proof. No real
provider connection or live AI answer is claimed from configuration-presence states.

The selected model remained unchanged in live QA. AI tests remain marked blocked by
the known credit issue. Actual OAuth onboarding, credential editing, arbitrary new
domains, automated workspace provisioning and production record-system setup remain
outside this UI. Hosted CI and live vendor/phone/OIDC delivery are unverified.

The final browser fallback verified an actual restaurant-plan download and inspected its
four ZIP entries, including the matching restaurant manifest. The current healthcare
workspace remained unchanged. Final viewport captures cover all five desktop steps and
390/320 CSS-pixel business views after the compact mobile refinement. Setup dialogs use
native dialog focus containment and Escape dismissal. The preview screenshot helper
failed; an initial fallback-script regular-expression escape failed before opening a
tab, and the corrected run completed. No full-page capture is claimed.

Export validation rejects model identifiers containing environment interpolation or
shell syntax before producing the environment template. The bundle copies only the
model identifier and target public defaults, never provider or staff credentials.

Final checks: **1283 backend tests passed with 3 unconfigured live-FHIR skips**, including
the real Postgres contracts; **85 frontend tests**, **21 script tests**, Ruff, ESLint,
TypeScript/Next build, actionlint and the 11-gate scripted pilot passed. Fresh backend
and clinic/school frontend images passed SQLite, Postgres and two-business production
smokes. Frontend viewport captures were refreshed after the mobile refinement.

## Independent review

Claude Opus 5.5 found no proven committed-code blocker in the
[implementation review](t3-thread://v2/915d6db7-1101-49e9-81d7-95a7cf696fd5/thread:delegated-task:command%3Amcp%3A162c6c23-9061-4489-909e-817f19c40d53%3Adelegate-task%3A07f1f91b-3310-496e-9b92-5bb1ab05f6cf).
It found a handoff problem: the running backend predated the final export guard and
outgoing name change. Root refreshed that backend and is verifying the reviewed build.

Root also removed sample phone/services from setup defaults, labelled sample record facts,
prepared publishable repair drafts for mismatched industries and disabled purposes,
made uncertain save results explicit, mapped platform policy-read failures to safe 503,
used the actual default-welcome template, and added a discard confirmation for manual edits.

The earlier phrase “isolated browser QA” referred to the backend/store, not the browser:
Aside used the user’s real browser with owned test tabs. The exported synthetic ZIP also
landed in Downloads; root removed that exact matching file and retained the ignored
evidence copy. A synthetic QA token appeared in an earlier failed-test/tool trace. Its
disposable store and services are removed; it is not a user-workspace credential.
The reviewer ran the full stack-generator CLI on the downloaded manifest, confirming
generation of the Compose, Caddy and environment-template files.

Standalone trusted-code callers constructing their own integration hubs must supply the
workspace policy if they need these preferences enforced; production dispatch is bound
in the app lifespan. Provider credentials/OAuth onboarding, automated workspace activation
and a real non-demo record system remain outside this setup UI.

After review corrections: **1286 backend tests passed with 3 live-FHIR skips**, including
real Postgres; **86 frontend tests**, lint/typecheck/production build and refreshed
SQLite/Postgres/clinic-school production smokes passed. The running backend was refreshed
after the export and outgoing-name changes. A final live check on the user’s admin page
confirmed blank public phone/services, an unsaved-edit leave dialog, retained edits on
Keep editing and cleared sign-in on Discard and leave. That check did not publish data.
The earlier screenshots predate these small review corrections; the final interaction
checks, unit coverage and current production build cover them.
