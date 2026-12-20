"""FHIR R4 (4.0.1) resources <-> neutral EHR records. Pure functions: no I/O.

Systems and codes, from the R4 spec, US Core STU6.1 and Da Vinci Plan-Net:
- NPI: http://hl7.org/fhir/sid/us-npi (US Core Practitioner).
- Specialty: NUCC provider taxonomy, http://nucc.org/provider-taxonomy (US Core PractitionerRole).
- Cancellation reason: http://terminology.hl7.org/CodeSystem/appointment-cancellation-reason,
  code `pat` (Patient).
- Accepting new patients: Plan-Net `newpatients` extension, sub-extension `acceptingPatients`.
Times: FHIR instants carry an offset; the app uses naive clinic-local times (CLINIC_TIMEZONE).
"""

from datetime import date, datetime, tzinfo
from zoneinfo import ZoneInfo

from app.core.config import settings
from app.ehr.models import Appointment, PatientRecord, Practitioner, Slot

NPI = "http://hl7.org/fhir/sid/us-npi"
NUCC = "http://nucc.org/provider-taxonomy"
CANCEL_REASON = "http://terminology.hl7.org/CodeSystem/appointment-cancellation-reason"
NEW_PATIENTS = "http://hl7.org/fhir/us/davinci-pdex-plan-net/StructureDefinition/newpatients"
# Plan-Net AcceptingPatientsCS: only `newpt` means a new patient can book.
ACCEPTING = {"newpt": True, "existptonly": False, "existptfam": False, "nopt": False}
# NUCC codes for the clinic's specialties; any other code shows the server's display text.
SPECIALTIES = {
    "207RC0000X": "Cardiology", "207Q00000X": "Family Medicine", "363LF0000X": "Family Medicine",
    "208000000X": "Pediatrics", "2084N0400X": "Neurology", "207N00000X": "Dermatology",
    "207X00000X": "Orthopedic Surgery", "2084P0800X": "Psychiatry",
}
STATUSES = {"booked", "cancelled", "fulfilled", "noshow", "pending", "proposed"}


# ---- time ------------------------------------------------------------------------------------

def _zone() -> tzinfo:
    return ZoneInfo(settings.clinic_timezone) if settings.clinic_timezone else datetime.now().astimezone().tzinfo


def to_instant(local: datetime) -> str:
    """Naive clinic-local -> FHIR instant with offset, e.g. 2026-11-09T09:00:00-05:00."""
    return local.replace(tzinfo=_zone()).isoformat(timespec="seconds")


def from_instant(value: str) -> datetime:
    """FHIR instant or dateTime -> naive clinic-local. A value without an offset is taken as clinic time."""
    parsed = datetime.fromisoformat(value)
    return parsed.astimezone(_zone()).replace(tzinfo=None) if parsed.tzinfo else parsed


# ---- small helpers ---------------------------------------------------------------------------

def ref_id(reference: str | None, resource_type: str) -> str | None:
    """'Patient/123' -> '123' when it names that type (relative or absolute URL)."""
    if not reference:
        return None
    parts = reference.rstrip("/").split("/")
    return parts[-1] if len(parts) >= 2 and parts[-2] == resource_type else None


def _text(concept: dict | None) -> str | None:
    if not concept:
        return None
    codings = concept.get("coding", [])
    return concept.get("text") or next((c.get("display") for c in codings if c.get("display")), None)


def _name(names: list[dict]) -> tuple[str, str]:
    """(given, family) from the official name, else the first."""
    name = next((n for n in names if n.get("use") == "official"), names[0] if names else {})
    return " ".join(name.get("given", [])[:1]), name.get("family", "")


def _phone(resource: dict) -> str | None:
    return next((t.get("value") for t in resource.get("telecom", []) if t.get("system") == "phone"), None)


# ---- directory -------------------------------------------------------------------------------

def specialty(role: dict) -> str:
    for concept in role.get("specialty", []):
        for coding in concept.get("coding", []):
            if coding.get("system") == NUCC and coding.get("code") in SPECIALTIES:
                return SPECIALTIES[coding["code"]]
        if text := _text(concept):
            return text
    return ""


def accepting_new_patients(role: dict) -> bool | None:
    for ext in role.get("extension", []):
        if ext.get("url") == NEW_PATIENTS:
            for sub in ext.get("extension", []):
                if sub.get("url") == "acceptingPatients":
                    codes = [c.get("code") for c in sub.get("valueCodeableConcept", {}).get("coding", [])]
                    return next((ACCEPTING[c] for c in codes if c in ACCEPTING), None)
    return None


