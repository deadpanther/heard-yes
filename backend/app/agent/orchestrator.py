"""SchedulingOrchestrator: the single owner of SchedulingState and of every appointment write.

Agents never touch the database or booking state directly; the scheduling tools are thin
adapters over this class. Changes follow a two-step protocol:

  prepare_*  (caller turn N)  validate, place a slot hold, store a PendingAction whose
                              code-written read-back the caller hears;
  confirm()  (turn > N, caller said yes)  re-check and execute through the EHR adapter,
                              then append a Transaction to the ledger for the verifier.

Several changes in one call (cancel X and book Y, two bookings) are kept in order: the first
is read back (state.pending), the rest wait in state.queued with their own holds. One yes
executes only the action that was read back; the next one is then read back by code.
"""

import re
import logging
from collections.abc import Callable, Iterable, Iterator
from contextlib import closing, contextmanager
from dataclasses import asdict, replace
from datetime import date, datetime, time, timedelta
from pathlib import Path

from app.agent.clinic import visit_prep
from app.agent.normalize import normalize_for_speech
from app.agent.state import (
    CallerDetails, ConversationState, DoctorRef, IdentityState, PendingAction, SchedulingRequest,
    SchedulingState, Transaction,
)
from app.agent.tools.base import ToolError
from app.agent.verifier import stated_times
from app.profiles import active as business
from app.core.availability import merge_intervals
from app.core.clock import clinic_now
from app.core.config import settings
from app.db.backend import Connection, begin_write
from app.db.backend import DB_ERRORS, INTEGRITY_ERRORS
from app.db.database import connect
from app.services.holds import own_hold_is_active, place_hold, release_hold
from app.services.scheduling import WEEKDAYS
from app.ehr import EhrError, EhrPort, SlotUnavailable, ehr_from_settings
from app.ehr.models import Appointment, PatientRecord, Practitioner, Slot

MAX_SEARCH_DAYS = 30
logger = logging.getLogger(__name__)
REQUEST_FIELDS = ("specialty", "doc_id", "preferred_date", "preferred_time", "location", "reason", "app_id")
# Caller-stated search preferences; cleared once a booking or move is done (the next visit differs).
TIME_PREFERENCES = ("preferred_days", "time_of_day", "earliest_time", "latest_time", "earliest_date", "latest_date",
                    "preferred_date", "preferred_time")
# A range (low bound, high bound[, time of day]): a lone newer bound narrows it ("after 2" then "before 4"
# means 2-to-4); anything else replaces the whole group ("10 AM?" then "after 2" means after 2, not 2-to-10).
_REQUEST_GROUPS = (("earliest_time", "latest_time", "time_of_day"), ("earliest_date", "latest_date"))
TIME_OF_DAY = {"morning": (time(0, 0), time(11, 59)), "afternoon": (time(12, 0), time(17, 59)),
               "evening": (time(17, 0), time(23, 59))}
NO_REASON = "Not stated"
# Words that name an action in the caller's yes. A yes naming another action isn't consent to this one.
_ACTION_WORDS = {"book": re.compile(r"\b(book|schedul|reserve)", re.I), "cancel": re.compile(r"\bcancel", re.I),
                 "reschedule": re.compile(r"\b(move|moving|reschedul|change)", re.I)}
_CONSENTS_TO = {"book": {"book", "reschedule"}, "cancel": {"cancel"}, "reschedule": {"reschedule"}}


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="minutes")


def parse_date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ToolError(f"Bad date '{value}'. Use YYYY-MM-DD.") from None


def parse_start(value: str) -> datetime:
    try:
        return datetime.fromisoformat(value).replace(second=0, microsecond=0)
    except ValueError:
        raise ToolError(f"Bad time '{value}'. Use YYYY-MM-DDTHH:MM.") from None


def _maybe(parse, value: str | None):
    try:
        return parse(value) if value else None
    except ValueError:
        return None


def _age_on(dob: str, day: date) -> int:
    born = date.fromisoformat(dob)
    return day.year - born.year - ((day.month, day.day) < (born.month, born.day))


def _contains(haystack: str, needle: str | None) -> bool:
    return needle is None or needle.lower() in haystack.lower()


def consent_covers(said: str, kind: str) -> bool:
    """A yes applies to the read-back the caller just heard, unless their words name a different
    action ("Yes, book the neurology one" is not a yes to a pending cancellation)."""
    named = [k for k, words in _ACTION_WORDS.items() if words.search(said)]
    return not named or any(kind in _CONSENTS_TO[k] for k in named)


def _mentions(said: str, p: PendingAction) -> bool:
    """The caller's words name this change's doctor (last name), specialty or appointment ID."""
    return any(w and re.search(rf"\b{re.escape(w)}\b", said, re.I)
               for w in (p.doctor_name.split()[-1], p.specialty, p.app_id))


def held_ranges(conn, doc_id: str, start: datetime, end: datetime, now: datetime,
                except_session: str | None = None) -> list[tuple[datetime, datetime]]:
    """Slots other sessions are holding for a read-back, overlapping [start, end)."""
    rows = conn.execute(
        "SELECT start_time, end_time FROM slot_holds WHERE doc_id = ? AND start_time < ? "
        "AND end_time > ? AND expires_at > ? AND session_id != ?",
        (doc_id, _iso(end), _iso(start), now.isoformat(timespec="seconds"), except_session or ""))
    return [(datetime.fromisoformat(r[0]), datetime.fromisoformat(r[1])) for r in rows]


