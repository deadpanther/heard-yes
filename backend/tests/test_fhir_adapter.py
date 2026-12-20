"""FHIR R4 adapter specifics: wire format checked against the official resource models, privacy of
search requests, conditional create, optimistic locking, paging, retries and time zones.

Validation uses fhir.resources' R4B models: no maintained Python package ships R4 (4.0.1) models,
and R4B's Appointment, Slot, Schedule, Patient, Practitioner(Role), Location and Coverage match R4
for every element used here.
"""

import json
from datetime import datetime, timedelta

import httpx
import pytest
from fhir.resources.R4B import get_fhir_model_class

from app.core.config import settings
from app.ehr import EhrError, SlotUnavailable
from app.ehr.fhir import mapping
from app.ehr.fhir.adapter import FhirEhr
from app.ehr.fhir.client import FhirClient
from tests.fhir_fake import BASE, ID_SYSTEM, FakeFhir, outcome

NOW = datetime.now().replace(second=0, microsecond=0)


def valid_r4(resource: dict) -> dict:
    get_fhir_model_class(resource["resourceType"]).model_validate(resource)  # raises if not conformant
    return resource


class CountingAuth:
    def __init__(self):
        self.issued, self.invalidated = 0, 0

    def token(self) -> str:
        self.issued += 1
        return f"token-{self.issued}"

    def invalidate(self) -> None:
        self.invalidated += 1


@pytest.fixture
def fake():
    return FakeFhir(NOW)


def adapter(fake, auth=None, page_size=None) -> FhirEhr:
    if page_size:
        fake.page_size = page_size
    numbers = iter(range(1, 1000))
    client = FhirClient(BASE, auth, http=httpx.Client(transport=fake.transport()))
    return FhirEhr(client, ID_SYSTEM, allocate=lambda: f"APT-{next(numbers):05d}")


def last(fake, method: str, path_end: str) -> httpx.Request:
    return next(r for r in reversed(fake.requests) if r.method == method and r.url.path.endswith(path_end))


def test_seed_resources_conform_to_fhir():
    for resources in FakeFhir(NOW).store.values():
        for resource in resources.values():
            valid_r4(resource)


def test_directory_maps_us_core_and_plan_net(fake):
    chen = adapter(fake).practitioner("role1")
    assert (chen.name, chen.specialty, chen.npi, chen.credentials) == ("Sarah Chen", "Cardiology", "1487650123", "MD")
    assert chen.languages == ("English", "Mandarin") and chen.locations == ("Downtown Medical Center",)
    assert chen.accepting_new_patients is True and chen.accepted_insurance is None  # not in base R4: unknown
    novak = adapter(fake).practitioner("role2")
    assert novak.specialty == "Dermatology" and novak.accepting_new_patients is None


def test_patient_search_keeps_name_and_birth_date_out_of_the_url(fake):
    adapter(fake).find_patient("Maria", "Gonzalez", datetime(1978, 3, 14).date())
    search = last(fake, "POST", "/Patient/_search")
    assert "Maria" not in str(search.url) and "1978" not in str(search.url)
    assert b"family=Gonzalez" in search.content and b"birthdate=1978-03-14" in search.content


def test_booking_is_a_conformant_conditional_create(fake):
    ehr = adapter(fake)
    slot = ehr.free_slots("role1", NOW, NOW + timedelta(days=7))[0]
    booked = ehr.book("pat1", slot, "follow-up")
    create = last(fake, "POST", "/Appointment")
    assert create.headers["If-None-Exist"] == f"identifier={ID_SYSTEM}|{booked.app_id}"
    assert create.headers["Content-Type"] == "application/fhir+json"
    sent = valid_r4(json.loads(create.content))
    assert sent["status"] == "booked" and sent["slot"] == [{"reference": f"Slot/{slot.id}"}]
    assert {p["actor"]["reference"] for p in sent["participant"]} == {"Patient/pat1", "Practitioner/pr1", "Location/loc1"}
    assert all(p["status"] == "accepted" for p in sent["participant"]) and sent["minutesDuration"] == 30
    assert mapping.from_instant(sent["start"]) == slot.start  # instant with offset, round-trips


