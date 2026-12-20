# Local booking administration (O09/O10)

## Usage and data shape (implementation sketch)

An active personal admin signs in to the standalone `BookingSettings` panel, chooses a provider,
loads revision 0 (the source defaults), edits its duration, prep/cleanup buffers and bookable windows,
then saves using that revision. Staff/shared operator credentials do not grant this authority.
Public business opening-hours text remains descriptive; it never controls booking availability.
The parent release wires the page, navigation and same-origin proxy.

`GET /staff/booking-settings` returns local provider choices, the runtime clinic timezone and source
support. `GET /staff/booking-settings/{provider_id}` returns that provider's current policy, revision,
audit metadata and recent revision metadata. For the seeded provider `DOC-002` (James Okafor,
Family Medicine, normally 20 minutes at Northside Clinic), an admin can save the following 30-minute
policy when the runtime clinic timezone is `America/Los_Angeles`. `POST` to that provider path accepts:

```json
{
  "base_revision": 0,
  "policy": {
    "timezone": "America/Los_Angeles",
    "duration_minutes": 30,
    "buffer_before_minutes": 10,
    "buffer_after_minutes": 5,
    "weekly_windows": [
      {"day": "mon", "start": "09:00", "end": "17:00", "location": "Northside Clinic"}
    ],
    "exceptions": [
      {"kind": "closed", "date": "2026-12-25"},
      {"kind": "hours", "date": "2026-12-24", "windows": [
        {"start": "10:00", "end": "13:00", "location": "Northside Clinic"}
      ]},
      {"kind": "time_off", "date": "2026-12-24", "start": "11:00", "end": "12:00"}
    ]
  }
}
```

Location values must be one of that provider's source locations. Empty weekly windows close a
provider normally; a dated hours override can still open a particular date. A closed date replaces
all weekly windows. A dated hours override replaces, rather than extends, that day's weekly hours.
Time off subtracts from the date's effective windows at every location. There is at most one closed
or hours override per date. Closed days cannot also contain hours or time off; duplicate and
overlapping windows/time-off intervals are refused, including overlaps across locations.

## Scheduling contract

The source supports **one service/duration per provider**, identified by its existing specialty.
There is no independent multi-service catalog or new service tool argument. Location eligibility
and provider/service identity remain those of the source directory. A window selects one of those
locations; this release does not enroll new providers or locations.

Policies are immutable revisions in `booking_policy_revisions` beside the canonical local SQLite
EHR, even when application identities/workflows use Postgres. Saves serialize with local bookings
and compare revisions, while holding the application writer lock to recheck active admin membership.
The audit consists of business/provider/revision, validated policy, personal actor ID and UTC save
time; there are no patient details, credentials or free-text time-off reasons. Source defaults and
existing appointments are never rewritten to save a policy.

With no saved policy, the original SQLite availability generation is unchanged, including seeded
clinic fixtures. After a save, candidates start at window start plus the before buffer, on a grid
of the service duration. Their complete occupied interval (before + service + after) must fit one
window and avoid time off. Existing non-cancelled appointments block their actual start/end,
expanded by the current policy's buffers; their stored duration, location and status stay intact.
A candidate's buffers must also clear those expanded occupied intervals. Touching boundaries are
allowed. Changing buffers is prospective scheduling authority, not an appointment rewrite.

Availability and book/reschedule read the policy from the same local source. Book/reschedule
recheck inside their SQLite write transaction, so a stale offer whose duration, location, hours,
exception or buffer fit changed is refused; a still-valid offer can remain usable. Failed
rescheduling must roll back its provisional cancellation. Holds do not grant an exception to this
final check. The port’s weekly-only directory cannot represent dated exceptions; when a policy has
exceptions, it leaves `weekly_hours` unknown so the agent uses date-specific availability rather
than mislabelling exceptional open or closed days. The admin API still returns the full weekly
policy and exceptions. No provider calls or patient writes occur during configuration saves.

All dates/times are naive clinic wall clock: strict `YYYY-MM-DD` and minute-only `HH:MM`, no offsets,
seconds, overnight windows or per-provider timezone conversions. The policy timezone must equal
`CLINIC_TIMEZONE` (a valid IANA zone), or `server-local` when unset. The panel labels that fallback.
A saved policy with a different runtime timezone blocks local scheduling until an admin reviews and
saves a replacement in the runtime zone. Durations are wall-clock minutes, as in the existing
adapter; this does not introduce UTC/DST appointment migration or disambiguation.

For `EHR_BACKEND=fhir`, the catalog returns `kind: unsupported` and explains that the EHR is
authoritative; provider policy reads/writes return a refusal. No local settings are saved or used.

## UI and integration

`BookingSettings` owns its credential in page memory and clears it on sign-out/unmount. It has no
header or route. Import its scoped `bookingSettings.css` with the component and mount it on the
owner booking page. The client calls `/api/staff/booking-settings` and the encoded provider path;
the parent must allow GET/POST for those paths through the existing protected proxy. The backend
router is registered in `main.py`. This unit does not change header, common proxy, callback, auth,
team, shared roadmap or FHIR adapter files.

A conflict or uncertain save preserves the draft and blocks another save until reload. Reloading
latest offers a comparison by revision and an explicit choice: use latest values or keep the old
draft for review against the new base. No automatic retry overwrites another admin's work.

## Verification commands

From `backend`, run `uv run --frozen pytest -q tests/test_booking_policy.py` for the real SQLite
adapter/service/API coverage (including no-policy compatibility, duration, both buffer edges,
existing occupancy, exceptional hours/closed days/time off, location changes, stale offers and
atomic failed rescheduling). `tests/test_booking_policy_postgres.py` reuses the existing disposable
Postgres fixture and is included when the release Postgres harness supplies `TEST_POSTGRES_DSN`
and `TEST_POSTGRES_ADMIN_DSN`. It proves identities stay in PG while provider/policy/appointment
reads and writes use the canonical SQLite source, including concurrent revision conflicts.

From `frontend`, `npm test`, `npm run lint` and `npm run build` cover the typed client, editor
recovery transitions, real component markup and the production compiler. The DOM interaction
exercise uses a disposable dependency installation, without modifying the app's dependencies:

```sh
npm install --no-save --package-lock=false --prefix /tmp/ofd-booking-policy-dom happy-dom@20.8.4
node --experimental-strip-types tests/bookingSettingsInteraction.mjs /tmp/ofd-booking-policy-dom/package.json
```

It drives the real React component through sign-in, a duration/closed-day save, stale and uncertain
save recovery, dirty provider-switch refusal, forbidden-access recovery, FHIR read-only mode,
sign-out and late-response isolation. Transport is synthetic; backend write behavior is separately
proved through the real adapter and ASGI routes. It is not a browser layout or live-provider claim.
The parent must verify navigation, CSS layout and the same-origin proxy after mounting the panel.