def booking_problem(ehr: EhrPort, patient: PatientRecord, doctor: Practitioner, start: datetime, end: datetime,
                    appointments: list[Appointment], exclude_app_id: str | None = None) -> str | None:
    """Why this patient can't book this slot (their own clash, the pediatric age rule, the new-patient
    rule), or None. Shared by booking and the waitlist sweep, so an offer is always bookable."""
    for a in appointments:
        if (exclude_app_id is None or exclude_app_id not in (a.id, a.app_id)) and a.start < end and start < a.end:
            return f"The caller already has appointment {a.app_id or a.id} at that time."
    if "pediatric" in doctor.specialty.lower() and _age_on(patient.birth_date.isoformat(), start.date()) >= 18:
        return "Pediatrics only sees patients under 18."
    if doctor.accepting_new_patients is False and not ehr.has_fulfilled_visit(patient.id, doctor.id):
        return f"Doctor {doctor.name} is not accepting new patients."
    return None


def _booking_read_back(doctor: str, start: str, location: str, patient: str | None) -> str:
    who = f" for {patient}" if patient else ""
    notice = business().booking_notice
    return business().reword((notice + ' ' if notice else '')
                            + f"To confirm, that's Doctor {doctor} on {start} at {location}{who}. Shall I book it?")


def describe_window(window: dict) -> str:
    parts = []
    if "weekdays" in window:
        parts.append("only " + ", ".join(window["weekdays"]))
    if "earliest" in window:
        parts.append(f"starting at or after {window['earliest']:%H:%M}")
    if "latest" in window:
        parts.append(f"starting at or before {window['latest']:%H:%M}")
    if "from_date" in window:
        parts.append(f"from {window['from_date']}")
    if "to_date" in window:
        parts.append(f"until {window['to_date']}")
    return "; ".join(parts)


def _doctor_summary(doctor: Practitioner) -> dict:
    return {
        "doc_id": doctor.id, "name": doctor.name, "credentials": doctor.credentials,
        "specialty": doctor.specialty, "locations": list(doctor.locations),
        "languages": list(doctor.languages),
        "weekly_hours": [asdict(h) for h in doctor.weekly_hours] if doctor.weekly_hours is not None else None,
        "accepting_new_patients": doctor.accepting_new_patients,
        "accepted_insurance": list(doctor.accepted_insurance) if doctor.accepted_insurance is not None else None,
        "bio": doctor.bio,
    }


