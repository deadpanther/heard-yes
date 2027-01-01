# Business profiles

Each backend serves one business, chosen by `BUSINESS_PROFILE`. [The multi-business stack](multi-business.md) can host several isolated backends behind one HTTPS gateway. Six profiles ship. Every starter uses fictional data:

| Profile | Business | Booking store | Callers verified by | Workflow roles |
|---|---|---|---|---|
| `clinic` (default) | Meridian Health, a multi-specialty clinic | SQLite mock or HL7 FHIR R4 | name and date of birth | all installed workflow roles, including refills, records and results |
  | `salon` | Lumen Salon, a hair and beauty salon (demo) | SQLite mock only | name and the 10-digit phone number on file | intake, messages, billing questions, salon knowledge |
| `restaurant` | Juniper Table | SQLite mock only | adult contact name and phone | reservation requests, private dining/event intake, messages, billing, public information, waitlist |
 `bar` | Lantern Social | SQLite mock only | adult contact name and phone | host reservation requests, event intake, messages, billing, venue information, waitlist |
| `school` | Cedar Grove School | SQLite mock only | adult visitor name and phone | admissions visits, campus tours, family meetings, administrative requests |
| `university` | Northbridge University | SQLite mock only | visitor name and phone | admissions advising, tours, student-services appointments, administrative requests |

## Hospitality and education scope

Restaurant and bar bookings reserve **one staff member's appointment slot** for a reservation request
or event discussion. Staff confirm actual tables, party capacity, seating, admission and deposits.
Party size and preferences can be recorded as intake answers; the booking engine does not allocate
tables or validate party capacity. There is no POS, payment, ticketing or alcohol-sale integration.
Code-written read-backs and outcomes state these appointment boundaries, so they remain audible
even when a model supplies the surrounding reply.
Staff check applicable venue entry rules and ID in person; phone matching is not age verification.
Food ingredients and cross-contact questions go to staff, without an allergen-free guarantee.

School and university profiles support public information and administrative appointments for the
contact whose record is verified. A phone match proves neither guardianship nor access to student
records. Pupil pickup, safeguarding, attendance, grades, transcripts, financial-aid decisions and
enrollment changes require the institution's authorized processes. There is no SIS/LMS integration,
parent/guardian authorization, admissions decision engine or enrollment execution. Demo birthdays
exist only because the legacy SQLite schema requires them; these profiles verify by phone.

Each starter has supervisor, scheduling, intake, communications, billing, knowledge and waitlist
agents. The staff catalog and workbench show the profile's request kinds, and the server rejects
disabled kinds even when called directly. Clinical chart endpoints are unavailable outside a clinic.
Staff messages retain exact-revision approval, consent, opt-out and suppression checks.
Previously saved task kinds disabled by a non-clinical profile remain in the database, but are
hidden from that profile's API and cannot execute. Inspect/export such work before upgrading an
older non-clinical installation that used the unrestricted staff workflows.

## Run another starter

```sh
cd backend
BUSINESS_PROFILE=restaurant DATABASE_PATH=data/restaurant.db uv run uvicorn app.main:app
cd ../frontend
NEXT_PUBLIC_BUSINESS_PROFILE=restaurant npm run dev
```

Use `bar`, `school` or `university` in both places to select another starter. For all four, the
synthetic contact is **Alex Morgan, 415 555 0142**. Ask for a host appointment, campus tour or
advising visit. Public questions need no identity; existing booking records and changes need the
contact check and a later confirmation. Use separate databases and matching frontend build args.
The [example deployment manifest](../deploy/businesses.example.json) includes all six profiles.

All installed profiles also support [offline export and compilation](offline-business-packs.md):

```sh
uv run --locked --project backend python scripts/business_pack.py export university --output /tmp/university-pack
```

## What is shared and what a profile changes

These parts are written once and used by every profile:

- voice;
- triage and routing;
- the two-step consent for every change, with read-backs written by code and a "yes" required on the following turn;
- the reply verifier, which checks claims against the booking ledger;
- escalation and the 911 and 988 safety lines;
- staff workflows, approvals and connectors.

The consent and verification rules sit in one prompt template (`app/agent/prompts.py`, the triage prompt in `app/agent/triage.py`, and `role_prompt` in `app/agent/registry.py`), so they cannot drift apart between businesses.

A profile (`app/profiles/<name>.py`, a `BusinessProfile`) supplies:

