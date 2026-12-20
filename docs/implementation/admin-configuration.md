# Admin configuration and client view

The running app provides `/admin` for an enrolled business admin and `/client` for chat
and voice. `/` continues to serve the same client component. See the
[setup guide](../admin-configuration.md) and [selected architecture](../architecture/admin-agent/design.md).

## Interface changes

### Navigation and access

| Before | After |
|---|---|
| Client experience at `/` only | The same client component is also available at `/client`. |
| No configuration workspace | `/admin` has a branded sign-in and configuration workspace. |
| Workbench navigation had no setup link | Known admins see Agent setup in the workbench; the admin workspace includes it as its current tab. Visitor pages retain their caller-only header. |
| No configuration sign-in flow | Personal admin or enrolled OIDC bearer access, page-memory credentials, denied/loading/error states, and sign-in clearing on workspace navigation. |

### Configuration and feedback

| Before | After |
|---|---|
| Greeting and model default required server edits | Bounded welcome text and default-model fields, with effective role routing shown read-only. |
| Voice behavior required server edits | Cartesia voice ID, idle timeout, progress acknowledgement and pause controls, plus expandable end-of-turn settings. |
| No visible configuration status/history | Credential-presence badges, read-only speech/model settings and the recent revision history. Badges explicitly do not verify access or credits. |
| No editor save lifecycle | Dirty-state feedback, save progress, saved revision, preserved stale edits and an explicit discard/reload action. |
| No apply semantics in the UI | Saves apply to new conversations; existing conversations retain their captured settings. |

### Layout and controls

| Before | After |
|---|---|
| No admin layout | Two-column editor/sidebar on desktop, with a single-column layout on narrow screens. |
| No admin surfaces | Scoped cards with soft shadows, rounded inputs and the existing green/cream palette. |
| No admin form controls | Associated labels, visible focus rings, native form validation, busy/disabled states and optional advanced controls. |
| No admin mobile typography | Sixteen-pixel inputs on phones, wrapped headings, tabular revisions/timestamps and responsive navigation. |
| No persistent save context | A save bar reports draft state and stays visible on wide screens. |

## Behavior verified

Final automated checks: **1257 backend tests passed, 3 live-FHIR tests skipped**, including
16 contracts against a disposable real Postgres instance; **80 frontend tests** and
**21 script tests** passed. Ruff, ESLint, TypeScript/Next production build and actionlint
passed. The isolated scripted pilot passed all 11 gates. Fresh amd64 backend and clinic/
school frontend images passed SQLite, Postgres and two-business production smokes; the
two-business check now includes the admin and client pages for both profiles.

The event-loop regression also fails as expected when its offload helper is replaced
with inline execution. Initial failed runs found outdated voice test doubles, an extra
readiness error when the database was already unavailable, and a TypeScript parameter
property unsupported by the Node strip-only test runner. These were corrected before
the final checks above. No existing baseline fixture was changed.

- Backend configuration tests cover authorization, active membership, clinic scope,
  extra-field and non-finite input refusal, provider-key removal, canonical model names,
  immutable saved profiles, legacy reloads, model provenance, captured TTS voice and CAS.
- A regression checks that configuration writes run off the voice event loop.
- Real Postgres contracts cover two simultaneous admin saves and the single audit row.
- Browser checks exercised personal-admin sign-in, a stale save retaining edits, explicit
  reload, a successful revision, the configured greeting in a new client conversation,
  navigation clearing admin sign-in, and no credential entries in local storage.
- Temporary greeting changes were restored to the original default. The selected model
  stayed `openai:gpt-5.4-mini` throughout live verification.
- Generated test speech passed through local LiveKit and real Deepgram transcription to
  a rule-based human handoff. The synthetic callback ticket was resolved after the test.
  The refreshed browser TTS endpoint returned HTTP 200, `audio/mpeg`, 146748 bytes and
  `Cache-Control: no-store` using real Cartesia. No physical microphone or phone was used.
- Microphone input was stopped and the temporary synthetic-media override was restored.

## Visual evidence

The shared preview rendered the desktop editor. Its snapshot helper then timed out twice
on mobile, so Aside was used for the fallback check. Browser DOM checks at 390 and 320 CSS
pixels found no horizontal overflow. Saved viewport captures are in ignored
`dist/admin-ui/admin-1280.png`, `admin-390.png`, and `admin-320.png`; they contain no
credentials. Images use the browser's device pixel ratio and are not one physical pixel
per CSS pixel. Full-page stitching produced repeated viewport content and is not treated
as visual evidence. A fallback heading locator also failed; no full-page or complete
mobile control inspection is claimed from that helper.

## Limits

Real AI answers, booking conversations and AI drafts remain blocked by the user's chosen
OpenAI account's exhausted credits. No alternate model was used. Credential presence is
not a quota check. Live vendor FHIR, OIDC enrollment/login, SMS/email/calendar delivery,
SIP calling and physical devices were not validated by this increment.

The UI does not edit credentials, business/store identity, clinical policy, staff roles,
plugins, read-back requirements or safety prompts. Staff drafts and deployment settings
remain server-managed. Legacy sessions acquire an environment-based pin on their next
successful ordinary persistence; rejected session writes retain their previous limits.
Hosted CI is unobserved. Container tests use synthetic records and disabled external egress.

## Independent review and corrections

Claude Opus 5.5 found no blocking security or correctness defect in the
[implementation review](t3-thread://v2/915d6db7-1101-49e9-81d7-95a7cf696fd5/thread:delegated-task:command%3Amcp%3A596f2394-553f-45d6-b05e-96d80a1ae9ea%3Adelegate-task%3A01ce05f9-9fd1-4bd9-a61e-e824d3fbc82b).
Root addressed the following findings without changing configuration authority:

- New-session configuration capture now precedes the cache lock. A concurrency regression
  proves a slow configuration read does not block a cached conversation lookup.
- Async voice start/stop resolve sessions off the voice event loop, with a regression.
- Whitespace-only speech credentials are not reported as configured for voice output.
- Admin authentication storage failures and new-session storage failures return safe 503
  responses. LiveKit's whole-second idle backstop rounds positive fractions up to one second.
- A local OIDC enrollment test confirms that its actor retains the active staff membership
  identity. Real OIDC login remains unverified.

Readiness-based load balancers can block the repair UI when a model becomes unavailable;
the setup guide now requires separate authenticated management access or server-side
credential restoration. New roles added by later releases require a new conversation.
Custom greetings are trusted admin-authored public copy and become conversation history.
Stale edits remain visible until the user explicitly discards/reloads them.

After these corrections, the full backend run passed **1263 tests with 3 live-FHIR skips**,
including the same 16 real Postgres contracts. The six new regressions passed, and the
rebuilt backend passed all three production smokes again. All 21 script tests, Ruff,
actionlint and release checks passed. Frontend code/CSS was unchanged from its 80-test
and production-build pass and the saved viewport captures. Live-provider checks were
performed on the original feature candidate; the small backend corrections were checked
by the final regressions and rebuilt container runs.

The local app runs on frontend port 3000, backend port 8100 and development LiveKit port
7880. The unrelated application already listening on port 8000 was left running. An
initial local admin credential was saved in ignored `backend/data/admin-access.json`
with mode 0600; its value is never included in source, reports or chat.
