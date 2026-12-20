"""Waitlist matching: find bookable openings for open waitlist entries and draft offers for staff.

Runs inside the automation loop, on its own interval (WAITLIST_SWEEP_SECONDS). For each open entry it
looks for the first free slot in the entry's window that the patient could actually book (same rules
as booking: their own appointments, age and new-patient rules, slots other callers hold) and was
not offered before. Then either:
- it drafts an SMS offer as a communication task left `submitted`. Staff approve each offer before
  anything is sent, and the text never says the slot is held; or
- with no textable number on file, no texting consent, or an opt-out, it records the opening on the
  waitlist entry for staff to phone the patient.

One opening per entry is open at a time, whether drafted as an offer or noted for a call. An
unapproved offer whose slot is gone is cancelled. An entry closes when its window passes or the patient
books with that provider inside it, and an offer left over from a closed entry is cancelled.
"""

import logging
from contextlib import closing
from datetime import date, datetime, time, timedelta

from app.agent.identity import phone_digits
from app.agent.orchestrator import TIME_OF_DAY, booking_problem, held_ranges
from app.agent.verifier import spoken_when
from app.core.clock import clinic_now
from app.core.config import settings
from app.db.database import connect
from app.ehr import EhrError
from app.profiles import active as business
from app.workflows.models import Actor, WorkflowError

logger = logging.getLogger(__name__)

SWEEP_ACTOR = "automation:waitlist"
OPEN = ("submitted", "in_review", "approved")
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
SCHEMA = """
CREATE TABLE IF NOT EXISTS waitlist_offers (
 clinic_id TEXT NOT NULL, task_id TEXT NOT NULL, doc_id TEXT NOT NULL, start_time TEXT NOT NULL,
 offer_task_id TEXT, status TEXT NOT NULL, created_at TEXT NOT NULL,
 PRIMARY KEY (clinic_id, task_id, doc_id, start_time)
);
"""


def offer_text(doctor_name: str, start: str) -> str:
    """Texts show on lock screens: a clinic's never names the doctor, specialty or reason."""
    p = business()
    phone = p.policies.get("main_phone", "")
    if p.clinical:
        return (f"{p.name}: an earlier appointment time has opened. Call {phone} to hear the details and book. "
                "It isn't held for you. Reply STOP to opt out.")
    return (f"{p.name}: {doctor_name} has an opening on {spoken_when(start)}. Call {phone} to book it. "
            "It isn't held for you. Reply STOP to opt out.")


