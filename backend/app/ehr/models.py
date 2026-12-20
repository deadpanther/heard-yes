"""Neutral EHR records shared by every adapter.

Times are naive clinic-local datetimes, as everywhere else in the app (CLINIC_TIMEZONE); adapters
convert at their edge. Status words follow FHIR R4 Appointment.status, the standard both
adapters map to.
"""

from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal

AppointmentStatus = Literal["booked", "cancelled", "fulfilled", "noshow", "pending", "proposed", "other"]


@dataclass(frozen=True)
class WorkingHours:
    day: str
    start: str
    end: str
    location: str


@dataclass(frozen=True)
class Practitioner:
    id: str  # the adapter's id: DOC-001 (SQLite) or the PractitionerRole id (FHIR)
    name: str  # "Sarah Chen", spoken as "Doctor Sarah Chen"
    specialty: str  # display text, e.g. "Cardiology"
    credentials: str = ""  # "MD, FACC"
    npi: str | None = None
    languages: tuple[str, ...] = ()
    locations: tuple[str, ...] = ()
    # None means the EHR doesn't say. Base FHIR R4 has no element for either; FHIR reads them from
    # Da Vinci Plan-Net extensions when present. Never guess: the agent must say it doesn't know.
    accepting_new_patients: bool | None = None
    accepted_insurance: tuple[str, ...] | None = None
    bio: str | None = None
    weekly_hours: tuple[WorkingHours, ...] | None = None


@dataclass(frozen=True)
class Slot:
    practitioner_id: str
    start: datetime
    end: datetime
    location: str
    id: str | None = None  # FHIR Slot id; booking references it


@dataclass(frozen=True)
class PatientRecord:
    id: str
    first_name: str
    last_name: str
    birth_date: date
    phone: str | None = None


@dataclass(frozen=True)
class Appointment:
    id: str  # the EHR's own id (FHIR ids are opaque; SQLite uses the APT number)
    app_id: str | None  # APT-00042, what callers hear; None for one booked outside this app
    patient_id: str
    practitioner_id: str
    start: datetime
    end: datetime
    location: str
    status: AppointmentStatus
    reason: str | None = None
