# EHR integration: SQLite mock and HL7 FHIR R4

`backend/app/ehr/` holds the port the agent needs from a clinic's record system and two adapters:

| Backend | Setting | What it is |
|---|---|---|
| `SqliteEhr` | `EHR_BACKEND=sqlite` (default) | The seeded mock EHR in `DATABASE_PATH`. |
| `FhirEhr` | `EHR_BACKEND=fhir` | Any HL7 FHIR R4 (4.0.1) server, with SMART Backend Services auth. |

Both adapters pass the same contract suite (`backend/tests/test_ehr_contract.py`).

**Status:** the text and voice agents use the selected adapter for identity checks, directory and insurance reads, availability, appointment listing, booking, cancellation, rescheduling, and transaction verification. `EHR_BACKEND=fhir` is enabled at startup. No appointment writes fall back to the mock tables.

Startup creates one shared EHR adapter, authenticates by loading its directory, and closes its HTTP connections after voice receivers stop. Sessions, temporary slot holds, patient memory, and staff tickets stay in the app database. FHIR mode creates no mock patients, doctors, or appointments.

**Not yet run against a vendor sandbox** (Epic, Oracle Health, athenahealth and so on). The code follows the published standards, but every vendor needs its own app registration and differs in which searches it supports. Test against the vendor's sandbox before any patient use.

## The port

`app/ehr/port.py`: `EhrPort`.

| Operation | Used for |
|---|---|
| `patients_named(first, last)` | Internal name lookup only; never authorizes record access. |
| `find_patient(first, last, birth_date)`, `patient(id)` | Identity verification and rechecking the verified patient. Exactly one name/DOB match is required. |
| `patient_plan(patient_id)` | "Does she take my insurance?" |
| `practitioners()`, `practitioner(id)` | The directory: specialty, languages, locations, new-patient status. |
| `free_slots(practitioner_id, start, end)` | Availability. Slot holds stay in the app. |
| `appointments(patient_id, since)`, `appointment(id)` | Listing, and the verifier re-reading a change. |
| `has_fulfilled_visit(patient_id, practitioner_id)` | The "not accepting new patients" rule. |
| `book`, `cancel`, `reschedule` | Changes, after the caller's yes. |

Errors are `EhrError`, `SlotUnavailable` and `EhrNotFound`. Their messages are safe to show the model: they never contain patient data.

These stay in the app DB, not the EHR: slot holds, sessions, patient memory and escalation tickets.

## Standards used

