"""EhrPort over any HL7 FHIR R4 server (Epic, Oracle Health, athena, HAPI...), resources per R4 and
US Core. Follows the standards; not yet run against a vendor sandbox, where each needs its own
app registration, scopes and sometimes vendor-specific search support.

Resources used: PractitionerRole (+ Practitioner, Location via _include), Patient, Coverage,
Schedule/Slot (status=free), Appointment (booked/cancelled/fulfilled).
"""

import logging
import time
from collections.abc import Callable
from contextlib import closing
from datetime import date, datetime
from pathlib import Path
from threading import RLock

from app.core.clock import clinic_now
from app.core.config import Settings, settings
from app.db.database import connect
from app.ehr.fhir import mapping
from app.ehr.fhir.client import FhirClient, FhirError
from app.ehr.models import Appointment, PatientRecord, Practitioner, Slot
from app.ehr.port import EhrError, EhrNotFound, SlotUnavailable

logger = logging.getLogger(__name__)
TAKEN = "That slot was just taken. Offer another time."
CHANGEABLE = {"booked", "pending", "proposed"}


def allocate_app_id(db_path: str | Path | None = None, *, config: Settings = settings) -> str:
    """The next APT number callers hear, from the app DB (FHIR ids are opaque and unspeakable)."""
    with closing(connect(db_path, config=config)) as conn, conn:
        conn.executescript("CREATE TABLE IF NOT EXISTS ehr_appointment_numbers "
                          "(id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT NOT NULL);")
        number = conn.execute("INSERT INTO ehr_appointment_numbers (created_at) VALUES (?) RETURNING id",
                              (clinic_now().isoformat(timespec="seconds"),)).fetchone()[0]
    return f"APT-{number:05d}"


