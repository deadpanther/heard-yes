"""The EHR port: what the agent needs from a clinic's record system, and nothing it owns itself.

Slot holds, sessions, patient memory and escalation tickets are app data and stay in the app DB.
Implementations: SqliteEhr (the seeded mock) and FhirEhr (any HL7 FHIR R4 server).
"""

from datetime import date, datetime
from typing import Protocol

from app.ehr.models import Appointment, PatientRecord, Practitioner, Slot


class EhrError(Exception):
    """The EHR refused or failed. The message is safe to show the model: never patient data."""


class SlotUnavailable(EhrError):
    """The slot was taken (or changed) between offering and booking."""


class EhrNotFound(EhrError):
    pass


class EhrPort(Protocol):
    def patients_named(self, first_name: str, last_name: str) -> list[PatientRecord]:
        """Exact name matches. A name alone never authorizes access to a record."""

    def patient(self, patient_id: str) -> PatientRecord | None: ...

    def find_patient(self, first_name: str, last_name: str, birth_date: date) -> PatientRecord | None:
        """The one patient matching exactly (case-insensitive names); None if none or several."""

    def patient_plan(self, patient_id: str) -> str | None:
        """Name of the patient's active insurance plan, if the EHR has one."""

    def practitioners(self) -> list[Practitioner]:
        """Every bookable practitioner (the clinic's directory)."""

    def practitioner(self, practitioner_id: str) -> Practitioner | None: ...

    def free_slots(self, practitioner_id: str, start: datetime, end: datetime) -> list[Slot]:
        """Open slots starting in [start, end), by start time. App-side holds are not applied."""

    def appointments(self, patient_id: str, since: datetime) -> list[Appointment]:
        """The patient's booked appointments starting after `since`, by start time."""

    def appointment(self, appointment_id: str) -> Appointment | None:
        """By EHR id or by APT number."""

    def has_fulfilled_visit(self, patient_id: str, practitioner_id: str) -> bool:
        """Whether the patient has been seen by this practitioner (new-patient rules)."""

    def book(self, patient_id: str, slot: Slot, reason: str | None) -> Appointment:
        """Raises SlotUnavailable if the slot is no longer free."""

    def cancel(self, appointment_id: str) -> Appointment:
        """Cancelled by the patient. Cancelling twice returns the cancelled appointment."""

    def reschedule(self, appointment_id: str, slot: Slot) -> Appointment:
        """Books the new slot, then cancels the old appointment; the old one stays if booking fails."""

    def close(self) -> None:
        """Release connections after all sessions and voice receivers have stopped."""
