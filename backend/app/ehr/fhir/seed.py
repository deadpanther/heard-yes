"""Load the mock clinic into a LOCAL FHIR R4 server (e.g. the compose `fhir-dev` HAPI), so the FHIR
adapter can be exercised against a real server holding the same doctors, patients and schedules
as the SQLite mock.

    docker compose --profile fhir-dev up -d hapi
    cd backend && uv run python -m app.ehr.fhir.seed --base-url http://localhost:8090/fhir

Resources (FHIR R4, US Core shapes): Location, Practitioner (NPI), PractitionerRole (NUCC specialty,
Plan-Net new-patients extension), Schedule (one per doctor and location), free Slots for the next
--days, Patient, Coverage, and one fulfilled past visit. Written with client-assigned ids in
transaction Bundles of PUTs, so running it twice updates rather than duplicates. Synthetic data
only, and it refuses any server that isn't on this machine.
"""

import argparse
import sys
from datetime import date, datetime, time, timedelta
from urllib.parse import urlsplit

import httpx

from app.db.seed import DOCTORS, PATIENTS
from app.ehr.fhir import mapping
from app.services.scheduling import slots_for_day

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
BUNDLE_SIZE = 400
ACCEPTING = "http://hl7.org/fhir/us/davinci-pdex-plan-net/CodeSystem/AcceptingPatientsCS"
COVERAGE_CLASS = "http://terminology.hl7.org/CodeSystem/coverage-class"
NUCC_BY_NAME = {"Cardiology": "207RC0000X", "Family Medicine": "207Q00000X", "Pediatrics": "208000000X",
                "Neurology": "2084N0400X", "Dermatology": "207N00000X", "Orthopedic Surgery": "207X00000X",
                "Psychiatry": "2084P0800X"}


def _slug(value: str) -> str:
    return "".join(c if c.isalnum() else "-" for c in value.lower()).strip("-")


def location_id(name: str) -> str:
    return f"loc-{_slug(name)}"


def directory() -> list[dict]:
    """Locations, Practitioners and PractitionerRoles for every mock doctor."""
    names = sorted({b["location"] for d in DOCTORS for b in d["doctor_time"]})
    resources: list[dict] = [{"resourceType": "Location", "id": location_id(n), "status": "active", "name": n}
                             for n in names]
    for d in DOCTORS:
        pid = _slug(d["doc_id"])
        given, family = d["doc_name"].rsplit(" ", 1)
        resources.append({
            "resourceType": "Practitioner", "id": pid, "active": True,
            "identifier": [{"system": mapping.NPI, "value": d["npi"]}],
            "name": [{"use": "official", "family": family, "given": [given]}],
            "qualification": [{"code": {"text": c.strip()}} for c in d["credentials"].split(",")],
            "communication": [{"text": lang} for lang in d["languages"]],
        })
        role = {
            "resourceType": "PractitionerRole", "id": f"role-{pid}", "active": True,
            "identifier": [{"system": "urn:mock-ehr:doc-id", "value": d["doc_id"]}],
            "practitioner": {"reference": f"Practitioner/{pid}"},
            "location": [{"reference": f"Location/{location_id(n)}"}
                         for n in sorted({b["location"] for b in d["doctor_time"]})],
            "specialty": [{"coding": [{"system": mapping.NUCC, "code": NUCC_BY_NAME[d["specialty"]]}],
                           "text": d["specialty"]}],
            "extension": [{"url": mapping.NEW_PATIENTS, "extension": [{"url": "acceptingPatients", "valueCodeableConcept": {
                "coding": [{"system": ACCEPTING, "code": "newpt" if d["accepting_new_patients"] else "nopt"}]}}]}],
        }
        resources.append(role)
    return resources