def test_retried_booking_finds_the_first_instead_of_double_booking(fake):
    """The server stores the first create but its answer is lost (503): the retry carries the same
    If-None-Exist, finds that booking, and nothing is booked twice."""
    ehr = adapter(fake)
    slot = ehr.free_slots("role1", NOW, NOW + timedelta(days=7))[0]
    handle, lost = fake.handle, []

    def lose_first_create(request):
        response = handle(request)
        if request.method == "POST" and request.url.path.endswith("/Appointment") and not lost:
            lost.append(response)
            return httpx.Response(503)
        return response

    fake.handle = lose_first_create
    booked = ehr.book("pat1", slot, None)
    creates = [r for r in fake.requests if r.method == "POST" and r.url.path.endswith("/Appointment")]
    assert len(creates) == 2 and creates[0].headers["If-None-Exist"] == creates[1].headers["If-None-Exist"]
    new = [a for a in fake.store["Appointment"].values() if a["id"] != "appt-past"]
    assert len(new) == 1 and booked.id == new[0]["id"] and booked.app_id == "APT-00001"


def test_a_reused_apt_number_never_returns_someone_elses_booking(fake):
    """After an app DB reset the counter restarts; the conditional create then matches an old
    appointment. That must fail, not be reported as this caller's booking."""
    ehr = adapter(fake)
    slot = ehr.free_slots("role1", NOW, NOW + timedelta(days=7))[0]
    fake._put({"resourceType": "Appointment", "id": "old", "status": "booked",
               "identifier": [{"system": ID_SYSTEM, "value": "APT-00001"}],
               "start": mapping.to_instant(NOW + timedelta(days=3)),
               "end": mapping.to_instant(NOW + timedelta(days=3, minutes=30)),
               "participant": [{"actor": {"reference": "Patient/pat2"}, "status": "accepted"},
                               {"actor": {"reference": "Practitioner/pr1"}, "status": "accepted"}]})
    with pytest.raises(EhrError, match="already exists in the EHR for a different booking"):
        ehr.book("pat1", slot, None)
    fake._put({**fake.store["Appointment"]["old"], "id": "old2"})  # now two records share the number
    with pytest.raises(EhrError, match="matches several"):
        ehr.cancel("APT-00001")


def test_taken_slot_and_conflicts_never_echo_server_diagnostics(fake):
    ehr = adapter(fake)
    slot = ehr.free_slots("role1", NOW, NOW + timedelta(days=7))[0]
    fake.store["Slot"][slot.id] = {**fake.store["Slot"][slot.id], "status": "free"}
    create = fake._create
    fake._create = lambda request: outcome(409, "conflict", "Slot already booked for Maria Gonzalez")
    with pytest.raises(SlotUnavailable) as taken:
        ehr.book("pat1", slot, None)
    assert "Maria" not in str(taken.value)
    fake._create = create
    fake.fail_next = [outcome(500, "exception", "patient Maria Gonzalez 1978-03-14")]
    with pytest.raises(EhrError) as failed:
        ehr.client.read("Patient", "pat1")
    assert "Maria" not in str(failed.value) and "1978" not in str(failed.value)


def test_cancel_uses_if_match_and_retries_once_after_a_concurrent_change(fake):
    ehr = adapter(fake)
    slot = ehr.free_slots("role1", NOW, NOW + timedelta(days=7))[0]
    booked = ehr.book("pat1", slot, None)
    original_put = fake._update
    calls = []

    def stale_once(kind, rid, request):  # someone else edited it between our read and our write
        calls.append(request.headers.get("If-Match"))
        if len(calls) == 1:
            return outcome(412, "conflict")
        return original_put(kind, rid, request)

    fake._update = stale_once
    cancelled = ehr.cancel(booked.app_id)
    assert cancelled.status == "cancelled" and len(calls) == 2 and calls[0] == 'W/"1"'
    sent = valid_r4(json.loads(last(fake, "PUT", f"/Appointment/{booked.id}").content))
    assert sent["cancelationReason"]["coding"][0] == {"system": mapping.CANCEL_REASON, "code": "pat", "display": "Patient"}
    assert fake.store["Slot"][slot.id]["status"] == "free"


