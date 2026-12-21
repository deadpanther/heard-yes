# Changelog

## Unreleased

### Added

- Two connectors in a first-party plugin package, `webhook_connectors`: `slack.webhook` posts an
  approved message to a Slack channel, and `webhook.signed` posts it as a signed JSON event to an
  operator's endpoint, following the Standard Webhooks signature scheme. Both are installed with
  the backend and stay off until `INTEGRATION_PLUGIN_MODULES` names the package.
- Staff queue alerts can use a plugin connector through `STAFF_ALERT_CONNECTOR`. Startup refuses a
  connector that is missing, unconfigured or does not accept the configured recipient.
- Connector SDK 1.1: a handler can raise `ConnectorFailure(uncertain=False)` to report that nothing
  was sent, so the task is marked failed instead of uncertain. Plugins written for 1.0 work unchanged.
- The staff workbench lists installed plugin connectors when staff create a message.
- A [connectors guide](docs/connectors.md).

### Limits

The Slack connector was checked against a fake transport only, not a live workspace. Text and email
providers other than the built-in ones cannot be added as plugins yet, because opt-out handling is
tied to the built-in channels.

## 0.1.1 developer preview (2026-12-20)

The project is renamed from Open Front Desk to Heard Yes, and the repository moves to
`deadpanther/heard-yes`. An unrelated project, `joaquindegroote/openfrontdesk`, already uses the
earlier name for similar software. GitHub redirects the old repository address.

### Changed

- The application name, archive name and default `APP_NAME` are now Heard Yes. The default
  `FHIR_APPOINTMENT_ID_SYSTEM` is now `https://heard-yes.example/fhir/sid/appointment-id`; set it
  explicitly if you created appointments under the earlier default.
- The README opens with what the project does and lists what the offline tests cover.
- The market comparison has a December 20 update.

## 0.1.0 developer preview (2026-12-20)

The first public developer preview, tagged `v0.1.0` and published as a GitHub pre-release
under the name Open Front Desk.
It is source only: no hosted service, container image or package is published. No live-provider
acceptance is claimed, and the three unfamiliar-developer quickstart walkthroughs in the
[launch plan](docs/open-source-launch-plan.md) have not been run. The independent connector SDK
has its own API version and is installed from source.

### Added

- A voice provider boundary: `VOICE_STT_PROVIDER` and `VOICE_TTS_PROVIDER` select the built-in
  Deepgram and Cartesia adapters or an operator's own by `package.module:factory`. Startup refuses
  a provider that cannot be loaded, and readiness names only the selected provider's settings.
- A voice providers guide with the adapter contract and a dated review of recent voice developments.
- A keyless, disposable caller demo with prerequisite and port checks, owned-process cleanup
  and an HTTP smoke check for booking and cancellation after confirmation.
- A local unprivileged Linux/amd64 verifier using a read-only source snapshot, pinned toolchain,
  lifecycle tests and measured source-preservation checks.
- Contributor navigation, an architecture walkthrough, review guidance and five starter issues.
- A code of conduct with a private reporting address,
  with the repository owner responsible for monitoring and response.
- Authenticated owner overview, full-history private callback search and revisioned handover
  with separate acceptance.
- Personal-admin team enrollment, local credential rotation and revocation with last-admin protection.
- Source-enforced local provider duration, buffers, weekly windows and date exceptions.
- Safe worker-local provider observations, scripted configuration previews, history and restore
  as a new revision.
- Synthetic owner acceptance, PostgreSQL contracts, routed mobile checks and Linux container rehearsals.

### Fixed

- Callback priority ordering before paging, including urgent requests beyond the former load limit.
- A repeated question erasing the heard-turn evidence for a newly named booking read-back.
- Narrow-screen owner navigation overflow and disposable preview cleanup after SIGTERM.
- Booking-policy occupancy reads across a provider's full history. Bounded reads preserve
  both appointments' buffers and appointments spanning a search window.

### Dependencies

- Next.js 16.5.3, which carries upstream security fixes, with cryptography 51.0.1, openai 3.72.0,
  twilio 9.14.1 and livekit-client 2.26.3. These were checked by the offline suites and the
  keyless demo, not against live providers.

### Limits

Scripted Demo replies are not AI or live-provider evidence. Local provider controls do not
constitute an independent multi-service catalog. Google Calendar remains an approved mirror.
One active backend worker is supported per business. Live voice, vendor EHR integration,
patient authentication and clinical acceptance retain their separate deployment gates.

See the [owner validation record](docs/implementation/owner-release-validation.md),
[feature roadmap](docs/owner-feature-roadmap.md) and [public release procedure](docs/release.md).