def schedules_and_slots(start: date, days: int) -> list[dict]:
    """A Schedule per doctor and location, and a free Slot for every working slot in the window."""
    resources = []
    for d in DOCTORS:
        pid = _slug(d["doc_id"])
        for name in sorted({b["location"] for b in d["doctor_time"]}):
            resources.append({"resourceType": "Schedule", "id": f"sch-{pid}-{_slug(name)}", "active": True,
                              "actor": [{"reference": f"Practitioner/{pid}"},
                                        {"reference": f"Location/{location_id(name)}", "display": name}]})
        for offset in range(days):
            for s in slots_for_day(d["doctor_time"], d["slot_minutes"], start + timedelta(days=offset)):
                resources.append({
                    "resourceType": "Slot", "id": f"slot-{pid}-{s['start']:%Y%m%d%H%M}", "status": "free",
                    "schedule": {"reference": f"Schedule/sch-{pid}-{_slug(s['location'])}"},
                    "start": mapping.to_instant(s["start"]), "end": mapping.to_instant(s["end"])})
    return resources


def patients(today: date) -> list[dict]:
    """Patients, active Coverage where the mock has a plan, and one fulfilled visit (Maria with Dr Okafor)."""
    resources = []
    for pid, first, last, dob, phone, email, plan, member in PATIENTS:
        fid = _slug(pid)
        telecom = [{"system": "phone", "value": phone, "use": "home"}] + (
            [{"system": "email", "value": email}] if email else [])
        resources.append({"resourceType": "Patient", "id": fid, "active": True, "birthDate": dob,
                          "identifier": [{"system": "urn:mock-ehr:patient-id", "value": pid}],
                          "name": [{"use": "official", "family": last, "given": [first]}], "telecom": telecom})
        if plan:
            resources.append({
                "resourceType": "Coverage", "id": f"cov-{fid}", "status": "active",
                "beneficiary": {"reference": f"Patient/{fid}"}, "subscriberId": member,
                "payor": [{"display": plan}],
                "class": [{"type": {"coding": [{"system": COVERAGE_CLASS, "code": "plan"}]}, "value": plan,
                           "name": plan}]})
    visit = datetime.combine(today - timedelta(days=40), time(9, 0))
    resources.append({
        "resourceType": "Appointment", "id": "visit-pat-1001-doc-002", "status": "fulfilled",
        "start": mapping.to_instant(visit), "end": mapping.to_instant(visit + timedelta(minutes=20)),
        "participant": [{"actor": {"reference": "Patient/pat-1001"}, "status": "accepted"},
                        {"actor": {"reference": "Practitioner/doc-002"}, "status": "accepted"}]})
    return resources


def build(today: date, days: int) -> list[dict]:
    return [*directory(), *schedules_and_slots(today, days), *patients(today)]


def bundles(resources: list[dict], size: int = BUNDLE_SIZE) -> list[dict]:
    """Transaction Bundles of PUTs (create-or-update by client id). Order is kept: referenced
    resources come before the resources that reference them."""
    return [{"resourceType": "Bundle", "type": "transaction", "entry": [
        {"resource": r, "request": {"method": "PUT", "url": f"{r['resourceType']}/{r['id']}"}}
        for r in resources[i:i + size]]} for i in range(0, len(resources), size)]


def load(base_url: str, today: date, days: int, http: httpx.Client | None = None) -> int:
    host = urlsplit(base_url).hostname or ""
    if host not in LOCAL_HOSTS:
        raise SystemExit(f"Refusing to write to {host or base_url}: this loader is for a local development server.")
    http = http or httpx.Client(timeout=120)
    resources = build(today, days)
    for bundle in bundles(resources):
        response = http.post(base_url.rstrip("/"), json=bundle,
                             headers={"Content-Type": "application/fhir+json", "Accept": "application/fhir+json"})
        if response.status_code >= 400:
            raise SystemExit(f"The FHIR server refused a transaction: HTTP {response.status_code}.")
    return len(resources)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--base-url", default="http://localhost:8090/fhir")
    parser.add_argument("--days", type=int, default=14, help="free slots from today for this many days")
    args = parser.parse_args()
    count = load(args.base_url, date.today(), args.days)
    print(f"Loaded {count} resources into {args.base_url}")


if __name__ == "__main__":
    sys.exit(main())