| Need | Standard and element |
|---|---|
| Transport | FHIR R4 RESTful API: `application/fhir+json`, `Prefer: return=representation`, OperationOutcome errors. |
| Patient lookup | `POST Patient/_search` with a form body (`family`, `given`, `birthdate`), so names and birth dates never appear in URLs or access logs. Search matches by prefix, so exact names are checked in the adapter. |
| Directory | `PractitionerRole?active=true&_include=PractitionerRole:practitioner&_include=PractitionerRole:location` |
| NPI | `Practitioner.identifier`, system `http://hl7.org/fhir/sid/us-npi` (US Core). |
| Specialty | `PractitionerRole.specialty`, NUCC system `http://nucc.org/provider-taxonomy` (US Core). |
| Languages | `Practitioner.communication` |
| Credentials | `Practitioner.qualification` |
| Accepting new patients | Da Vinci Plan-Net `newpatients` extension, sub-extension `acceptingPatients` (`AcceptingPatientsCS`; `newpt` means yes). Without it the answer is "unknown". |
| Insurance plan | `Coverage?beneficiary=Patient/x&status=active`. Uses the `plan` class (`http://terminology.hl7.org/CodeSystem/coverage-class`), else the payor display. |
| Availability | `Slot?schedule.actor=Practitioner/x&start=ge…&start=lt…&status=free&_include=Slot:schedule`. The location comes from the Schedule's Location actor. |
| Booking | `POST Appointment`, `status=booked`. Participants: Patient, Practitioner and Location, each `status=accepted`. Includes `slot`, `start`/`end` (invariants app-2 and app-3) and `minutesDuration`. |
| Idempotent booking | Conditional create: `If-None-Exist: identifier=<system>|APT-00042`. A retried create after a lost response finds the first booking (`200`) instead of making a second. The match is accepted only if it is the same patient, practitioner and start time. Anything else, such as a reused APT number, fails rather than being reported as booked. |
| Callers' appointment IDs | The APT number lives in `Appointment.identifier` under `FHIR_APPOINTMENT_ID_SYSTEM`, a URI the clinic controls. Lookup uses `identifier=system|value`. FHIR's own ids are opaque. |
| Cancel | `PUT` with `If-Match: W/"<version>"` and `status=cancelled`. `cancelationReason` is `http://terminology.hl7.org/CodeSystem/appointment-cancellation-reason#pat`. On `412` the adapter re-reads and retries once. |
| Reschedule | Book the new slot, then cancel the old appointment. On a cancellation error, re-read the original: if cancelled, keep the new booking; if still booked, cancel the new booking to roll back. If the result cannot be determined or rollback fails, staff review is required. |
| Conflicts | `409`, `412` or `422` on create becomes `SlotUnavailable` ("That slot was just taken"). The adapter checks that the slot is still free before booking, because not every server refuses a double booking itself. |
| Slot ownership | `FHIR_SLOT_MANAGEMENT=server` (default): the EHR marks the Slot busy when it books, as vendor scheduling does. `client`: the adapter first claims the Slot `free` to `busy` with `If-Match` on its version, so of two racing clients only one wins. It frees the Slot when the booking fails or is cancelled. Use `client` for generic stores such as HAPI, which keep a booked Slot `free` and accept a second booking of it. |
| Paging | Follow Bundle `link[relation=next]` within the configured FHIR endpoint, capped at 10 pages. Hitting the cap raises an error; partial results never authorize matching or booking. |
| Times | FHIR instants carry an offset. The adapter converts them to naive clinic time using `CLINIC_TIMEZONE`, at its edge only. |
| Auth | SMART App Launch v2.2 Backend Services, described below. |

### SMART Backend Services

