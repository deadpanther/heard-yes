"""EhrPort over the seeded SQLite mock EHR (the default backend, and the reference implementation
the FHIR adapter is contract-tested against)."""

import json
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path

from app.booking_policy.availability import policy_slots
from app.booking_policy.models import BookingPolicy
from app.booking_policy.storage import read_policy
from app.core.clock import clinic_now
from app.core.config import Settings, settings
from app.db.database import connect
from app.ehr.models import Appointment, PatientRecord, Practitioner, Slot, WorkingHours
from app.ehr.port import EhrError, EhrNotFound, SlotUnavailable
from app.services.scheduling import slots_for_day

# The mock's status words -> FHIR R4 Appointment.status.
_STATUS = {"scheduled": "booked", "completed": "fulfilled", "cancelled": "cancelled", "no_show": "noshow"}


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="minutes")


def _practitioner(row: sqlite3.Row) -> Practitioner:
    return Practitioner(
        id=row["doc_id"], name=row["doc_name"], specialty=row["specialty"], credentials=row["credentials"],
        npi=row["npi"], languages=tuple(json.loads(row["languages"])), locations=tuple(json.loads(row["locations"])),
        accepting_new_patients=bool(row["accepting_new_patients"]),
        accepted_insurance=tuple(json.loads(row["accepted_insurance"])), bio=row["bio"],
        weekly_hours=tuple(WorkingHours(**h) for h in json.loads(row["doctor_time"])))


def _patient(row: sqlite3.Row) -> PatientRecord:
    return PatientRecord(row["patient_id"], row["first_name"], row["last_name"],
                         date.fromisoformat(row["dob"]), row["phone"])


def _appointment(row: sqlite3.Row) -> Appointment:
    return Appointment(
        id=row["app_id"], app_id=row["app_id"], patient_id=row["patient_id"], practitioner_id=row["doc_id"],
        start=datetime.fromisoformat(row["start_time"]), end=datetime.fromisoformat(row["end_time"]),
        location=row["location"], status=_STATUS.get(row["status"], "other"), reason=row["reason"])