class SchedulingOrchestrator:
    def __init__(
        self,
        state: SchedulingState,
        identity: IdentityState,
        conversation: ConversationState,
        db_path: str | Path | None = None,
        clock: Callable[[], datetime] = clinic_now,
        hold_minutes: int | None = None,
        ehr: EhrPort | None = None,
    ):
        self.state = state
        self.identity = identity  # read-only here; identity module owns verification
        self.conversation = conversation  # read turn/confirmation/session; record intents
        self.db_path = db_path
        self.clock = clock
        self.ehr = ehr if ehr is not None else ehr_from_settings(db_path=db_path, clock=clock)
        self.hold_minutes = hold_minutes or settings.hold_minutes
        # (caller turn, the request before it, fields the caller stated in it)
        self._this_turn: tuple[int, SchedulingRequest, frozenset[str]] | None = None

    # ---- infrastructure ------------------------------------------------------

    @contextmanager
    def _db(self) -> Iterator[Connection]:
        # New connection per call: FastAPI runs sync handlers on a thread pool.
        with closing(connect(self.db_path)) as conn:
            yield conn

    @property
    def _session(self) -> str:
        return self.conversation.session_id

    def _note_intent(self, intent: str) -> None:
        """Intents recorded from actions taken, so tracking never depends on the model."""
        self.conversation.add_intents([intent])

    def _remember(self, values: Iterable[str | None]) -> None:
        """Clock times the caller may now hear (HH:MM), for the verifier's offered-times check."""
        times = {v[11:16] if "T" in v else v[:5] for v in values if v}
        self.state.known_times = self.state.known_times | times

    def note_times(self, text: str | None) -> None:
        """Times the caller said, or from the patient's memory, are fine to repeat ("3 PM isn't open")."""
        if text:
            self.state.known_times = self.state.known_times | stated_times(normalize_for_speech(text))

    def _track(self, doctors: list[Practitioner], focus: bool) -> None:
        """Remember doctors discussed, so pronouns resolve across turns and agents."""
        refs = {d.id: DoctorRef(d.id, d.name, d.specialty) for d in doctors}
        self.state.discussed_doctors = {**self.state.discussed_doctors, **refs}
        if focus and len(refs) == 1:
            self.state.focus_doc_id = next(iter(refs))

    def _doctor(self, doc_id: str) -> Practitioner:
        doctor = self.ehr.practitioner(doc_id)
        if doctor is None:
            raise ToolError(f"No doctor with ID {doc_id}. Use search_doctors.")
        return doctor

    def _verified_patient(self) -> PatientRecord:
        patient_id = self.identity.verified_patient_id
        if patient_id is None:
            raise ToolError("Caller is not verified. Collect the patient's name and date of birth, then call "
                            "verify_patient.")
        patient = self.ehr.patient(patient_id)
        if patient is None:
            raise ToolError("The verified patient's record is no longer available. Ask clinic staff to help.")
        return patient

    def _patient_name(self) -> str | None:
        claims = self.identity.claims
        return f"{claims.first_name} {claims.last_name}" if self.identity.verified_patient_id else None

    def patient_plan(self) -> str | None:
        patient_id = self.identity.verified_patient_id
        return self.ehr.patient_plan(patient_id) if patient_id else None

    def _owned_live_appointment(self, app_id: str, patient_id: str) -> Appointment:
        appointment = self.ehr.appointment(app_id)
        if appointment is None or appointment.patient_id != patient_id:
            raise ToolError(f"No appointment {app_id} found for this patient.")
        if appointment.status != "booked" or appointment.start <= self.clock():
            raise ToolError(f"Appointment {app_id} is {appointment.status} or in the past and can't be changed.")
        return appointment

    def _all_pending(self) -> list[PendingAction]:
        return [p for p in (self.state.pending, *self.state.queued) if p]

    def _patient_appointments(self) -> list[Appointment]:
        patient_id = self.identity.verified_patient_id
        return self.ehr.appointments(patient_id, datetime(1900, 1, 1)) if patient_id else []

    def _patient_busy(self, exclude_app_id: str | None = None,
                      skip: Iterable[PendingAction] = ()) -> list[tuple[datetime, datetime]]:
        busy = [(a.start, a.end) for a in self._patient_appointments()
                if exclude_app_id not in (a.id, a.app_id) or exclude_app_id is None]
        skip = [*skip, *([self.state.pending] if self._declined() else [])]
        return busy + [(datetime.fromisoformat(p.start_time), datetime.fromisoformat(p.end_time))
                       for p in self._all_pending() if p.kind != "cancel" and p not in skip]

    def _available_range(self, conn, doc_id: str, start: datetime, end: datetime, busy) -> list[Slot]:
        holds = held_ranges(conn, doc_id, start, end, self.clock(), except_session=self._session)
        blocked = [*busy, *holds]
        return [s for s in self.ehr.free_slots(doc_id, start, end)
                if s.start > self.clock() and not any(b0 < s.end and s.start < b1 for b0, b1 in blocked)]

    def _open_slots(self, conn, doc_id: str, day: date, busy) -> list[Slot]:
        return self._available_range(conn, doc_id, datetime.combine(day, time.min),
                                     datetime.combine(day + timedelta(days=1), time.min), busy)

    def _search(self, conn, doctors: list[Practitioner], busy, limit: int, location=None, weekdays=None,
                earliest: time | None = None, latest: time | None = None, from_date: date | None = None,
                to_date: date | None = None) -> list[dict]:
        start_day = max(from_date or self.clock().date(), self.clock().date())
        end_day = min(start_day + timedelta(days=MAX_SEARCH_DAYS),
                      to_date + timedelta(days=1) if to_date else date.max)
        if end_day <= start_day:
            return []
        found = [
            {"doc_id": d.id, "doctor": d.name, "start_time": _iso(s.start),
             "weekday": s.start.strftime("%A"), "location": s.location}
            for d in doctors
            for s in self._available_range(conn, d.id, datetime.combine(start_day, time.min),
                                            datetime.combine(end_day, time.min), busy)
            if (not weekdays or WEEKDAYS[s.start.weekday()] in weekdays)
            and (earliest is None or s.start.time() >= earliest)
            and (latest is None or s.start.time() <= latest) and _contains(s.location, location)
        ]
        found = sorted(found, key=lambda s: s["start_time"])[:limit]
        self._remember(s["start_time"] for s in found)
        return found

    def _find_open_slot(self, conn, doctor: Practitioner, start: datetime, exclude_app_id: str | None = None,
                        skip: Iterable[PendingAction] = ()) -> Slot:
        if start <= self.clock():
            raise ToolError("That time is in the past.")
        busy = self._patient_busy(exclude_app_id, skip)
        matches = [s for s in self._open_slots(conn, doctor.id, start.date(), busy) if s.start == start]
        if not matches:
            raise ToolError("That time is not open for this doctor (or the caller is busy then). "
                            "Check availability again.")
        if len(matches) > 1:
            raise ToolError("Several slots match that doctor and time. Clinic staff must select the location.")
        return matches[0]

    def _check_patient_rules(self, patient: PatientRecord, doctor: Practitioner, start: str, end: str,
                             exclude_app_id: str | None = None) -> None:
        problem = booking_problem(self.ehr, patient, doctor, datetime.fromisoformat(start), datetime.fromisoformat(end),
                                  self._patient_appointments(), exclude_app_id)
        if problem:
            raise ToolError(problem)

    # ---- request details -------------------------------------------------------

    def update_request(self, details: CallerDetails) -> None:
        self.merge_request(**{k: getattr(details, k) for k in REQUEST_FIELDS})

    def merge_request(self, **fields: str | None) -> None:
        """Caller-stated visit details (triage every turn, or update_caller_details). The latest
        stated value wins; None never erases what is on file, except within a _REQUEST_GROUPS group."""
        updates = {k: v.strip() for k, v in fields.items() if v and v.strip()}
        nulls = {f for group in _REQUEST_GROUPS for f in self._cleared_by(group, updates)}
        before, stated = self._turn_start()
        self._this_turn = (self.conversation.caller_turn, before, stated | updates.keys() | nulls)
        self.state.request = replace(self.state.request, **dict.fromkeys(nulls), **updates)

    def _cleared_by(self, group: tuple[str, ...], updates: dict) -> list[str]:
        """The group fields a new statement clears. A lone bound narrows the range on file and drops the
        time of day; a full range or time of day replaces the group, as does a bound after an exact pick
        or one that would invert the range (equal times are a pick, not a range)."""
        said = updates.keys() & set(group)
        if not said:
            return []
        lo_key, hi_key, *tod = group
        old_lo, old_hi = getattr(self.state.request, lo_key), getattr(self.state.request, hi_key)
        is_time = lo_key == "earliest_time"
        lo, hi = (_maybe(time.fromisoformat if is_time else date.fromisoformat, updates.get(k, old))
                  for k, old in ((lo_key, old_lo), (hi_key, old_hi)))
        narrows = (len(said) == 1 and not said & set(tod) and (old_lo is None or old_lo != old_hi)
                   and (lo is None or hi is None or (lo < hi if is_time else lo <= hi)))
        return tod if narrows else [f for f in group if f not in said]

    def _turn_start(self) -> tuple[SchedulingRequest, frozenset[str]]:
        """The request as this caller turn began, and the fields stated in the turn so far."""
        t = self._this_turn
        return t[1:] if t and t[0] == self.conversation.caller_turn else (self.state.request, frozenset())

    def caller_window(self) -> dict:
        """The caller's stated day/time preferences as search defaults (weekdays, earliest/latest
        start time, from/to date). An exact time ("at 10") is a pick, not a range: not applied."""
        r, today = self.state.request, self.clock().date()
        window: dict = {}
        days = [d.strip() for d in (r.preferred_days or "").split(",") if d.strip() in WEEKDAYS]
        if 0 < len(days) < 7:
            window["weekdays"] = days
        lo, hi = _maybe(time.fromisoformat, r.earliest_time), _maybe(time.fromisoformat, r.latest_time)
        if lo is not None and lo == hi:
            lo = hi = None
        if lo is None and hi is None and r.time_of_day in TIME_OF_DAY:
            lo, hi = TIME_OF_DAY[r.time_of_day]
        if lo is not None and hi is not None and lo > hi:
            hi = None  # never an inverted range: the start wins, as in _search_params
        window.update({k: v for k, v in (("earliest", lo), ("latest", hi)) if v is not None})
        start, end = _maybe(date.fromisoformat, r.earliest_date), _maybe(date.fromisoformat, r.latest_date)
        if start and end and start > end:
            end = None
        if start and start > today:
            window["from_date"] = start
        if end and end >= today:  # "today" bounds the search too; a window already over is stale
            window["to_date"] = end
        return window

    def _search_params(self, weekdays, earliest, latest, from_date, use_preferences: bool) -> tuple[dict, str]:
        """Explicit tool arguments win for days and times; the caller's date window still bounds a
        search the model started too early (models default from_date to today)."""
        window = self.caller_window() if use_preferences else {}
        explicit_time = earliest is not None or latest is not None
        params = {
            "weekdays": weekdays or window.get("weekdays"),
            "earliest": earliest if explicit_time else window.get("earliest"),
            "latest": latest if explicit_time else window.get("latest"),
            "from_date": max([d for d in (from_date, window.get("from_date")) if d], default=None),
            "to_date": window.get("to_date"),
        }
        if params["from_date"] and params["to_date"] and params["from_date"] > params["to_date"]:
            params["to_date"] = None  # the model asked for later dates on purpose
        used = {k: v for k, v in window.items() if params.get(k) == v}
        return params, describe_window(used)

    # ---- discovery ---------------------------------------------------------------

    def search_doctors(self, specialty=None, name=None, location=None, language=None,
                       insurance=None, include_next_available=False, ignore_preferences=False) -> list[dict]:
        window = {} if ignore_preferences else self.caller_window()
        plan = self.patient_plan()
        doctors = [d for d in self.ehr.practitioners()
                   if _contains(d.specialty, specialty) and _contains(d.name, name)
                   and _contains(" ".join(d.locations), location) and _contains(" ".join(d.languages), language)
                   and (d.accepted_insurance is None or _contains(" ".join(d.accepted_insurance), insurance))]
        with self._db() as conn:
            busy = self._patient_busy()
            results = []
            for doctor in doctors:
                entry = _doctor_summary(doctor)
                if plan:
                    entry["takes_patient_insurance"] = (plan in doctor.accepted_insurance
                                                        if doctor.accepted_insurance is not None else None)
                if insurance and doctor.accepted_insurance is None:
                    entry["insurance_match_unknown"] = True
                if doctor.weekly_hours is not None:
                    self._remember(t for h in doctor.weekly_hours for t in (h.start, h.end))
                if include_next_available:
                    nxt = self._search(conn, [doctor], busy, 1, location=location, **window)
                    entry["next_available"] = nxt[0] if nxt else None
                    if window:
                        entry["caller_preferences_applied"] = describe_window(window)
                        if not nxt:
                            entry["next_available_any_time"] = (
                                self._search(conn, [doctor], busy, 1, location=location,
                                             from_date=window.get("from_date")) or [None])[0]
                results.append(entry)
        self._track(doctors, focus=bool(name))
        self._note_intent("doctor_info" if name else "discover_doctors")
        return results

    def availability(self, doc_id: str, day: date, ignore_preferences: bool = False) -> dict:
        doctor = self._doctor(doc_id)
        with self._db() as conn:
            slots = self._open_slots(conn, doctor.id, day, self._patient_busy())
        self._track([doctor], focus=True)
        self._note_intent("check_availability")
        window = {} if ignore_preferences else self.caller_window()
        times = {k: window[k] for k in ("earliest", "latest") if k in window}
        fitting = [s for s in slots if times.get("earliest", time.min) <= s.start.time() <= times.get("latest", time.max)]
        free = [{"start": a.strftime("%H:%M"), "end": b.strftime("%H:%M"), "location": location}
                for location in sorted({s.location for s in slots})
                for a, b in merge_intervals((s.start, s.end) for s in slots if s.location == location)]
        self._remember([*(_iso(s.start) for s in slots), *(t for w in free for t in (w["start"], w["end"]))])
        result = {
            "doc_id": doctor.id, "doctor": doctor.name, "date": day.isoformat(), "weekday": day.strftime("%A"),
            "works_this_day": (any(h.day == WEEKDAYS[day.weekday()] for h in doctor.weekly_hours)
                               if doctor.weekly_hours is not None else (True if slots else None)),
            "free_windows": free,
            "bookable_slots": [{"start_time": _iso(s.start), "location": s.location} for s in fitting],
        }
        if len(fitting) < len(slots):
            result["caller_preferences_applied"] = describe_window(times)
            if not fitting:
                result["other_open_times_this_day"] = [_iso(s.start) for s in slots[:3]]
        return result

    def next_available(self, doc_id=None, specialty=None, location=None, from_date: date | None = None,
                       weekdays=None, earliest: time | None = None, latest: time | None = None, limit=3,
                       to_date: date | None = None) -> list[dict]:
        if not (doc_id or specialty):
            raise ToolError("Give doc_id or specialty.")
        doctors = ([self._doctor(doc_id)] if doc_id else self.ehr.practitioners())
        doctors = [d for d in doctors if _contains(d.specialty, specialty)]
        if not doctors:
            raise ToolError("No matching doctor. Use search_doctors.")
        with self._db() as conn:
            found = self._search(conn, doctors, self._patient_busy(), limit, location, weekdays, earliest,
                                 latest, from_date, to_date)
        self._track(doctors, focus=doc_id is not None)
        self._note_intent("check_availability")
        return found

    def find_slots(self, doc_id=None, specialty=None, location=None, from_date: date | None = None, weekdays=None,
                   earliest: time | None = None, latest: time | None = None, limit=3,
                   ignore_preferences=False) -> dict:
        """next_available with the caller's stated preferences as defaults. When nothing fits them,
        says so and returns the nearest other times: any day and time from the caller's start date
        (the model often passes the caller's days and times explicitly; reusing them finds nothing)."""
        params, applied = self._search_params(weekdays, earliest, latest, from_date, not ignore_preferences)
        slots = self.next_available(doc_id, specialty, location, limit=limit, **params)
        result: dict = {"slots": slots}
        if applied:
            result["caller_preferences_applied"] = applied
            if not slots:
                result["no_slot_fits_caller_preferences"] = True
                result["nearest_other_times"] = self.next_available(
                    doc_id, specialty, location, params["from_date"], limit=3)
        return result

    def list_appointments(self) -> list[dict]:
        patient = self._verified_patient()
        appointments = self.ehr.appointments(patient.id, self.clock())
        rows = []
        for a in appointments:
            doctor = self.ehr.practitioner(a.practitioner_id)
            rows.append({"app_id": a.app_id or a.id, "start_time": _iso(a.start), "location": a.location,
                         "reason": a.reason, "doc_name": doctor.name if doctor else "Unknown practitioner",
                         "specialty": doctor.specialty if doctor else "Unknown"})
        self.state.known_app_ids |= {r["app_id"] for r in rows}
        self.state.listed = {**self.state.listed, **{r["app_id"]: (r["start_time"], r["doc_name"]) for r in rows}}
        self._remember(r["start_time"] for r in rows)
        self._note_intent("view_appointments")
        return rows

    # ---- two-step changes ----------------------------------------------------------

    def _hold(self, conn, doctor: Practitioner, slot: Slot) -> dict:
        try:
            return place_hold(conn, self._session, doctor.id, slot.start, slot.end,
                              slot.location, self.clock(), self.hold_minutes)
        except INTEGRITY_ERRORS:
            raise ToolError("Another caller is holding that slot right now. Offer a different time.") from None

    @staticmethod
    def _release(conn, actions: Iterable[PendingAction]) -> None:
        for a in actions:
            if a.hold_id:
                release_hold(conn, a.hold_id)

    def _replaced(self, kind: str, doc_id: str, app_id: str | None) -> list[PendingAction]:
        """Prepared actions a new one replaces: an earlier choice for the same thing (same doctor
        for a booking, same appointment otherwise) and the read-back the caller just declined."""
        same = [p for p in self._all_pending() if p.kind == kind
                and (p.app_id == app_id if (app_id or p.app_id) else p.doc_id == doc_id)]
        head = self.state.pending
        declined = [head] if self._declined() and head not in same else []
        return same + declined

    def _declined(self) -> bool:
        """The caller said no to the read-back they heard on an earlier turn (not to one prepared
        this turn, so a second prepare after a "no" never replaces the first), now or before."""
        head = self.state.pending
        return bool(head and (head.declined or (self.conversation.confirmation == "no"
                                                and head.created_turn < self.conversation.caller_turn)))

    def note_declined(self) -> None:
        """The caller said no to the read-back in front of them. Called with triage, before any tool
        runs this turn. Remembered: a later yes never confirms it, and the next prepare replaces it."""
        if self.state.pending:
            self.state.pending = replace(self.state.pending, declined=True)

    def read_back_unheard(self) -> None:
        """Voice: the reply carrying this turn's read-back was skipped or cut off. It counts as read
        back on the caller's next turn instead (code says it again then), so no yes before covers it."""
        p = self.state.pending
        if p and p.created_turn == self.conversation.caller_turn:
            self.state.pending = replace(p, created_turn=p.created_turn + 1, heard_turn=None)

    def note_heard(self, spoken: str) -> None:
        """End of a turn: the pending read-back counts as heard on this turn only if `spoken` (the
        normalized reply plus code additions) carries it word for word."""
        p = self.state.pending
        # The joined reply already contains normalized code additions. Normalizing the whole
        # reply again can drop its second "Shall I book it?" and erase a complete named read-back.
        if p and not p.declined and (normalize_for_speech(p.read_back) in spoken
                                    or normalize_for_speech(p.read_back) in normalize_for_speech(spoken)):
            self.state.pending = replace(p, heard_turn=self.conversation.caller_turn)

    def bind_to_patient(self) -> PendingAction | None:
        """A booking prepared before verification, or for someone else, is tied to the patient now
        verified and read back again naming them: a yes before that never covered who it is for.
        Returns the re-bound action (read back from this turn on)."""
        p, patient_id = self.state.pending, self.identity.verified_patient_id
        if not (p and p.kind == "book" and not p.declined and patient_id and p.patient_id != patient_id):
            return None
        read_back = _booking_read_back(p.doctor_name, p.start_time, p.location, self._patient_name())
        self.state.pending = replace(p, patient_id=patient_id, read_back=read_back,
                                     created_turn=self.conversation.caller_turn)
        return self.state.pending

    def _set_pending(self, action: PendingAction, replaced: list[PendingAction]) -> dict:
        head = self.state.pending
        queued = [p for p in self.state.queued if p not in replaced]
        waiting = head is not None and head not in replaced
        self.state.pending, self.state.queued = (head, [*queued, action]) if waiting else (action, queued)
        self.state.focus_doc_id = action.doc_id
        verify = "" if self.identity.verified_patient_id else business().reword(
            "; verify the patient (name and date of birth) before confirming")
        return {
            "prepared": action.kind,
            "read_back": action.read_back,
            "hold_expires_at": action.hold_expires_at,
            "caller_verified": self.identity.verified_patient_id is not None,
            **({"replaced": [p.read_back for p in replaced]} if replaced else {}),
            "next_step": (
                f"Queued: the caller is still answering \"{head.read_back}\" The system reads this one back "
                "after they answer that; each change needs its own yes. Don't say this read_back now."
                if waiting else
                "Say the read_back to the caller and wait for their answer. Call confirm_pending_action only "
                f"after they say yes in their next message{verify}."),
        }

    def prepare_booking(self, doc_id: str, start: datetime, reason: str | None = None) -> dict:
        reason = reason or self.state.request.reason  # optional: never blocks a booking
        with self._db() as conn:
            doctor = self._doctor(doc_id)
            replaced = self._replaced("book", doctor.id, None)
            begin_write(conn)
            self._release(conn, replaced)
            slot = self._find_open_slot(conn, doctor, start, skip=replaced)
            if self.identity.verified_patient_id:  # fail early; re-checked at confirm
                self._check_patient_rules(self._verified_patient(), doctor,
                                          _iso(slot.start), _iso(slot.end))
            hold = self._hold(conn, doctor, slot)
            conn.commit()
        self._track([doctor], focus=True)
        self._note_intent("book_appointment")
        self._remember([_iso(slot.start)])  # not the hold expiry: never a time to offer
        read_back = _booking_read_back(doctor.name, _iso(slot.start), slot.location, self._patient_name())
        result = self._set_pending(PendingAction(
            kind="book", doc_id=doctor.id, doctor_name=doctor.name,
            start_time=_iso(slot.start), end_time=_iso(slot.end), location=slot.location,
            created_turn=self.conversation.caller_turn, read_back=read_back, reason=reason,
            hold_id=hold["hold_id"], hold_expires_at=hold["expires_at"], slot_id=slot.id,
            patient_id=self.identity.verified_patient_id, specialty=doctor.specialty,
        ), replaced)
        # Informational, never blocks: the caller may still book (and pay out of network).
        # ponytail: checked only when verified at prepare time; a booking verified later gets no note.
        plan = self.patient_plan()
        if plan and doctor.accepted_insurance is not None and plan not in doctor.accepted_insurance:
            return {**result, "insurance_note": (
                f"Doctor {doctor.name} doesn't list {plan}, the patient's insurance on file. Tell the caller "
                "with the read_back; they can still book (billing staff can explain costs) or pick a doctor who "
                "takes it.")}
        return result

    def prepare_reschedule(self, app_id: str, new_start: datetime) -> dict:
        with self._db() as conn:
            patient = self._verified_patient()
            old = self._owned_live_appointment(app_id, patient.id)
            doctor = self._doctor(old.practitioner_id)
            replaced = self._replaced("reschedule", doctor.id, (old.app_id or old.id))
            begin_write(conn)
            self._release(conn, replaced)
            slot = self._find_open_slot(conn, doctor, new_start, exclude_app_id=(old.app_id or old.id), skip=replaced)
            hold = self._hold(conn, doctor, slot)
            conn.commit()
        self._note_intent("modify_appointment")
        self._remember([_iso(old.start), _iso(slot.start)])
        read_back = (f"To confirm, I'll move your appointment with Doctor {doctor.name} from "
                     f"{_iso(old.start)} to {_iso(slot.start)} at {slot.location}. Shall I go ahead?")
        if business().booking_notice:
            read_back = business().booking_notice + ' ' + read_back
        read_back = business().reword(read_back)
        return self._set_pending(PendingAction(
            kind="reschedule", doc_id=doctor.id, doctor_name=doctor.name,
            start_time=_iso(slot.start), end_time=_iso(slot.end), location=slot.location,
            created_turn=self.conversation.caller_turn, read_back=read_back, reason=old.reason,
            app_id=(old.app_id or old.id), hold_id=hold["hold_id"], hold_expires_at=hold["expires_at"], slot_id=slot.id,
            patient_id=patient.id, specialty=doctor.specialty,
            original_start_time=_iso(old.start), original_end_time=_iso(old.end), original_location=old.location,
        ), replaced)

    def prepare_cancellation(self, app_id: str) -> dict:
        with self._db() as conn:
            patient = self._verified_patient()
            row = self._owned_live_appointment(app_id, patient.id)
            doctor = self._doctor(row.practitioner_id)
            replaced = self._replaced("cancel", doctor.id, (row.app_id or row.id))
            self._release(conn, replaced)
            conn.commit()
        self._note_intent("cancel_appointment")
        self._remember([_iso(row.start)])
        read_back = (f"To confirm, you want to cancel your appointment with Doctor {doctor.name} on "
                     f"{_iso(row.start)} at {row.location}. Is that right?")
        if business().booking_notice:
            read_back = business().booking_notice + ' ' + read_back
        read_back = business().reword(read_back)
        return self._set_pending(PendingAction(
            kind="cancel", doc_id=doctor.id, doctor_name=doctor.name,
            start_time=_iso(row.start), end_time=_iso(row.end), location=row.location,
            created_turn=self.conversation.caller_turn, read_back=read_back, app_id=(row.app_id or row.id),
            patient_id=patient.id, specialty=doctor.specialty,
            original_start_time=_iso(row.start), original_end_time=_iso(row.end), original_location=row.location,
        ), replaced)

    def _advance(self) -> PendingAction | None:
        """Drop the action that was read back; the next queued one is read back this turn."""
        nxt = self.state.queued[0] if self.state.queued else None
        self.state.pending = replace(nxt, created_turn=self.conversation.caller_turn) if nxt else None
        self.state.queued = self.state.queued[1:]
        return self.state.pending

    def discard_pending(self, head_only: bool = False) -> dict:
        """head_only: drop just the action read back (the caller said no to it); otherwise all."""
        dropped = [self.state.pending] if head_only else self._all_pending()
        with self._db() as conn:
            self._release(conn, [p for p in dropped if p])
            conn.commit()
        if head_only:
            nxt = self._advance()
            return {"discarded": 1 if dropped[0] else 0,
                    **({"next_read_back": nxt.read_back, "next_step": "Say next_read_back and wait for "
                        "the caller's answer."} if nxt else {})}
        self.state.pending, self.state.queued = None, []
        return {"discarded": len(dropped)}

    def _check_can_confirm(self, pending: PendingAction | None) -> PendingAction:
        if pending is None:
            raise ToolError("Nothing to confirm. Prepare the booking, change or cancellation first.")
        if pending.declined:
            raise ToolError("The caller said no to this read-back. Call discard_pending_action, or prepare "
                            "their new choice.")
        if not self.identity.verified_patient_id:
            raise ToolError("Verify the caller (the patient's name and date of birth) first. The slot stays held.")
        if rebound := self.bind_to_patient():
            raise ToolError("The caller hasn't heard the read-back for this patient yet (it was prepared before "
                            "they were verified, or for a different patient). Say this read_back and wait for their "
                            f"answer: \"{rebound.read_back}\"")
        if pending.patient_id != self.identity.verified_patient_id:
            raise ToolError("This was prepared for a different patient than the one now verified. Discard it.")
        if self.conversation.caller_turn <= pending.created_turn:
            raise ToolError("The caller hasn't heard the read-back yet. Say it and wait for their answer.")
        heard = pending.heard_turn if pending.heard_turn is not None else pending.created_turn
        if self.conversation.caller_turn != heard + 1:
            raise ToolError("The conversation moved on since the caller last heard this read-back, so their yes may "
                            "answer something else. Say this read_back again and wait for their answer: "
                            f"\"{pending.read_back}\"")
        if self.conversation.confirmation != "yes":
            raise ToolError(
                f"The caller hasn't clearly said yes (their answer: {self.conversation.confirmation}). "
                "Ask them to confirm, or discard_pending_action and offer alternatives.")
        said = next((t.text for t in reversed(self.conversation.transcript) if t.speaker == "caller"), "")
        # A queued change the yes names counts against this one, unless the yes also names this change's
        # own action and that action can't mean the queued one ("yes, cancel it, and book Doctor Chen too").
        own = _ACTION_WORDS[pending.kind].search(said) and not re.search(r"\b(?:not|no|never|without|instead)\b|n['’]t\b", said, re.I)
        names_other = not _mentions(said, pending) and any(
            _mentions(said, q) and not (own and q.kind not in _CONSENTS_TO[pending.kind]) for q in self.state.queued)
        if not consent_covers(said, pending.kind) or names_other:
            raise ToolError(f"The caller's yes named a different change, not this {pending.kind}. Read back "
                            f"this {pending.kind} (\"{pending.read_back}\") and ask about it on its own.")
        return pending

    def confirm(self) -> dict:
        """Recheck consent, patient, hold and EHR state, then mutate through the adapter.

        Local transactions cover holds only. They end before the EHR write: the SQLite adapter
        owns its atomic booking transaction and FHIR owns conditional creates/version checks.
        """
        if self.state.ehr_change_uncertain:
            raise ToolError("A previous EHR change has an uncertain result. Clinic staff must review it before another change.")
        p = self._check_can_confirm(self.state.pending)
        now = self.clock()
        before, stated = self._turn_start()
        patient, doctor = self._verified_patient(), self._doctor(p.doc_id)
        if p.kind != "book":
            old = self._owned_live_appointment(p.app_id, patient.id)
            if (old.practitioner_id != p.doc_id
                    or (p.original_start_time and _iso(old.start) != p.original_start_time)
                    or (p.original_end_time and _iso(old.end) != p.original_end_time)
                    or (p.original_location is not None and old.location != p.original_location)):
                raise ToolError("That appointment changed after the read-back. List appointments and prepare it again.")
        if p.kind != "cancel":
            start = datetime.fromisoformat(p.start_time)
            self._check_patient_rules(patient, doctor, p.start_time, p.end_time, exclude_app_id=p.app_id)
            with self._db() as conn:
                begin_write(conn)
                held = p.hold_id and own_hold_is_active(conn, p.hold_id, self._session, now)
                try:
                    slot = self._find_open_slot(conn, doctor, start, exclude_app_id=p.app_id, skip=[p])
                    if (_iso(slot.end) != p.end_time or slot.location != p.location
                            or (p.slot_id is not None and slot.id != p.slot_id)):
                        raise ToolError("The slot details changed. Prepare a new read-back.")
                except ToolError:
                    self._release(conn, [p])
                    conn.commit()
                    self._advance()
                    gone = ("That time has passed." if start <= now else
                            "The hold expired and that slot is gone." if not held else
                            "That slot was just taken or changed.")
                    raise ToolError(f"{gone} Offer other times.") from None
                conn.commit()
        try:
            if p.kind == "cancel":
                result = self.ehr.cancel(old.id)
                app_id, old_app_id, status = result.app_id or result.id, None, "cancelled"
                sentence = (f"Your appointment {app_id} with Doctor {p.doctor_name} on {p.start_time} "
                            "is cancelled.")
            else:
                reason = p.reason if p.kind == "reschedule" else (p.reason or before.reason or NO_REASON)
                result = (self.ehr.reschedule(old.id, slot) if p.kind == "reschedule"
                          else self.ehr.book(patient.id, slot, reason))
                app_id, old_app_id, status = result.app_id or result.id, p.app_id if p.kind == "reschedule" else None, "scheduled"
                sentence = (
                    f"You're booked with Doctor {p.doctor_name} on {p.start_time} at {p.location}. "
                    f"Your appointment ID is {app_id}." if p.kind == "book" else
                    f"Done, your appointment is moved to {p.start_time} with Doctor {p.doctor_name} at "
                    f"{p.location}. Your new appointment ID is {app_id}."
                )
        except SlotUnavailable as error:
            self.discard_pending(head_only=True)
            raise ToolError(str(error)) from None
        except EhrError:
            self.state.ehr_change_uncertain = True
            raise
        if business().booking_notice:
            sentence += ' ' + business().booking_notice
        sentence = business().reword(sentence)
        txn = Transaction(
            kind=p.kind, app_id=app_id, patient_id=patient.id, doc_id=doctor.id,
            start_time=p.start_time, location=p.location, expected_status=status,
            turn=self.conversation.caller_turn, confirmation=sentence, old_app_id=old_app_id,
            end_time=p.end_time,
        )
        self.state.ledger = [*self.state.ledger, txn]
        try:
            with self._db() as conn:
                self._release(conn, [p])
                conn.commit()
        except DB_ERRORS:
            logger.warning("EHR change completed but local slot hold cleanup failed")
        self.state.known_app_ids = self.state.known_app_ids | {app_id} | ({old_app_id} if old_app_id else set())
        if p.kind != "cancel":  # the next visit may have other wishes: keep only those stated with the yes
            self.state.request = replace(self.state.request, **dict.fromkeys(
                f for f in (*TIME_PREFERENCES, "reason") if f not in stated))
        nxt = self._advance()
        result = {"done": p.kind, "app_id": app_id, "confirmation": sentence,
                  "next_step": "Tell the caller the confirmation sentence exactly as written."}
        if nxt:
            result.update(next_read_back=nxt.read_back, next_step=(
                "Tell the caller the confirmation sentence exactly as written, then say next_read_back and "
                "wait for their answer to it (it needs its own yes)."))
        # ponytail: skipped when another read-back follows, so one spoken turn doesn't carry all three.
        prep = visit_prep(p.location) if p.kind != "cancel" and not nxt else None
        if prep:  # "arrive at 8:45 AM" is a time the caller may hear, not an invented slot
            start = datetime.fromisoformat(p.start_time)
            self._remember(_iso(start - timedelta(minutes=m)) for m in business().arrive_early_minutes)
            return {**result, "visit_prep": prep, "next_step": (
                "Tell the caller the confirmation sentence exactly as written, then the gist of visit_prep in "
                "one short sentence.")}
        return result