def practitioner_from(role: dict, included: dict[str, dict]) -> Practitioner:
    """A PractitionerRole plus the Practitioner and Locations included with it (keyed 'Type/id')."""
    person_ref = role.get("practitioner", {})
    person = included.get(person_ref.get("reference", ""), {})
    given, family = _name(person.get("name", []))
    name = f"{given} {family}".strip() or (person_ref.get("display") or "").removeprefix("Dr. ").strip()
    locations = tuple(included.get(loc.get("reference", ""), {}).get("name") or loc.get("display") or ""
                      for loc in role.get("location", []))
    return Practitioner(
        id=role["id"], name=name, specialty=specialty(role),
        credentials=", ".join(t for q in person.get("qualification", []) if (t := _text(q.get("code")))),
        npi=next((i.get("value") for i in person.get("identifier", []) if i.get("system") == NPI), None),
        languages=tuple(t for c in person.get("communication", []) if (t := _text(c))),
        locations=tuple(loc for loc in locations if loc),
        accepting_new_patients=accepting_new_patients(role))


def slot_from(slot: dict, practitioner_id: str, included: dict[str, dict], location_names: dict[str, str]) -> Slot:
    """The Slot's location comes from its Schedule's Location actor (Slot itself has none); names
    come from the provider directory (location_names: 'Location/id' -> name)."""
    schedule = included.get(slot.get("schedule", {}).get("reference", ""), {})
    location = next((location_names.get(a["reference"]) or a.get("display") or ""
                     for a in schedule.get("actor", []) if ref_id(a.get("reference"), "Location")), "")
    return Slot(practitioner_id, from_instant(slot["start"]), from_instant(slot["end"]), location, slot.get("id"))


# ---- patients --------------------------------------------------------------------------------

def patient_from(patient: dict) -> PatientRecord:
    given, family = _name(patient.get("name", []))
    return PatientRecord(patient["id"], given, family, date.fromisoformat(patient["birthDate"]), _phone(patient))


def plan_name(coverage: dict) -> str | None:
    """The plan's name: a `plan` class, else the payor's display, else the coverage type."""
    plan = next((c for c in coverage.get("class", [])
                 if any(t.get("code") == "plan" for t in c.get("type", {}).get("coding", []))), None)
    if plan and (plan.get("name") or plan.get("value")):
        return plan.get("name") or plan.get("value")
    return next((p.get("display") for p in coverage.get("payor", []) if p.get("display")), None) or _text(
        coverage.get("type"))


# ---- appointments ----------------------------------------------------------------------------

def appointment_from(resource: dict, id_system: str, practitioner_for: dict[str, str]) -> Appointment:
    """practitioner_for maps 'Practitioner/x' or 'PractitionerRole/y' to the directory id."""
    actors = [p.get("actor", {}) for p in resource.get("participant", [])]
    refs = [a.get("reference", "") for a in actors]
    patient = next((pid for r in refs if (pid := ref_id(r, "Patient"))), "")
    practitioner = next((practitioner_for[r] for r in refs if r in practitioner_for), None) or next(
        (pid for r in refs if (pid := ref_id(r, "PractitionerRole") or ref_id(r, "Practitioner"))), "")
    location = next((a.get("display") or "" for a in actors if ref_id(a.get("reference"), "Location")), "")
    status = resource.get("status")
    return Appointment(
        id=resource["id"],
        app_id=next((i.get("value") for i in resource.get("identifier", []) if i.get("system") == id_system), None),
        patient_id=patient, practitioner_id=practitioner,
        start=from_instant(resource["start"]), end=from_instant(resource["end"]), location=location,
        status=status if status in STATUSES else "other",
        reason=resource.get("description") or next((t for c in resource.get("reasonCode", []) if (t := _text(c))), None))


def appointment_resource(app_id: str, id_system: str, patient_id: str, practitioner_ref: str, slot: Slot,
                         location_ref: str | None, reason: str | None) -> dict:
    """A booked Appointment for one slot. Required by R4: status and participant (each with a status
    and an actor); app-2/app-3: booked appointments carry both start and end."""
    participants = [
        {"actor": {"reference": f"Patient/{patient_id}"}, "required": "required", "status": "accepted"},
        # The person (Practitioner): what the R4 `practitioner` search parameter matches.
        {"actor": {"reference": practitioner_ref}, "required": "required", "status": "accepted"},
    ]
    if location_ref:
        participants.append({"actor": {"reference": location_ref, "display": slot.location},
                             "required": "required", "status": "accepted"})
    resource = {
        "resourceType": "Appointment",
        "identifier": [{"system": id_system, "value": app_id}],
        "status": "booked",
        "start": to_instant(slot.start),
        "end": to_instant(slot.end),
        "minutesDuration": int((slot.end - slot.start).total_seconds() // 60),
        "participant": participants,
    }
    if slot.id:
        resource["slot"] = [{"reference": f"Slot/{slot.id}"}]
    if reason:
        resource["description"] = reason
    return resource


def cancelled(resource: dict) -> dict:
    """The same Appointment, cancelled by the patient (app-4: a reason only on cancelled/noshow)."""
    return {**resource, "status": "cancelled", "cancelationReason": {
        "coding": [{"system": CANCEL_REASON, "code": "pat", "display": "Patient"}]}}
