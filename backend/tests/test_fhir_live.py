"""The FHIR adapter against a real FHIR server: the local HAPI from `docker compose --profile
fhir-dev`. Skipped unless FHIR_TEST_BASE_URL is set (never in CI); local servers only.

    docker compose --profile fhir-dev up -d hapi
    FHIR_TEST_BASE_URL=http://localhost:8090/fhir uv run pytest -q tests/test_fhir_live.py
"""

import os
from datetime import date, datetime, timedelta
from urllib.parse import urlsplit

import httpx
import pytest

from app.db.seed import DOCTORS
from app.ehr import SlotUnavailable
from app.ehr.fhir import seed
from app.ehr.fhir.adapter import FhirEhr
from app.ehr.fhir.client import FhirClient

BASE = os.environ.get("FHIR_TEST_BASE_URL", "")
ID_SYSTEM = "https://clinic.test/fhir/sid/appointment-id"
pytestmark = pytest.mark.skipif(not BASE, reason="set FHIR_TEST_BASE_URL to a local FHIR server")


@pytest.fixture(scope="module")
def loaded():
    assert urlsplit(BASE).hostname in seed.LOCAL_HOSTS
    seed.load(BASE, date.today(), days=7)
    return BASE


def make(mode: str, start: int) -> FhirEhr:
    numbers = iter(range(start, start + 1000))
    return FhirEhr(FhirClient(BASE, http=httpx.Client(timeout=60)), ID_SYSTEM,
                   allocate=lambda: f"APT-{next(numbers):05d}", slot_management=mode)


def okafor_slots(ehr: FhirEhr):
    role = next(p for p in ehr.practitioners() if p.name == "James Okafor")
    now = datetime.now().replace(second=0, microsecond=0)
    return role, ehr.free_slots(role.id, now, now + timedelta(days=7))


def test_directory_patients_and_slots(loaded):
    ehr = make("client", 10000)
    assert len(ehr.practitioners()) == len(DOCTORS)
    maria = ehr.find_patient("Maria", "Gonzalez", date(1978, 3, 14))
    assert maria is not None and ehr.patient_plan(maria.id) == "Aetna"
    assert ehr.find_patient("Mari", "Gonz", date(1978, 3, 14)) is None
    role, slots = okafor_slots(ehr)
    assert slots and all(s.location == "Northside Clinic" for s in slots)
    assert ehr.has_fulfilled_visit(maria.id, role.id)


def test_client_mode_books_once_and_frees_on_cancel(loaded):
    ehr = make("client", 20000)
    maria = ehr.find_patient("Maria", "Gonzalez", date(1978, 3, 14))
    _, slots = okafor_slots(ehr)
    slot = slots[-1]
    booked = ehr.book(maria.id, slot, "checkup")
    assert ehr.appointment(booked.app_id).status == "booked"
    with pytest.raises(SlotUnavailable):
        make("client", 30000).book(maria.id, slot, None)  # a second client loses the claim
    ehr.cancel(booked.app_id)
    assert slot.start in [s.start for s in ehr.free_slots(slot.practitioner_id, slot.start, slot.end)]


def test_observe_server_mode_on_this_server(loaded):
    """Records what this server does when nothing claims the Slot: HAPI stores both bookings."""
    ehr = make("server", 40000)
    maria = ehr.find_patient("Maria", "Gonzalez", date(1978, 3, 14))
    _, slots = okafor_slots(ehr)
    slot = slots[-2]
    david = ehr.find_patient("David", "Thompson", date(1965, 11, 2))  # another patient: no clash check
    first = ehr.book(maria.id, slot, None)
    try:
        second = ehr.book(david.id, slot, None)
    except Exception as e:  # noqa: BLE001 - the observation is the point
        outcome = f"refused: {type(e).__name__}"
    else:
        outcome = "double-booked"
        ehr.cancel(second.id)
    ehr.cancel(first.id)
    print(f"\nserver-mode second booking of one slot: {outcome}")
    assert outcome  # observational