class FhirEhr:
    def __init__(self, client: FhirClient, appointment_id_system: str,
                 allocate: Callable[[], str] = allocate_app_id, directory_ttl: float = 600,
                 monotonic: Callable[[], float] = time.monotonic, slot_management: str = "server"):
        """slot_management: "server" when the EHR marks Slots busy itself; "client" for generic FHIR
        stores, where this adapter claims the Slot with an If-Match update before booking."""
        if slot_management not in ("server", "client"):
            raise ValueError("slot_management must be server or client")
        self.client = client
        self.slot_management = slot_management
        self.id_system = appointment_id_system  # Appointment.identifier.system for APT numbers
        self.allocate = allocate
        self.ttl, self.monotonic = directory_ttl, monotonic
        self._writes = RLock()
        # (expires, practitioners, roles by id, Location name by reference)
        self._directory: tuple[float, list[Practitioner], dict[str, dict], dict[str, str]] | None = None

    # ---- directory (cached: it changes rarely, and every search_doctors would refetch it) ----

    def _load(self) -> tuple[list[Practitioner], dict[str, dict], dict[str, str]]:
        if self._directory and self.monotonic() < self._directory[0]:
            return self._directory[1:]
        roles, included = self.client.search("PractitionerRole", [
            ("active", "true"), ("_include", "PractitionerRole:practitioner"),
            ("_include", "PractitionerRole:location"), ("_count", "100")])
        roles = [r for r in roles if r.get("practitioner") and r.get("active", True)]
        practitioners = [mapping.practitioner_from(r, included) for r in roles]
        locations = {ref: res.get("name", "") for ref, res in included.items() if ref.startswith("Location/")}
        self._directory = (self.monotonic() + self.ttl, practitioners, {r["id"]: r for r in roles}, locations)
        return self._directory[1:]

    def practitioners(self) -> list[Practitioner]:
        return list(self._load()[0])

    def practitioner(self, practitioner_id: str) -> Practitioner | None:
        return next((p for p in self._load()[0] if p.id == practitioner_id), None)

    def _role(self, practitioner_id: str) -> dict:
        role = self._load()[1].get(practitioner_id)
        if role is None:
            raise EhrNotFound(f"No practitioner {practitioner_id}.")
        return role

    def _practitioner_for(self) -> dict[str, str]:
        """'PractitionerRole/x' and 'Practitioner/y' -> directory id, for reading Appointments."""
        out = {}
        for role_id, role in self._load()[1].items():
            out[f"PractitionerRole/{role_id}"] = role_id
            out[role["practitioner"].get("reference", "")] = role_id
        return out

    # ---- patients ---------------------------------------------------------------------------

    def patients_named(self, first_name: str, last_name: str) -> list[PatientRecord]:
        found, _ = self.client.search("Patient", [("family", last_name.strip()), ("given", first_name.strip()),
                                                 ("_count", "100")], post=True)
        records = [mapping.patient_from(p) for p in found if p.get("active", True) and p.get("birthDate")]
        return [p for p in records if p.first_name.lower() == first_name.strip().lower()
                and p.last_name.lower() == last_name.strip().lower()]

    def patient(self, patient_id: str) -> PatientRecord | None:
        try:
            resource, _ = self.client.read("Patient", patient_id)
        except FhirError as e:
            if e.status in (404, 410):
                return None
            raise
        if not resource.get("active", True) or not resource.get("birthDate"):
            return None
        return mapping.patient_from(resource)

    def close(self) -> None:
        self.client.http.close()
        if self.client.auth:
            self.client.auth.close()

    def find_patient(self, first_name: str, last_name: str, birth_date: date) -> PatientRecord | None:
        # POST _search: names and birth date stay out of URLs and access logs. String search is a
        # case-insensitive prefix match, so exact names are checked here.
        found, _ = self.client.search("Patient", [
            ("family", last_name.strip()), ("given", first_name.strip()), ("birthdate", birth_date.isoformat()),
            ("_count", "10")], post=True)
        records = [mapping.patient_from(p) for p in found if p.get("active", True) and p.get("birthDate")]
        exact = [p for p in records if p.first_name.lower() == first_name.strip().lower()
                 and p.last_name.lower() == last_name.strip().lower() and p.birth_date == birth_date]
        return exact[0] if len(exact) == 1 else None

    def patient_plan(self, patient_id: str) -> str | None:
        coverages, _ = self.client.search("Coverage", [("beneficiary", f"Patient/{patient_id}"),
                                                       ("status", "active")])
        return next((name for c in coverages if c.get("status") == "active"
                     and c.get("beneficiary", {}).get("reference") == f"Patient/{patient_id}"
                     and (name := mapping.plan_name(c))), None)

    # ---- availability -----------------------------------------------------------------------

    def free_slots(self, practitioner_id: str, start: datetime, end: datetime) -> list[Slot]:
        actor = self._role(practitioner_id)["practitioner"]["reference"]
        found, included = self.client.search("Slot", [
            ("schedule.actor", actor), ("start", f"ge{mapping.to_instant(start)}"),
            ("start", f"lt{mapping.to_instant(end)}"), ("status", "free"), ("_include", "Slot:schedule"),
            ("_count", "100")])
        names = self._load()[2]
        actors = {actor, f"PractitionerRole/{practitioner_id}"}
        slots = [mapping.slot_from(s, practitioner_id, included, names) for s in found
                 if s.get("status") == "free" and actors.intersection(
                     a.get("reference") for a in included.get(s.get("schedule", {}).get("reference"), {}).get("actor", []))]
        return sorted((s for s in slots if start <= s.start < end), key=lambda s: s.start)

    # ---- appointments -------------------------------------------------------------------------

    def _map(self, resource: dict) -> Appointment:
        return mapping.appointment_from(resource, self.id_system, self._practitioner_for())

    def appointments(self, patient_id: str, since: datetime) -> list[Appointment]:
        found, _ = self.client.search("Appointment", [
            ("patient", f"Patient/{patient_id}"), ("date", f"gt{mapping.to_instant(since)}"), ("status", "booked"),
            ("_count", "100")])
        mapped = (self._map(a) for a in found if a.get("status") == "booked")
        return sorted((a for a in mapped if a.patient_id == patient_id and a.start > since), key=lambda a: a.start)

    def _find(self, appointment_id: str) -> tuple[dict, str | None]:
        """By APT number (our identifier) or by FHIR id, with its ETag."""
        if appointment_id.upper().startswith("APT-"):
            found, _ = self.client.search("Appointment", [
                ("identifier", f"{self.id_system}|{appointment_id.upper()}")])
            if not found:
                raise EhrNotFound(f"No appointment {appointment_id}.")
            if len(found) > 1:  # APT numbers must be unique under our system; never guess which
                raise EhrError(f"Appointment number {appointment_id} matches several EHR records.")
            appointment_id = found[0]["id"]
        try:
            return self.client.read("Appointment", appointment_id)
        except FhirError as e:
            if e.status in (404, 410):
                raise EhrNotFound(f"No appointment {appointment_id}.") from None
            raise

    def appointment(self, appointment_id: str) -> Appointment | None:
        try:
            return self._map(self._find(appointment_id)[0])
        except EhrNotFound:
            return None

    def has_fulfilled_visit(self, patient_id: str, practitioner_id: str) -> bool:
        actor = self._role(practitioner_id)["practitioner"]["reference"]
        found, _ = self.client.search("Appointment", [
            ("patient", f"Patient/{patient_id}"), ("practitioner", actor), ("status", "fulfilled"), ("_count", "1")])
        return any(a.patient_id == patient_id and a.practitioner_id == practitioner_id and a.status == "fulfilled"
                   for a in (self._map(r) for r in found))

    def book(self, patient_id: str, slot: Slot, reason: str | None) -> Appointment:
        with self._writes:
            return self._book(patient_id, slot, reason)

    def _book(self, patient_id: str, slot: Slot, reason: str | None,
              exclude_id: str | None = None) -> Appointment:
        role = self._role(slot.practitioner_id)
        if slot.id:  # not every server refuses to double-book a slot: check it is still free first
            current, _ = self.client.read("Slot", slot.id)
            if (current.get("status") != "free" or mapping.from_instant(current["start"]) != slot.start
                    or mapping.from_instant(current["end"]) != slot.end):
                raise SlotUnavailable(TAKEN)
        for a in self.appointments(patient_id, datetime(1900, 1, 1)):
            if a.id != exclude_id and a.start < slot.end and slot.start < a.end:
                raise EhrError(f"The caller already has appointment {a.app_id or a.id} at that time.")
        location = next((ref for ref, name in self._load()[2].items() if name == slot.location), None)
        claimed = self.slot_management == "client" and slot.id is not None
        if claimed:
            self._claim(slot.id)  # two clients racing for one slot: only one If-Match update succeeds
        app_id = self.allocate()
        resource = mapping.appointment_resource(app_id, self.id_system, patient_id, role["practitioner"]["reference"],
                                                slot, location, reason)
        try:  # conditional create: a retry after a lost response finds this booking, never a second one
            created = self.client.create(resource, if_none_exist=f"identifier={self.id_system}|{app_id}")
        except FhirError as e:
            if claimed:
                self._release(slot.id)
            if e.status in (409, 412, 422):  # conflict / business-rule: the slot went meanwhile
                raise SlotUnavailable(TAKEN) from None
            raise
        except EhrError:
            if claimed:  # unreachable mid-create: the booking may exist; keep the slot claimed (safe side)
                logger.warning("FHIR create failed with the slot claimed; left busy for reconciliation")
            raise
        # A conditional create answers 200 with an EXISTING match: fine for our own retry, but if the
        # APT counter was reset it could be someone else's booking. Never report that as this one.
        if (created.get("status") != "booked" or mapping.from_instant(created.get("start", "")) != slot.start
                or mapping.from_instant(created.get("end", "")) != slot.end
                or not {f"Patient/{patient_id}", role["practitioner"]["reference"]} <= {
                    p.get("actor", {}).get("reference") for p in created.get("participant", [])}):
            raise EhrError(f"Appointment number {app_id} already exists in the EHR for a different booking. "
                           "Nothing was booked; staff must check the APT number counter.")
        return self._map(created)

    def cancel(self, appointment_id: str) -> Appointment:
        with self._writes:
            return self._cancel(appointment_id)

    def _cancel(self, appointment_id: str) -> Appointment:
        for attempt in (1, 2):
            resource, etag = self._find(appointment_id)
            if resource.get("status") == "cancelled":
                return self._map(resource)
            if resource.get("status") not in CHANGEABLE:
                raise EhrError(f"Appointment {appointment_id} is {resource.get('status')} and can't be cancelled.")
            try:
                cancelled = self.client.update(mapping.cancelled(resource), etag)
            except FhirError as e:
                if e.status != 412 or attempt == 2:  # 412: changed meanwhile; re-read and retry once
                    raise
                continue
            if self.slot_management == "client":
                for ref in resource.get("slot", []):
                    if slot_id := mapping.ref_id(ref.get("reference"), "Slot"):
                        self._release(slot_id)
            return self._map(cancelled)
        raise AssertionError("unreachable")

    # ---- client-managed slots (FHIR_SLOT_MANAGEMENT=client) -----------------------------------

    def _claim(self, slot_id: str) -> None:
        """free -> busy with If-Match on the version just read: a concurrent claim gets 412."""
        current, etag = self.client.read("Slot", slot_id)
        if current.get("status") != "free" or not etag:
            raise SlotUnavailable(TAKEN)
        try:
            self.client.update({**current, "status": "busy"}, etag)
        except FhirError as e:
            if e.status in (409, 412):
                raise SlotUnavailable(TAKEN) from None
            raise

    def _release(self, slot_id: str) -> None:
        """busy -> free, best effort: a slot left busy loses capacity but never double-books."""
        try:
            current, etag = self.client.read("Slot", slot_id)
            if current.get("status") == "busy":
                self.client.update({**current, "status": "free"}, etag)
        except EhrError:
            logger.warning("Couldn't free a FHIR slot after a cancel or failed booking; staff can free it")

    def reschedule(self, appointment_id: str, slot: Slot) -> Appointment:
        with self._writes:
            return self._reschedule(appointment_id, slot)

    def _reschedule(self, appointment_id: str, slot: Slot) -> Appointment:
        """Book first, then cancel. Re-read a failed cancellation before deciding whether to keep
        the new booking or roll it back. An unknown result requires staff reconciliation."""
        old = self.appointment(appointment_id)
        if old is None:
            raise EhrNotFound(f"No appointment {appointment_id}.")
        if old.status not in CHANGEABLE:
            raise EhrError(f"Appointment {appointment_id} is {old.status} and can't be moved.")
        new = self._book(old.patient_id, slot, old.reason, exclude_id=old.id)
        try:
            self.cancel(old.id)
        except EhrError:
            try:
                current = self.appointment(old.id)
            except EhrError:
                raise EhrError(f"The new booking {new.app_id} was created, but the original appointment's "
                               "status is unknown. Staff must review both before further changes.") from None
            if current is not None and current.status == "cancelled":
                return new  # cancellation committed, but its response was lost
            if current is None or current.status != "booked":
                raise EhrError(f"The new booking {new.app_id} was created, but the original appointment "
                               "changed unexpectedly. Staff must review both.") from None
            try:
                self.cancel(new.id)
            except EhrError:
                raise EhrError(f"Couldn't finish moving appointment {appointment_id}. The new booking "
                               f"{new.app_id} may also be active. Staff must review both.") from None
            raise EhrError(f"Couldn't move appointment {appointment_id}; it was left as it was.") from None
        return new