def test_search_follows_next_links_across_pages(fake):
    slots = adapter(fake, page_size=2).free_slots("role1", NOW, NOW + timedelta(days=7))
    assert len(slots) == 6 and sum(r.url.path.endswith("/_page") for r in fake.requests) >= 2


def test_expired_token_is_refreshed_once(fake):
    auth = CountingAuth()
    fake.fail_next = [outcome(401, "login")]
    assert adapter(fake, auth).practitioners()
    assert auth.invalidated == 1 and fake.requests[-1].headers["Authorization"] == "Bearer token-2"


def test_instants_convert_through_the_clinic_time_zone(monkeypatch):
    monkeypatch.setattr(settings, "clinic_timezone", "America/New_York")
    local = datetime(2026, 11, 9, 9, 0)
    assert mapping.to_instant(local) == "2026-11-09T09:00:00-05:00"
    assert mapping.from_instant("2026-11-09T14:00:00Z") == local
    assert mapping.from_instant("2026-07-09T13:00:00+00:00") == datetime(2026, 7, 9, 9, 0)  # daylight time
    assert mapping.from_instant("2026-11-09T09:00:00") == local  # no offset: already clinic time


def test_coverage_plan_name_prefers_the_plan_class():
    assert mapping.plan_name({"class": [{"type": {"coding": [{"code": "plan"}]}, "value": "X1", "name": "Gold"}],
                              "payor": [{"display": "Aetna"}]}) == "Gold"
    assert mapping.plan_name({"payor": [{"display": "Aetna"}]}) == "Aetna"
    assert mapping.plan_name({}) is None


def test_server_ignoring_search_filters_cannot_leak_another_patients_records(fake):
    ehr = adapter(fake)
    slot = ehr.free_slots("role1", NOW, NOW + timedelta(days=7))[0]
    ehr.book("pat1", slot, None)
    original = fake._matches
    fake._matches = lambda kind, resource, values: True if kind in ("Appointment", "Coverage", "Slot") else original(kind, resource, values)
    assert ehr.appointments("pat2", NOW) == []
    assert ehr.patient_plan("pat2") is None
    assert not ehr.has_fulfilled_visit("pat2", "role1")
    assert ehr.free_slots("role2", NOW, NOW + timedelta(days=7)) == []


def test_search_never_returns_partial_results_at_the_page_limit(fake):
    fake.page_size = 1
    client = FhirClient(BASE, http=httpx.Client(transport=fake.transport()), max_pages=2)
    with pytest.raises(EhrError, match="too many pages"):
        client.search("Slot", [])


def test_foreign_paging_link_never_receives_a_bearer_token():
    requests = []

    def handle(request):
        requests.append(request)
        return httpx.Response(200, json={"resourceType": "Bundle", "type": "searchset", "link": [
            {"relation": "next", "url": "https://foreign.test/collect"}]})

    client = FhirClient(BASE, CountingAuth(), http=httpx.Client(transport=httpx.MockTransport(handle)))
    with pytest.raises(EhrError, match="outside its FHIR endpoint"):
        client.search("Patient", [])
    assert len(requests) == 1 and requests[0].url.host == "ehr.test"


@pytest.mark.parametrize("resource_id", ["../Patient/pat1", "a?x=secret", "https://foreign.test", ".."])
def test_appointment_tool_cannot_turn_an_id_into_a_url(fake, resource_id):
    ehr = adapter(fake)
    with pytest.raises(EhrError, match="Invalid FHIR resource ID"):
        ehr.appointment(resource_id)
    assert fake.requests == []


