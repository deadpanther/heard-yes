# Changelog

## Unreleased developer preview

This section describes work prepared for the first application developer preview. No public
application release or live-provider acceptance is claimed. The independent connector SDK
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
- Contributor navigation, an architecture walkthrough, review guidance and starter-issue drafts.
- A code of conduct using an existing project-maintainer address for private reports,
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

### Limits

Scripted Demo replies are not AI or live-provider evidence. Local provider controls do not
constitute an independent multi-service catalog. Google Calendar remains an approved mirror.
One active backend worker is supported per business. Live voice, vendor EHR integration,
patient authentication and clinical acceptance retain their separate deployment gates.

See the [owner validation record](docs/implementation/owner-release-validation.md),
[feature roadmap](docs/owner-feature-roadmap.md) and [public release procedure](docs/release.md).
