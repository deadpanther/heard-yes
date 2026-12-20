"""Chart reader privacy, provenance, availability and projection checks using synthetic fixtures."""
import json
from contextlib import closing
from datetime import datetime

import httpx
import pytest

from app.clinical.chart import RESOURCE_TYPES, initialize_synthetic_chart, reader_from_ehr
from app.db.database import connect
from app.ehr.fhir.adapter import FhirEhr
from app.ehr.fhir.client import FhirClient
from app.ehr.port import EhrNotFound
from app.ehr.sqlite import SqliteEhr
from tests.fhir_fake import BASE, ID_SYSTEM, FakeFhir, outcome


def resource(kind="Observation", patient="pat1", rid="obs1", **kw):
    field = "patient" if kind == "AllergyIntolerance" else "subject"
    return {"resourceType": kind, "id": rid, field: {"reference": f"Patient/{patient}"},
            "meta": {"versionId": "3", "lastUpdated": "2026-10-01T00:00:00Z"},
            "status": "final", "code": {"text": "Synthetic observation"}, **kw}


@pytest.fixture
def fhir():
    fake = FakeFhir(datetime.now())
    original = fake._matches
    fake._matches = lambda kind, record, query: True if kind in RESOURCE_TYPES else original(kind, record, query)
    ehr = FhirEhr(FhirClient(BASE, http=httpx.Client(transport=fake.transport())), ID_SYSTEM)
    yield ehr, fake
    ehr.close()


def test_fhir_is_read_only_patient_scoped_and_preserves_provenance(fhir):
    ehr, fake = fhir
    fake._put(resource(effectiveDateTime="2026-10-01T00:00:00Z"))
    fake._put(resource(patient="pat2", rid="wrong", valueString="other patient private value"))
    fake._put(resource("AllergyIntolerance", rid="allergy1"))
    chart = reader_from_ehr(ehr).read("pat1")
    assert {r["id"] for r in chart["resources"]} == {"obs1", "allergy1"}
    assert "other patient private" not in json.dumps(chart)
    record = next(r for r in chart["resources"] if r["id"] == "obs1")
    assert record["version"] == "1" and record["recorded_at"] == "2026-10-01T00:00:00Z"
    assert record["reference"] == "Observation/obs1" and "Observation" in chart["unavailable"]
    searches = [r for r in fake.requests if r.url.path.endswith("/_search")]
    assert len(searches) == len(RESOURCE_TYPES) and all(r.method == "POST" for r in searches)
    assert all("patient=Patient%2Fpat1" in r.content.decode() and "pat1" not in str(r.url) for r in searches)
    assert not any(r.method in ("PUT", "DELETE") for r in fake.requests)


def test_unsupported_component_is_unavailable_not_known_empty(fhir):
    ehr, fake = fhir
    handle = fake.handle
    fake.handle = lambda r: outcome(403, "forbidden", "private details") if "/MedicationRequest/" in r.url.path else handle(r)
    chart = reader_from_ehr(ehr).read("pat1")
    assert chart["resources"] == [] and chart["unavailable"] == ["MedicationRequest"]
    assert "private details" not in json.dumps(chart)


def test_foreign_links_binary_and_narrative_are_not_fetched_or_exposed(fhir):
    ehr, fake = fhir
    fake._put(resource("DocumentReference", rid="doc1", content=[{"attachment": {"url": "https://foreign.test/file", "data": "private-base64"}}], text={"div": "<script>unsafe</script>"}))
    fake._put(resource(rid="wrong", subject={"reference": "https://foreign.test/Patient/pat1"}))
    fake._put(resource(rid="absolute", subject={"reference": BASE + "/Patient/pat1"}))
    chart = reader_from_ehr(ehr).read("pat1")
    assert {r["id"] for r in chart["resources"]} == {"doc1", "absolute"}
    assert "private-base64" not in json.dumps(chart) and "<script>" not in json.dumps(chart)
    assert "foreign.test/file" not in json.dumps(chart)  # attachment links are dropped, not just unfetched
    assert all(r.url.host == "ehr.test" for r in fake.requests)


def test_bounded_projection_and_invalid_ids_are_marked_incomplete(fhir):
    ehr, fake = fhir
    fake._put(resource(valueString="x" * 8000))
    fake._put(resource(rid="wrong/unsafe"))
    chart = reader_from_ehr(ehr).read("pat1")
    assert len(chart["resources"]) == 1 and chart["resources"][0]["truncated"] is True
    assert len(chart["resources"][0]["data"]["valueString"]) == 4000 and "Observation" in chart["unavailable"]


def test_mock_scheduling_records_do_not_become_an_invented_clinical_chart(db):
    chart = reader_from_ehr(SqliteEhr(db)).read("PAT-1001")
    assert chart["resources"] == [] and chart["unavailable"] == list(RESOURCE_TYPES)


def test_explicit_synthetic_resources_and_coverage_distinguish_empty_from_unknown(db):
    initialize_synthetic_chart(db)
    with closing(connect(db)) as conn, conn:
        own, wrong = resource(patient="PAT-1001"), resource(patient="PAT-1002", rid="wrong")
        for value in (own, wrong):
            conn.execute("INSERT INTO clinical_resources VALUES (?, ?, ?, ?)", ("PAT-1001", "Observation", value["id"], json.dumps(value)))
        conn.executemany("INSERT INTO clinical_resource_coverage VALUES (?, ?)", [("PAT-1001", "Observation"), ("PAT-1001", "MedicationRequest")])
    chart = reader_from_ehr(SqliteEhr(db)).read("PAT-1001")
    assert [r["id"] for r in chart["resources"]] == ["obs1"]
    assert "MedicationRequest" not in chart["unavailable"]
    assert "Observation" in chart["unavailable"] and "AllergyIntolerance" in chart["unavailable"]


def test_unknown_patient_is_not_reported_as_a_fake_empty_chart(db, fhir):
    for ehr, pid in [(SqliteEhr(db), "PAT-UNKNOWN"), (fhir[0], "missing")]:
        with pytest.raises(EhrNotFound, match="unavailable"):
            reader_from_ehr(ehr).read(pid)


@pytest.mark.parametrize('modifier', [
    {'modifierExtension': [{'url': 'https://clinical.test/negation', 'valueBoolean': True}]},
    {'implicitRules': 'https://clinical.test/unknown-rules'},
])
def test_unsupported_modifiers_cannot_silently_reverse_the_meaning_of_displayed_data(fhir, modifier):
    ehr, fake = fhir
    fake._put(resource(**modifier))
    chart = reader_from_ehr(ehr).read("pat1")
    assert chart["resources"] == [] and "Observation" in chart["unavailable"]