class SqliteEhr:
    def __init__(self, db_path: str | Path | None = None, clock: Callable[[], datetime] = clinic_now,
                 connection: sqlite3.Connection | None = None, *, config: Settings = settings):
        self.config = config
        self.db_path = db_path or config.database_path
        self.clock = clock
        self.connection = connection

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        if self.connection is not None:
            yield self.connection
            return
        with closing(connect(self.db_path)) as conn:  # a connection per call: routes run on a thread pool
            yield conn

    def close(self) -> None:
        pass  # per-call connections are already closed; a supplied connection belongs to its caller

    # ---- patients ---------------------------------------------------------------------------

    def patients_named(self, first_name: str, last_name: str) -> list[PatientRecord]:
        with self._db() as conn:
            return [_patient(r) for r in conn.execute(
                "SELECT * FROM patients WHERE lower(first_name) = lower(?) AND lower(last_name) = lower(?)",
                (first_name.strip(), last_name.strip()))]

    def patient(self, patient_id: str) -> PatientRecord | None:
        with self._db() as conn:
            row = conn.execute("SELECT * FROM patients WHERE patient_id = ?", (patient_id,)).fetchone()
        return _patient(row) if row else None

    def find_patient(self, first_name: str, last_name: str, birth_date: date) -> PatientRecord | None:
        with self._db() as conn:
            rows = conn.execute(
                "SELECT * FROM patients WHERE lower(first_name) = lower(?) AND lower(last_name) = lower(?) "
                "AND dob = ?", (first_name.strip(), last_name.strip(), birth_date.isoformat())).fetchall()
        if len(rows) != 1:
            return None
        return _patient(rows[0])

    def patient_plan(self, patient_id: str) -> str | None:
        with self._db() as conn:
            row = conn.execute("SELECT insurance_provider FROM patients WHERE patient_id = ?", (patient_id,)).fetchone()
        return row["insurance_provider"] if row else None

    # ---- directory and availability -----------------------------------------------------------

    def practitioners(self) -> list[Practitioner]:
        with self._db() as conn:
            return [self._directory(conn, r) for r in conn.execute("SELECT * FROM doctors ORDER BY doc_id")]

    def practitioner(self, practitioner_id: str) -> Practitioner | None:
        with self._db() as conn:
            row = conn.execute("SELECT * FROM doctors WHERE doc_id = ?", (practitioner_id.upper(),)).fetchone()
            return self._directory(conn, row) if row else None

    def _policy(self, conn: sqlite3.Connection, provider_id: str) -> BookingPolicy | None:
        try:
            return read_policy(conn, self.config.clinic_id, provider_id, self.config.clinic_timezone or 'server-local')
        except ValueError:
            raise EhrError('Booking settings need admin review. Check the provider’s rules and clinic timezone.') from None

    def _directory(self, conn: sqlite3.Connection, row: sqlite3.Row) -> Practitioner:
        practitioner = _practitioner(row)
        # The directory remains readable for admin recovery after a timezone change.
        policy = read_policy(conn, settings.clinic_id, row['doc_id'], None)
        if policy is None:
            return practitioner
        # The port's weekly-only directory cannot represent dated exceptions. Leaving it
        # unknown makes the agent use date-specific slots instead of claiming an exceptional
        # open day is off (or a closed day is a regular working day).
        if policy.exceptions:
            return replace(practitioner, weekly_hours=None)
        return replace(practitioner, weekly_hours=tuple(WorkingHours(**w.model_dump()) for w in policy.weekly_windows))

    def free_slots(self, practitioner_id: str, start: datetime, end: datetime) -> list[Slot]:
        with self._db() as conn:
            return self._free(conn, practitioner_id, start, end)

    def _free(self, conn: sqlite3.Connection, practitioner_id: str, start: datetime, end: datetime) -> list[Slot]:
        if start.tzinfo is not None or end.tzinfo is not None:
            raise EhrError('Use naive clinic-local times, without timezone offsets.')
        doctor = conn.execute("SELECT * FROM doctors WHERE doc_id = ?", (practitioner_id.upper(),)).fetchone()
        if doctor is None:
            raise EhrNotFound(f"No practitioner {practitioner_id}.")
        policy = self._policy(conn, doctor['doc_id'])
        if policy is not None:
            # Both appointments contribute buffers. A returned slot may also end after
            # the search window, which limits starts only. Include those conflicts without
            # decoding a provider's entire history while a booking holds the writer lock.
            padding = timedelta(minutes=policy.buffer_before_minutes + policy.buffer_after_minutes)
            occupied_after = start - padding
            occupied_before = end + timedelta(minutes=policy.duration_minutes) + padding
            booked = [(datetime.fromisoformat(r['start_time']), datetime.fromisoformat(r['end_time']))
                      for r in conn.execute('SELECT start_time,end_time FROM appointments '
                                            "WHERE doc_id=? AND status != 'cancelled' "
                                            'AND start_time < ? AND end_time > ?',
                                            (doctor['doc_id'], occupied_before.isoformat(), occupied_after.isoformat()))]
            days = (start.date() + timedelta(days=n) for n in range((end.date() - start.date()).days + 1))
            return [slot for day in days for slot in policy_slots(policy, doctor['doc_id'], day, booked)
                    if start <= slot.start < end]
        booked = [(datetime.fromisoformat(r["start_time"]), datetime.fromisoformat(r["end_time"])) for r in conn.execute(
            "SELECT start_time, end_time FROM appointments WHERE doc_id = ? AND status != 'cancelled' "
            "AND start_time < ? AND end_time > ?", (doctor["doc_id"], _iso(end), _iso(start)))]
        schedule, minutes = json.loads(doctor["doctor_time"]), doctor["slot_minutes"]
        days = (start.date() + timedelta(days=n) for n in range((end.date() - start.date()).days + 1))
        return [Slot(doctor["doc_id"], s["start"], s["end"], s["location"])
                for day in days for s in slots_for_day(schedule, minutes, day)
                if start <= s["start"] < end and not any(b0 < s["end"] and s["start"] < b1 for b0, b1 in booked)]

    # ---- appointments -------------------------------------------------------------------------

    def appointments(self, patient_id: str, since: datetime) -> list[Appointment]:
        with self._db() as conn:
            return [_appointment(r) for r in conn.execute(
                "SELECT * FROM appointments WHERE patient_id = ? AND status = 'scheduled' AND start_time > ? "
                "ORDER BY start_time", (patient_id, _iso(since)))]

    def appointment(self, appointment_id: str) -> Appointment | None:
        with self._db() as conn:
            row = conn.execute("SELECT * FROM appointments WHERE app_id = ?", (appointment_id.upper(),)).fetchone()
        return _appointment(row) if row else None

    def has_fulfilled_visit(self, patient_id: str, practitioner_id: str) -> bool:
        with self._db() as conn:
            return conn.execute(
                "SELECT 1 FROM appointments WHERE patient_id = ? AND doc_id = ? AND status = 'completed'",
                (patient_id, practitioner_id.upper())).fetchone() is not None

    def book(self, patient_id: str, slot: Slot, reason: str | None) -> Appointment:
        with self._db() as conn, conn:
            conn.execute("BEGIN IMMEDIATE")  # check-then-insert can't race another booking
            app_id = self._insert(conn, patient_id, slot, reason)
            conn.commit()
        return self.appointment(app_id)

    def cancel(self, appointment_id: str) -> Appointment:
        with self._db() as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            self._cancel(conn, appointment_id)
            conn.commit()
        return self.appointment(appointment_id)

    def reschedule(self, appointment_id: str, slot: Slot) -> Appointment:
        with self._db() as conn, conn:  # one transaction: both changes or neither, including supplied connections
            conn.execute("BEGIN IMMEDIATE")
            old = self._cancel(conn, appointment_id)
            if old["status"] != "scheduled":  # already cancelled: nothing to move (closing rolls back)
                raise EhrError(f"Appointment {old['app_id']} is cancelled and can't be moved.")
            app_id = self._insert(conn, old["patient_id"], slot, old["reason"])
            conn.commit()
        return self.appointment(app_id)

    def _cancel(self, conn: sqlite3.Connection, appointment_id: str) -> sqlite3.Row:
        row = conn.execute("SELECT * FROM appointments WHERE app_id = ?", (appointment_id.upper(),)).fetchone()
        if row is None:
            raise EhrNotFound(f"No appointment {appointment_id}.")
        if row["status"] not in ("scheduled", "cancelled"):
            raise EhrError(f"Appointment {row['app_id']} is {_STATUS.get(row['status'], 'closed')} and can't be changed.")
        conn.execute("UPDATE appointments SET status = 'cancelled' WHERE id = ?", (row["id"],))
        return row

    def _insert(self, conn: sqlite3.Connection, patient_id: str, slot: Slot, reason: str | None) -> str:
        if not any(s == slot for s in self._free(conn, slot.practitioner_id, slot.start, slot.end)):
            raise SlotUnavailable("That slot was just taken or changed. Offer another time.")
        clash = conn.execute(
            "SELECT app_id FROM appointments WHERE patient_id = ? AND status = 'scheduled' "
            "AND start_time < ? AND end_time > ?", (patient_id, _iso(slot.end), _iso(slot.start))).fetchone()
        if clash:
            raise EhrError(f"The caller already has appointment {clash['app_id']} at that time.")
        app_id = f"APT-{conn.execute('SELECT COALESCE(MAX(id), 0) + 1 FROM appointments').fetchone()[0]:05d}"
        try:
            conn.execute(
                "INSERT INTO appointments (app_id, patient_id, doc_id, start_time, end_time, location, reason, "
                "status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, 'scheduled', ?)",
                (app_id, patient_id, slot.practitioner_id.upper(), _iso(slot.start), _iso(slot.end), slot.location,
                 reason, _iso(self.clock())))
        except sqlite3.IntegrityError:  # final race guard: partial unique index on live slots
            raise SlotUnavailable("That slot was just taken. Offer another time.") from None
        return app_id
