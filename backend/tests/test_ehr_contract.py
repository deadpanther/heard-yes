"""Both EHR adapters honour the same port contract: the seeded SQLite mock and FHIR R4 (against an
in-memory FHIR server). Wiring the agent to either backend must not change its behaviour."""

from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime, timedelta

import pytest

from app.db.database import connect
from app.ehr import EhrError, EhrPort, SlotUnavailable
from app.ehr.fhir.adapter import FhirEhr
from app.ehr.fhir.client import FhirClient
from app.ehr.sqlite import SqliteEhr
from tests.fhir_fake import BASE, ID_SYSTEM, FakeFhir

MARIA = ("Maria", "Gonzalez", date(1978, 3, 14))


@dataclass
class Case:
    ehr: EhrPort
    practitioner_id: str  # has free slots in the next week
    seen: tuple[str, str]  # (patient_id, practitioner_id) with a fulfilled visit
    unseen_practitioner: str  # Maria has never been seen there
    now: datetime


def _sqlite_case(db) -> Case:
    with closing(connect(db)) as conn:
        seen = conn.execute("SELECT patient_id, doc_id FROM appointments WHERE status = 'completed' "
                            "AND patient_id = 'PAT-1001' LIMIT 1").fetchone()
        unseen = conn.execute("SELECT doc_id FROM doctors WHERE specialty != 'Pediatrics' AND doc_id NOT IN "
                              "(SELECT doc_id FROM appointments WHERE patient_id = 'PAT-1001' AND status = 'completed') "
                              "ORDER BY doc_id LIMIT 1").fetchone()
    return Case(SqliteEhr(db), "DOC-002", (seen["patient_id"], seen["doc_id"]), unseen["doc_id"], datetime.now())


def _fhir_case() -> Case:
    now = datetime.now().replace(second=0, microsecond=0)
    fake = FakeFhir(now)
    numbers = iter(range(1, 1000))
    ehr = FhirEhr(FhirClient(BASE, http=__import__("httpx").Client(transport=fake.transport())), ID_SYSTEM,
                  allocate=lambda: f"APT-{next(numbers):05d}")
    return Case(ehr, "role1", ("pat1", "role1"), "role2", now)


@pytest.fixture(params=["sqlite", "fhir"])
def case(request, db) -> Case:
    return _sqlite_case(db) if request.param == "sqlite" else _fhir_case()


def _maria(case: Case):
    patient = case.ehr.find_patient(*MARIA)
    assert patient is not None
    return patient


def _patient_free_slots(case: Case, patient_id: str):
    busy = case.ehr.appointments(patient_id, case.now)
    return [slot for slot in case.ehr.free_slots(case.practitioner_id, case.now, case.now + timedelta(days=7))
            if not any(visit.start < slot.end and slot.start < visit.end for visit in busy)]


def test_patient_found_only_on_an_exact_match(case):
    assert _maria(case).first_name == "Maria" and _maria(case).birth_date == MARIA[2]
    assert case.ehr.find_patient("maria", "GONZALEZ", MARIA[2]) == _maria(case)  # case-insensitive
    assert case.ehr.find_patient("Mari", "Gonz", MARIA[2]) is None  # prefixes match in FHIR search, not here
    assert case.ehr.find_patient("Maria", "Gonzalez", date(1978, 3, 15)) is None


def test_plan_and_directory(case):
    assert case.ehr.patient_plan(_maria(case).id) == "Aetna"
    practitioners = case.ehr.practitioners()
    chosen = case.ehr.practitioner(case.practitioner_id)
    assert chosen in practitioners and chosen.specialty and chosen.name and chosen.locations
    assert case.ehr.practitioner("nobody") is None


def test_free_slots_are_in_the_window_and_sorted(case):
    start, end = case.now, case.now + timedelta(days=7)
    slots = case.ehr.free_slots(case.practitioner_id, start, end)
    assert slots and all(start <= s.start < end and s.end > s.start for s in slots)
    assert [s.start for s in slots] == sorted(s.start for s in slots)
    assert all(s.practitioner_id == case.practitioner_id and s.location for s in slots)


def test_book_then_the_slot_is_gone_and_cannot_be_booked_twice(case):
    patient = _maria(case)
    slot = _patient_free_slots(case, patient.id)[0]
    booked = case.ehr.book(patient.id, slot, "checkup")
    assert booked.status == "booked" and booked.app_id.startswith("APT-") and booked.start == slot.start
    assert booked.patient_id == patient.id and booked.practitioner_id == case.practitioner_id
    assert case.ehr.appointment(booked.app_id) == booked == case.ehr.appointment(booked.id)
    assert booked in case.ehr.appointments(patient.id, case.now)
    assert slot.start not in [s.start for s in case.ehr.free_slots(case.practitioner_id, slot.start, slot.end)]
    with pytest.raises(SlotUnavailable):
        case.ehr.book(patient.id, slot, None)


def test_reschedule_books_new_and_cancels_old(case):
    patient = _maria(case)
    first, second = _patient_free_slots(case, patient.id)[:2]
    old = case.ehr.book(patient.id, first, "checkup")
    new = case.ehr.reschedule(old.app_id, second)
    assert new.status == "booked" and new.start == second.start and new.app_id != old.app_id
    assert new.reason == "checkup"
    assert case.ehr.appointment(old.app_id).status == "cancelled"
    assert first.start in [s.start for s in case.ehr.free_slots(case.practitioner_id, first.start, first.end)]


def test_cancel_is_idempotent_and_a_cancelled_one_cannot_move(case):
    patient = _maria(case)
    first, second = _patient_free_slots(case, patient.id)[:2]
    booked = case.ehr.book(patient.id, first, None)
    assert case.ehr.cancel(booked.app_id).status == "cancelled"
    assert case.ehr.cancel(booked.app_id).status == "cancelled"
    assert booked.app_id not in [a.app_id for a in case.ehr.appointments(patient.id, case.now)]
    with pytest.raises(EhrError):
        case.ehr.reschedule(booked.app_id, second)
    assert case.ehr.appointment("APT-99999") is None


def test_fulfilled_visit_history(case):
    patient_id, practitioner_id = case.seen
    assert case.ehr.has_fulfilled_visit(patient_id, practitioner_id)
    assert not case.ehr.has_fulfilled_visit(_maria(case).id, case.unseen_practitioner)