def test_reschedule_recognizes_a_cancellation_whose_response_was_lost(fake):
    ehr = adapter(fake)
    first, second = ehr.free_slots("role1", NOW, NOW + timedelta(days=7))[:2]
    old = ehr.book("pat1", first, None)
    update = fake._update

    def lose_old_cancel_response(kind, rid, request):
        result = update(kind, rid, request)
        return outcome(503, "exception") if rid == old.id else result

    fake._update = lose_old_cancel_response
    moved = ehr.reschedule(old.id, second)
    assert ehr.appointment(old.id).status == "cancelled"
    assert ehr.appointment(moved.id).status == "booked"


def test_failed_original_cancellation_rolls_back_only_the_new_booking(fake):
    ehr = adapter(fake)
    first, second = ehr.free_slots("role1", NOW, NOW + timedelta(days=7))[:2]
    old = ehr.book("pat1", first, None)
    update = fake._update
    fake._update = lambda kind, rid, request: outcome(500, "exception") if rid == old.id else update(kind, rid, request)
    with pytest.raises(EhrError, match="left as it was"):
        ehr.reschedule(old.id, second)
    assert ehr.appointment(old.id).status == "booked"
    assert len(ehr.appointments("pat1", NOW)) == 1


# ---- slot management: servers that don't keep Slot.status in step (HAPI and other generic stores) ----

def _two_clients(fake, mode):
    return adapter(fake), FhirEhr(FhirClient(BASE, http=httpx.Client(transport=fake.transport())), ID_SYSTEM,
                                  allocate=lambda: "APT-00500", slot_management=mode)


def test_a_generic_store_double_books_in_server_mode():
    """Why client mode exists: the store accepts a second Appointment for the same Slot."""
    fake = FakeFhir(NOW, manages_slots=False)
    ehr = adapter(fake)
    slot = ehr.free_slots("role1", NOW, NOW + timedelta(days=7))[0]
    ehr.book("pat1", slot, None)
    ehr.book("pat2", slot, None)  # nothing refuses it
    assert len([a for a in fake.store["Appointment"].values() if a["status"] == "booked"]) == 2


def test_client_mode_claims_the_slot_and_frees_it_on_cancel():
    fake = FakeFhir(NOW, manages_slots=False)
    numbers = iter(range(1, 100))
    ehr = FhirEhr(FhirClient(BASE, http=httpx.Client(transport=fake.transport())), ID_SYSTEM,
                  allocate=lambda: f"APT-{next(numbers):05d}", slot_management="client")
    slot = ehr.free_slots("role1", NOW, NOW + timedelta(days=7))[0]
    booked = ehr.book("pat1", slot, None)
    assert fake.store["Slot"][slot.id]["status"] == "busy"
    claim = next(r for r in fake.requests if r.method == "PUT" and r.url.path.endswith(f"/Slot/{slot.id}"))
    assert claim.headers["If-Match"] == 'W/"1"'  # the version that was read as free
    with pytest.raises(SlotUnavailable):
        ehr.book("pat2", slot, None)
    ehr.cancel(booked.app_id)
    assert fake.store["Slot"][slot.id]["status"] == "free"


def test_client_mode_loses_a_race_cleanly():
    """Both clients saw the slot free; the other's claim landed first, so ours gets 412."""
    fake = FakeFhir(NOW, manages_slots=False)
    _, ehr = _two_clients(fake, "client")
    slot = ehr.free_slots("role1", NOW, NOW + timedelta(days=7))[0]
    handle = fake.handle

    def rival_claims_first(request):
        if request.method == "PUT" and request.url.path.endswith(f"/Slot/{slot.id}"):
            fake._put({**fake.store["Slot"][slot.id], "status": "busy"})  # bumps the version
        return handle(request)

    fake.handle = rival_claims_first
    with pytest.raises(SlotUnavailable):
        ehr.book("pat1", slot, None)
    assert not any(a.get("identifier") for a in fake.store["Appointment"].values())  # nothing was booked