class WaitlistSweep:
    def __init__(self, workflows, ehr, config=settings, clock=clinic_now):
        self.workflows, self.ehr, self.config, self.clock = workflows, ehr, config, clock
        self.actor = Actor(id=SWEEP_ACTOR, role="operator", clinic_id=workflows.clinic_id)
        from app.workflows.automation import SCHEMA as AUTOMATION_SCHEMA  # communication_preferences
        with closing(connect(workflows.db_path)) as conn:
            conn.executescript(AUTOMATION_SCHEMA + SCHEMA)

    def sweep(self) -> int:
        """Offers drafted (or openings recorded for a call) in this pass. Oldest entries first;
        list() returns at most 200 entries."""
        now, found = self.clock(), 0
        entries = sorted((t for t in self.workflows.list(self.actor, kind="waitlist") if t.status in OPEN),
                         key=lambda t: t.created_at)
        self._cancel_orphaned_offers({t.id for t in entries})
        for task in entries[:self.config.waitlist_offers_per_sweep]:
            try:
                found += self._entry(task, now)
            except (EhrError, WorkflowError) as e:  # one entry's failure never stops the others
                logger.warning("Waitlist entry %s skipped: %s", task.id, type(e).__name__)
        return found

    def _entry(self, task, now: datetime) -> int:
        p = task.payload
        if date.fromisoformat(p["latest_date"]) < now.date():
            self._close(task, "The waitlist window has passed.")
            return 0
        if self._got_earlier(task, now):
            self._close(task, "The patient now holds an earlier appointment with this provider.")
            return 0
        if self._offer_still_open(task, now):
            return 0
        slot = self._first_bookable(task, now)
        if slot is None:
            return 0
        return self._offer(task, slot, now)

    # ---- one open offer per entry ----------------------------------------------------------

    def _close(self, task, note: str) -> None:
        self.workflows.cancel(self.actor, task.id, task.revision, note=note)
        self._cancel_orphaned_offers(set())

    def _got_earlier(self, task, now: datetime) -> bool:
        """The patient booked or moved to what they waited for: an appointment with the provider before
        the one they held when joining, or, if they held none, any one inside the window."""
        p = task.payload
        last = datetime.combine(date.fromisoformat(p["latest_date"]) + timedelta(days=1), time.min)
        before = datetime.fromisoformat(p["current_start"]) if p.get("current_start") else last
        return any(a.practitioner_id == p["provider_id"] and a.start < before
                   for a in self.ehr.appointments(task.patient_id or "", now))

    def _cancel_orphaned_offers(self, open_entries: set[str]) -> None:
        """A drafted offer whose entry closed (staff, window, booking) must not stay approvable."""
        with closing(connect(self.workflows.db_path)) as conn:
            rows = conn.execute("SELECT * FROM waitlist_offers WHERE clinic_id=? AND status='drafted'",
                                (self.workflows.clinic_id,)).fetchall()
        for row in rows:
            if row["task_id"] in open_entries:
                continue
            if self.workflows.get(self.actor, row["task_id"]).status in OPEN:
                continue
            offer = self.workflows.get(self.actor, row["offer_task_id"])
            if offer.status in ("submitted", "in_review", "approved"):
                self.workflows.cancel(self.actor, offer.id, offer.revision, note="The waitlist entry closed.")
            self._mark(row, "withdrawn")

    def _offer_still_open(self, task, now: datetime) -> bool:
        with closing(connect(self.workflows.db_path)) as conn:
            row = conn.execute("SELECT * FROM waitlist_offers WHERE clinic_id=? AND task_id=? "
                               "AND status IN ('drafted', 'call')", (self.workflows.clinic_id, task.id)).fetchone()
        if row is None:
            return False
        if row["status"] == "call":  # noted for staff to phone: open while the slot can still be booked
            if self._still_bookable(task, row["doc_id"], row["start_time"], now):
                return True
            self._mark(row, "withdrawn")
            return False
        offer = self.workflows.get(self.actor, row["offer_task_id"])
        if offer.status not in OPEN:  # sent, failed, rejected or cancelled: a new opening may be offered
            self._mark(row, "closed")
            return False
        if offer.status != "approved" and not self._still_bookable(task, row["doc_id"], row["start_time"], now):
            self.workflows.cancel(self.actor, offer.id, offer.revision, note="The opening is gone.")
            self._mark(row, "withdrawn")
            return False
        return True

    def _mark(self, row, status: str) -> None:
        with self.workflows._write() as conn:
            conn.execute("UPDATE waitlist_offers SET status=? WHERE clinic_id=? AND task_id=? AND doc_id=? AND start_time=?",
                         (status, row["clinic_id"], row["task_id"], row["doc_id"], row["start_time"]))

    # ---- matching --------------------------------------------------------------------------

    def _candidates(self, task, now: datetime):
        p = task.payload
        doctor, patient = self.ehr.practitioner(p["provider_id"]), self.ehr.patient(task.patient_id or "")
        if doctor is None or patient is None:
            return None, None, []
        start = max(now, datetime.combine(date.fromisoformat(p["earliest_date"]), time.min))
        end = datetime.combine(date.fromisoformat(p["latest_date"]) + timedelta(days=1), time.min)
        part = TIME_OF_DAY.get(p.get("time_of_day") or "")
        if p.get("current_start"):  # only earlier than the appointment they already hold
            end = min(end, datetime.fromisoformat(p["current_start"]))
        with closing(connect(self.workflows.db_path)) as conn:
            held = held_ranges(conn, doctor.id, start, end, now)
        slots = [s for s in self.ehr.free_slots(doctor.id, start, end)
                 if s.start > now and (not p.get("preferred_days") or WEEKDAYS[s.start.weekday()] in p["preferred_days"])
                 and (part is None or part[0] <= s.start.time() <= part[1])
                 and not any(a < s.end and s.start < b for a, b in held)]
        return doctor, patient, slots

    def _first_bookable(self, task, now: datetime):
        doctor, patient, slots = self._candidates(task, now)
        if not slots:
            return None
        appointments = self.ehr.appointments(patient.id, now)
        with closing(connect(self.workflows.db_path)) as conn:
            offered = {r["start_time"] for r in conn.execute(
                "SELECT start_time FROM waitlist_offers WHERE clinic_id=? AND task_id=? AND doc_id=?",
                (self.workflows.clinic_id, task.id, doctor.id))}
        for slot in slots:
            if slot.start.isoformat(timespec="minutes") not in offered and not booking_problem(
                    self.ehr, patient, doctor, slot.start, slot.end, appointments):
                return doctor, patient, slot
        return None

    def _still_bookable(self, task, doc_id: str, start: str, now: datetime) -> bool:
        doctor, patient, slots = self._candidates(task, now)
        match = next((s for s in slots if doctor.id == doc_id and s.start.isoformat(timespec="minutes") == start), None)
        return match is not None and not booking_problem(self.ehr, patient, doctor, match.start, match.end,
                                                         self.ehr.appointments(patient.id, now))

    # ---- the offer -------------------------------------------------------------------------

    def _offer(self, task, found, now: datetime) -> int:
        doctor, patient, slot = found
        start = slot.start.isoformat(timespec="minutes")
        digits = phone_digits(patient.phone)
        # ponytail: a 10-digit number is assumed to be North American (+1); store E.164 numbers to go beyond.
        recipient = f"+1{digits}" if digits and not (patient.phone or "").strip().startswith("+") else (
            "+" + "".join(c for c in patient.phone if c.isdigit()) if digits else None)
        connector = "twilio.sms" if self.config.twilio_account_sid and self.config.twilio_from else "sandbox.message"
        reason = self._cannot_text(task, patient.id, recipient, connector)
        offer_id = None
        if reason is None:
            offer = self.workflows.submit(self.actor, "communication", {
                "connector_id": connector, "recipient": recipient, "consent": True,
                "subject": business().reword("Clinic notification"), "body": offer_text(doctor.name, start)},
                title="Waitlist opening offer", patient_id=patient.id,
                idempotency_key=f"waitlist:{task.id}:{doctor.id}:{start}")
            offer_id = offer.id
        with self.workflows._write() as conn:
            conn.execute("INSERT INTO waitlist_offers (clinic_id,task_id,doc_id,start_time,offer_task_id,status,"
                         "created_at) VALUES (?,?,?,?,?,?,?) ON CONFLICT DO NOTHING", (self.workflows.clinic_id, task.id, doctor.id, start,
                         offer_id, "drafted" if offer_id else "call", now.isoformat(timespec="seconds")))
            note = (f"Opening {start} with {doctor.name}: offer {offer_id} awaits staff approval." if offer_id else
                    f"Opening {start} with {doctor.name}: phone the patient ({reason}).")
            self.workflows._event(conn, task, self.actor, "waitlist_opening", note)
        return 1

    def _cannot_text(self, task, patient_id: str, recipient: str | None, connector: str) -> str | None:
        if not task.payload.get("consent"):
            return "no consent to text"
        if not recipient:
            return "no textable number on file"
        from app.workflows.sms_consent import SmsConsent
        with closing(connect(self.workflows.db_path)) as conn:
            opted_out = conn.execute(
                "SELECT 1 FROM communication_preferences WHERE clinic_id=? AND patient_id=? AND connector_id=? "
                "AND opted_out=1", (self.workflows.clinic_id, patient_id, connector)).fetchone()
        if opted_out or SmsConsent(self.workflows).preference(recipient)["recipient_suppressed"]:
            return "opted out of texts"
        return None
