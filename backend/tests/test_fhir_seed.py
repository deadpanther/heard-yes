"""The FHIR dev-server loader: conformant resources, the same clinic as the SQLite mock, and it never
writes anywhere but this machine."""

from datetime import date

import httpx
import pytest
from fhir.resources.R4B import get_fhir_model_class

from app.db.seed import DOCTORS, PATIENTS
from app.ehr.fhir import mapping, seed

TODAY = date(2026, 11, 9)


def test_every_resource_and_bundle_conforms_to_fhir():
    resources = seed.build(TODAY, days=2)
    for resource in resources:
        get_fhir_model_class(resource["resourceType"]).model_validate(resource)
    for bundle in seed.bundles(resources, size=50):
        get_fhir_model_class("Bundle").model_validate(bundle)
    assert len({(r["resourceType"], r["id"]) for r in resources}) == len(resources)  # ids unique per type


def test_directory_reads_back_as_the_mock_clinic():
    by_ref = {f"{r['resourceType']}/{r['id']}": r for r in seed.directory()}
    roles = [r for r in by_ref.values() if r["resourceType"] == "PractitionerRole"]
    read = {p.npi: p for p in (mapping.practitioner_from(r, by_ref) for r in roles)}
    assert len(read) == len(DOCTORS)
    for d in DOCTORS:
        p = read[d["npi"]]
        assert (p.name, p.specialty, p.accepting_new_patients) == (d["doc_name"], d["specialty"], d["accepting_new_patients"])
        assert p.languages == tuple(d["languages"])
        assert set(p.locations) == {b["location"] for b in d["doctor_time"]}


def test_slots_and_patients_match_the_mock():
    resources = seed.build(TODAY, days=7)
    patients = [r for r in resources if r["resourceType"] == "Patient"]
    assert {mapping.patient_from(p).birth_date.isoformat() for p in patients} == {p[3] for p in PATIENTS}
    slots = [r for r in resources if r["resourceType"] == "Slot"]
    assert slots and all(s["status"] == "free" for s in slots)
    starts = [mapping.from_instant(s["start"]).date() for s in slots]
    assert min(starts) >= TODAY and max(starts) < date(2026, 11, 16)


def test_loader_only_writes_to_this_machine():
    with pytest.raises(SystemExit, match="Refusing"):
        seed.load("https://hapi.fhir.org/baseR4", TODAY, 1)
    sent = []
    http = httpx.Client(transport=httpx.MockTransport(lambda r: (sent.append(r), httpx.Response(200, json={}))[1]))
    count = seed.load("http://localhost:8090/fhir", TODAY, 1, http=http)
    assert count == len(seed.build(TODAY, 1)) and sent and all(r.method == "POST" for r in sent)
    assert sent[0].headers["Content-Type"] == "application/fhir+json"