- **Name and description.** These are used in the greeting and the prompts.
- **Prompt sections.** These are the domain sentences inside the shared prompts: what needs staff, which facts can be answered, safety wording, example reasons, and the triage rules for urgency and for when a human is needed. All 22 sections are required. Startup fails if one is missing.
- **Words.** These are ordered regex replacements applied to text that code writes: prompts, tool descriptions, read-backs, confirmations, system notes and canned replies. For example, `doctor` becomes `stylist`, `patient` becomes `client`, and "Doctor Chen" becomes "Chen". Replacements never touch identifiers such as `verify_patient` or `get_clinic_info` (there is no word boundary inside them), and never touch what callers say.
- **Roles.** These are the workflow roles callers can reach. Supervisor and scheduling always exist. Triage intents for other roles fall back to the supervisor.
- **Identity factor.** `dob` or `phone`. The verify tool's input changes to match. Phone matching needs exactly one record with that name whose last 10 digits match.
- **Provider title.** `"Doctor"`, or empty when providers go by name alone. Without a title, the verifier recognizes provider names from the directory, so a claim naming the wrong stylist is still caught.
- **Hidden fields.** These are tool inputs and result fields the business doesn't use, such as insurance.
- **Facts, policies and arrival times.** These are what `get_clinic_info` returns.
- **Visit preparation.** Every physical location needs an address plus nonempty `arrival` and `what_to_bring` policies, or a virtual location needs `how_to_join`. Profile construction rejects incomplete preparation before appointments can be served.
- **Mock data.** The directory, customers and visit reasons that seed the SQLite store.

The clinic profile wraps the original data and sections. `tests/fixtures/clinic_baseline.json` is a capture taken before profiles existed: prompts, tool definitions, system notes, triage inputs and replies of scripted flows on a fixed date. `tests/test_business_profiles.py` requires the clinic to reproduce it byte for byte. Regenerate it with `uv run python -m tests.profile_baseline` only for an intended clinic change.

## Run the salon demo

```bash
cd backend
BUSINESS_PROFILE=salon DATABASE_PATH=data/salon.db uv run uvicorn app.main:app
cd ../frontend
NEXT_PUBLIC_BUSINESS_PROFILE=salon npm run dev
```

With Docker Compose, set `BUSINESS_PROFILE=salon` in `backend/.env`, and in the shell or root `.env` for the frontend build argument. Also use a separate `DATABASE_PATH`. A database belongs to one business: startup refuses a clinic database under the salon profile, and the reverse.

Try "I'd like a balayage with Ana on Saturday. I'm Emma Wilson, 415 555 0142."

## Add a profile

1. Use `service_business.service_profile` for another administrative starter, or copy `app/profiles/salon.py` for a different domain. Fill in every prompt section, the word list, the roles, the identity factor, the facts and the mock data. Each provider is a dict like the salon's stylists. `specialty` is the service, and `doctor_time` holds the weekly blocks.
2. Add its ID to the stdlib-only `app/profile_ids.py`, register it in `profiles()` in `app/profiles/__init__.py`, and add branding in `frontend/src/lib/brand.ts`. Startup/export and the deployment generator use this ID catalog; a frontend parity test checks that every ID has branding.
3. Add tests modeled on `backend/tests/test_salon_profile.py`. They cover:
   - one booking and one cancellation through the runtime, each with its read-back and confirmation;
   - a sweep for the previous business's vocabulary in every reply, prompt, tool definition and model message;
   - a claim that names the wrong provider;
   - identity checks that pass and fail;
   - requests for roles the business doesn't have.

## Known gaps

- Tool names, JSON field names and intent names stay as they are (`search_doctors`, `doc_id`, `refill_request`). Models see them, and might still say "doctor". Only a live evaluation can measure that, and none has run for the salon.
- The triage output schema keeps the clinic's field descriptions. Only the triage prompt changes per profile.
- New profiles run on the SQLite store. A booking adapter for a commercial calendar (Square, Cal.com, Google Calendar as a booking source) is not built yet. The `google.calendar` connector only mirrors appointments.
- Phone verification is weaker than date of birth, because phone numbers are easier to find. Use it only for low-stakes businesses.
- Without a provider title, the verifier recognizes providers by first or last name. A reply that addresses a client who shares a stylist's name ("Ana, you're booked with Marco") can be rejected wrongly. The code-written confirmation is then used, which is safe but less natural.
- Internal staff role identifiers remain shared with the clinic. The workbench uses business branding and only offers the profile's allowed task kinds; new institution-specific staff permissions require a later authorization design.
- Each runtime serves one business. The [stack generator](multi-business.md) provides separate processes, storage, credentials and hostname routing; a shared tenant-enrollment API and same-business active-active workers remain future work.



For a step-by-step example, see the [salon profile walkthrough](salon-walkthrough.md).