1. **Discovery:** `GET [base]/.well-known/smart-configuration` gives `token_endpoint`.
2. **Client assertion:** a JWT signed **RS384** (RSA key) or **ES384** (P-384 EC key).
   - Header: `alg`, `kid`, `typ: JWT`.
   - Claims: `iss` = `sub` = client id, `aud` = token URL, `exp` 4 minutes ahead (the spec's limit is 5), and a fresh `jti` each time.
3. **Token request:** form POST with `grant_type=client_credentials`, `scope`, `client_assertion_type=urn:ietf:params:oauth:client-assertion-type:jwt-bearer` and `client_assertion`.
4. **Token use:** the access token is cached until 30 seconds before it expires. On a `401` it is dropped and fetched again, once.
5. **Default scopes (SMART v2):**
   - `system/Patient.rs`, `system/Coverage.rs`
   - `system/Practitioner.rs`, `system/PractitionerRole.rs`, `system/Location.rs`
   - `system/Schedule.rs`, `system/Slot.rs`
   - `system/Appointment.crus`: create, read, update and search, but not delete.

## Connecting a FHIR server

1. **Create a key pair.**

   ```bash
   openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048 -out fhir-private.pem
   openssl pkey -in fhir-private.pem -pubout -out fhir-public.pem
   ```

   Keep `fhir-private.pem` out of git and readable only by the backend. A secret manager is better.

2. **Register a backend (system) app with the EHR vendor.** Upload the public key as a JWKS, or host the JWKS at a URL, using the same `kid` you set in `FHIR_KEY_ID`. Request the scopes listed above.

3. **Configure `backend/.env`.**

   ```
   EHR_BACKEND=fhir
   DATABASE_PATH=data/fhir-app.db
   FHIR_BASE_URL=https://<vendor sandbox>/fhir/r4
   FHIR_CLIENT_ID=<client id from the registration>
   FHIR_PRIVATE_KEY_PATH=/run/secrets/fhir-private.pem
   FHIR_KEY_ID=<kid>
   FHIR_APPOINTMENT_ID_SYSTEM=https://<your clinic domain>/fhir/sid/appointment-id
   CLINIC_TIMEZONE=America/New_York
   ```

4. **Use a separate app database for each EHR source.** The source binding includes the backend, FHIR base URL, appointment identifier system, and client ID. Startup refuses to reinterpret saved sessions, patient verification, holds, or memory from another source. An old mock database containing app data cannot be adopted as a FHIR database. Do not delete a FHIR app database to switch settings: it also holds the appointment number counter.

5. **Check the connection.**

   ```bash
   cd backend && uv run python -m app.ehr.cli
   ```

   It discovers SMART, gets a token, reads the directory and a week of slots, and prints counts only.

   With no `FHIR_CLIENT_ID`, requests are sent without auth. That is only for open test servers such as a local HAPI FHIR, and never for patient data.

6. **Start the app.** Use the usual FastAPI command after configuring the clinic's settings and model provider. Startup now accepts FHIR mode and checks the directory before serving sessions. `/ready` checks local database writes and model key presence; it does not probe the remote EHR. Runtime EHR failures produce safe errors and do not consume failed identity attempts.

## Identifier namespace on upgrades

The default demo appointment identifier namespace is `https://open-front-desk.example/fhir/sid/appointment-id`.
Existing FHIR deployments must keep `FHIR_APPOINTMENT_ID_SYSTEM` set to the exact URI already used
for their appointments. Changing a display name does not migrate identifiers: changing this URI
changes the EHR source binding and appointment lookup namespace. Production deployments must use
a stable URI they control. The application refuses the demo namespace in production.

If an older demo installation used the previous default, recover its URI before starting the
upgraded app. In the existing app database, read `SELECT source FROM ehr_source WHERE id = 1`.
The stored FHIR source has the format `fhir|<base URL>|<identifier system>|<client ID>`;
use the identifier-system component for `FHIR_APPOINTMENT_ID_SYSTEM`. Alternatively, inspect
an appointment created by that installation and use the `Appointment.identifier.system`
associated with its `APT-` identifier. Treat database and EHR access as private operator work.
Do not delete or edit the stored source binding to bypass a mismatch.

## Known gaps

- **Insurance acceptance:** base R4 has no "accepts plan X" element. Plan-Net expresses it through networks, which this adapter doesn't read yet, so `accepted_insurance` is unknown on FHIR.
- **Bio:** there is no bio element; it is unknown on FHIR.
- **`$book` / `$find`:** some vendors book through operations, such as the Argonaut Scheduling IG's `Appointment/$find` and `$book`, instead of a plain create. Add a vendor-specific adapter subclass when one requires it.
- **Schedule actor:** some servers set `Schedule.actor` to the PractitionerRole rather than the Practitioner. The slot search uses the Practitioner.
- **Patient search:** some servers require `$match` for patient matching instead of search.
- **Next-page links:** these are the server's. A server that echoes POSTed search parameters into its next links would put them in a URL.
- **APT numbers:** for FHIR they come from a counter in the app DB (`ehr_appointment_numbers`). Keep this database and its backups. On recovery from an older backup, set the counter above the highest APT number already in the EHR before accepting new bookings. Reused numbers fail safely rather than returning another booking.
- **Transport security:** with SMART credentials set, `FHIR_BASE_URL` must be `https://`. Plain `http://` is allowed only to `localhost`.

## Agent behavior and recovery

- **Consent stays in code.** A prepare call stores the selected slot ID and details, creates a local hold, and reads the choice back. Confirmation requires the verified patient and a later yes. It re-reads the slot even when the local hold is active, and refuses changed times, duration, location, or slot ID. Cancellation and rescheduling also recheck the original appointment's patient and details.
- **Availability comes from the EHR.** Search retrieves a date range per practitioner, then applies local holds, patient conflicts, queued actions, and caller preferences. FHIR IDs remain case-sensitive. Empty availability with unknown working hours does not mean the doctor is off.
- **Missing data stays unknown.** Unknown insurance acceptance, bios, weekly hours, and new-patient status remain null. Insurance-filtered FHIR results explicitly flag unknown acceptance. The agent is instructed to ask staff to confirm it.
- **Writes belong to the adapter.** Local hold transactions end before EHR writes. SQLite performs slot and patient conflict checks inside its own write transaction. The shared FHIR adapter serializes its booking/move operations, checks patient conflicts, and uses conditional creates and version checks. These checks do not make an external EHR's booking workflow atomic: the vendor must enforce conflicts against its other writers. Confirm that behavior in its sandbox.
- **Verification re-reads the selected EHR.** A success claim requires the appointment's patient, practitioner, status, start, end, and location to match. A move also requires the old appointment to be cancelled for that patient. An EHR outage during verification prevents a success claim.
- **An uncertain write requires staff review.** If a remote write fails with an indeterminate result, code replaces the model's reply, records an urgent staff ticket with the requested action, releases local holds, and prevents further confirmations in that session. It says the change may have gone through. The uncertainty survives session restoration. Staff must reconcile appointments in the EHR before retrying in a fresh session. Optional staff alerts need an enabled destination policy and a tested fallback process; see [operations](operations.md).
- **App data stays local.** An automatic, repeatable migration removes mock patient/doctor foreign keys from holds and patient memory while preserving rows, indexes, and session foreign keys. Memory uses the selected EHR directory for canonical names, locations, and languages.

## Local FHIR server for development

A HAPI FHIR R4 server runs under the compose `fhir-dev` profile, bound to this machine only:

```bash
docker compose --profile fhir-dev up -d hapi            # http://localhost:8090/fhir, in-memory
cd backend && uv run python -m app.ehr.fhir.seed --days 14
EHR_BACKEND=fhir FHIR_BASE_URL=http://localhost:8090/fhir FHIR_SLOT_MANAGEMENT=client \
  DATABASE_PATH=data/fhir-app.db uv run python -m app.ehr.cli
FHIR_TEST_BASE_URL=http://localhost:8090/fhir uv run pytest -q tests/test_fhir_live.py
docker compose --profile fhir-dev down
```

The loader writes the mock clinic as FHIR resources: Locations, Practitioners with NPIs, PractitionerRoles with NUCC specialties and Plan-Net new-patient flags, Schedules, free Slots, Patients, Coverage, and one past visit. It uses transaction Bundles of PUTs, so a second run updates rather than duplicates. It refuses any host other than localhost. The data is synthetic and matches the SQLite mock. Synthea can add more synthetic patients; it needs Java and is not wired in.

Checked on November 7, 2026 against `hapiproject/hapi:v8.12.0-2`. 523 resources loaded. The CLI read 9 practitioners and 36 slots. The live tests passed: directory, patients, slots, and a client-mode booking that refused a second client. In `server` mode HAPI accepted a second patient's booking of an already-booked Slot. That is why generic stores need `client` mode.

## Verification

From `backend/`:

```bash
uv run pytest -q tests evals
uv run ruff check .
```

`tests/test_ehr_agent_integration.py` runs booking, moving, cancellation, consent, ownership, verification, memory, and restoration through both adapters. FHIR-specific cases exercise the real HTTP client and mapper against an in-memory FHIR server, including full scripted agent turns, API startup/shutdown, lost write responses, staff escalation, and database migration. The model is scripted; these tests make no live model or vendor calls.

`tests/test_fhir_adapter.py` checks wire resources, conditional creates, version conflicts, rollback, filter validation, pagination limits, safe resource IDs, and refusal to forward tokens to foreign paging URLs. This is offline integration evidence, not vendor certification. Run vendor sandbox tests and live conversational evals before enabling a clinic.

References: [FHIR R4 Appointment](https://hl7.org/fhir/R4/appointment.html), [FHIR R4 REST API](https://hl7.org/fhir/R4/http.html), [SMART Backend Services](https://hl7.org/fhir/smart-app-launch/backend-services.html).
