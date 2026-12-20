"""Regression tests for the reply-verification and speech-normalization review findings."""

from contextlib import closing
from datetime import date, datetime

import pytest

from app.agent.identity import verify_patient
from app.agent.normalize import normalize_for_speech
from app.agent.verifier import OFFER_PROBLEM, check_reply, verify_ledger
from app.db.database import connect
from tests.helpers import caller_says, make_orchestrator, make_session, response, text, tool_use, triaged

MARIA = ("Maria", "Gonzalez", "1978-03-14")
TODAY = date(2026, 11, 5)


class LazyText:
    """A text block computed when the fake model returns it (after the tools ran)."""

    type = "text"

    def __init__(self, fn):
        self._fn = fn

    @property
    def text(self):
        return self._fn()


def verified_session(db):
    session, client, _ = make_session(db)
    verify_patient(session.session.identity, *MARIA, db_path=db)
    return session, client


def verified_orchestrator(db):
    orch, state = make_orchestrator(db)
    verify_patient(state.identity, *MARIA, db_path=db)
    caller_says(state, "hi")
    return orch, state


def book(orch, state, db, doc_id="DOC-002"):
    """Prepare, confirm (on a later 'yes' turn) and verify one booking. Returns confirm()'s result."""
    start = orch.next_available(doc_id=doc_id, limit=1)[0]["start_time"]
    orch.prepare_booking(doc_id, datetime.fromisoformat(start), "x")
    caller_says(state, "yes", confirmation="yes")
    done = orch.confirm()
    verify_ledger(state.scheduling, db)
    return done


def claims_unbacked(reply: str, state) -> bool:
    problems = check_reply(normalize_for_speech(reply), state.scheduling, state.conversation.caller_turn)
    return any(p.startswith("Says a booking") for p in problems)


def status(db, app_id):
    with closing(connect(db)) as conn:
        return conn.execute("SELECT status FROM appointments WHERE app_id = ?", (app_id,)).fetchone()[0]


# ---- correction-round-unverified-txn / correction-pass-confirm-denied ---------------------------------

@pytest.mark.parametrize("corrected", [
    "You're all set!", "Sorry, I have booked it now.", "Is there anything else I can help with?"])
def test_change_confirmed_in_the_correction_round_is_reported(db, corrected):
    session, client = verified_session(db)
    start = session.orchestrator.next_available(doc_id="DOC-002", limit=1)[0]["start_time"]
    client.script = [
        response(tool_use("b", "prepare_booking", doc_id="DOC-002", start_time=start, reason="x")),
        response(text("Shall I book it?")),
        response(text("You're all set!")),                  # claims it before calling confirm: rejected
        response(tool_use("c", "confirm_pending_action")),  # the correction round really books it
        response(text(corrected)),
    ]
    session.triage_model.results = [triaged(), triaged(confirms_pending="yes")]
    session.send("Book Doctor Okafor's first opening")
    reply = session.send("Yes, please.")
    txn = session.session.scheduling.ledger[-1]
    assert status(db, txn.app_id) == "scheduled" and txn.verified is True
    assert "Nothing has been changed" not in reply
    assert normalize_for_speech(txn.confirmation) in reply  # the caller hears what was booked


# ---- verified-now-short-circuit ----------------------------------------------------------------------

def two_bookings_one_confirmed(db):
    orch, state = verified_orchestrator(db)
    novak = orch.next_available(doc_id="DOC-005", limit=1)[0]["start_time"]
    patel = orch.next_available(doc_id="DOC-007", limit=1)[0]["start_time"]
    orch.prepare_booking("DOC-005", datetime.fromisoformat(novak), "x")
    orch.prepare_booking("DOC-007", datetime.fromisoformat(patel), "x")
    caller_says(state, "Yes, book both.", confirmation="yes")
    done = orch.confirm()
    verify_ledger(state.scheduling, db)
    assert state.scheduling.pending.doc_id == "DOC-007"  # Patel still needs its own yes
    return state, novak, patel, normalize_for_speech(done["confirmation"])


def test_every_claim_checked_when_one_change_was_verified_this_turn(db):
    state, novak, patel, said = two_bookings_one_confirmed(db)
    assert not claims_unbacked(said, state)
    assert claims_unbacked(f"{said} And you're booked with Doctor Patel on {patel} too.", state)
    # Same date and time as the verified booking, but another doctor.
    assert claims_unbacked(f"{said} And you're booked with Doctor Patel on {novak} too.", state)
    assert claims_unbacked(f"{said} And you're booked with Doctor Patel too.", state)
    assert not claims_unbacked(f"Great, you're all set with Doctor Novak! {said}", state)


def test_vague_claim_with_the_exact_confirmation_still_passes(db):
    orch, state = verified_orchestrator(db)
    done = book(orch, state, db)
    reply = normalize_for_speech(f"Great, you're all set! {done['confirmation']}")
    assert check_reply(reply, state.scheduling, state.conversation.caller_turn) == []


def test_false_claim_for_a_second_booking_is_corrected_and_read_back_follows(db):
    session, client = verified_session(db)
    orch = session.orchestrator
    novak = orch.next_available(doc_id="DOC-005", limit=1)[0]["start_time"]
    patel = orch.next_available(doc_id="DOC-007", limit=1)[0]["start_time"]
    def ledger():
        return session.session.scheduling.ledger

    client.script = [
        response(tool_use("p1", "prepare_booking", doc_id="DOC-005", start_time=novak, reason="x"),
                 tool_use("p2", "prepare_booking", doc_id="DOC-007", start_time=patel, reason="x")),
        response(text("Shall I book it?")),
        response(tool_use("c", "confirm_pending_action")),
        response(LazyText(lambda: f"{ledger()[-1].confirmation} And you're booked with Doctor Patel on {patel} too.")),
        response(LazyText(lambda: ledger()[-1].confirmation)),  # the correction
    ]
    session.triage_model.results = [triaged(), triaged(confirms_pending="yes")]
    session.send("Book Doctor Novak and Doctor Patel")
    reply = session.send("Yes, book both.")
    scheduling = session.session.scheduling
    assert len(scheduling.ledger) == 1 and scheduling.pending.doc_id == "DOC-007"
    assert "booked with Doctor Patel" not in reply
    assert normalize_for_speech(scheduling.pending.read_back) in reply  # Patel's read-back, awaiting a yes


def test_read_back_naming_the_wrong_doctor_gets_the_real_read_back(db):
    session, client = verified_session(db)
    start = session.orchestrator.next_available(doc_id="DOC-002", limit=1)[0]["start_time"]
    client.script = [
        response(tool_use("b", "prepare_booking", doc_id="DOC-002", start_time=start, reason="x")),
        response(text(f"To confirm, that's Doctor Patel on {start}. Shall I book it?")),  # Okafor was prepared
    ]
    session.triage_model.results = [triaged()]
    reply = session.send("Book the first opening")
    assert normalize_for_speech(session.session.scheduling.pending.read_back) in reply
    assert "Okafor" in reply


# ---- completion-regex-misses-claims / claim-regex-false-rejections -----------------------------------

CLAIMS = [
    "Great, it's been booked for Friday at 3 PM.",
    "Done! It's cancelled.",
    "Perfect, I booked you with Doctor Chen for Friday at 3 PM.",
    "I went ahead and cancelled it.",
    "Your appointment is set for Monday at 9 AM.",
    "That's booked for you.",
    "I've gone ahead and booked it.",
    "We've booked you in for Friday at 3 PM.",
    "Okay, it's been moved to Monday at 9 AM.",
    "Booked! See you Friday at 3 PM.",
    "I've successfully booked it.",
    "Perfect, you're booked for Friday at 3 PM, anything else I can help with?",
    "I've cancelled your appointment, is there anything else?",
    "Sorry for the wait, you're booked for Friday at 3 PM.",
    "Your Friday 3 PM slot is booked.",
    # The text can't show this is about identity rather than a booking, so it stays a claim.
    "Thanks Maria, you're all set.",
    # Already claims before this change.
    "You're all set for Monday at 9 AM.",
    "I've scheduled you for Friday.",
    "Your appointment has been cancelled.",
    "All done, see you then.",
]

NOT_CLAIMS = [
    "Sorry, Friday at 3 PM is booked. I have 4 PM instead.",
    "Unfortunately 3 PM is already booked, but 4 PM is open.",
    "Both 3 PM and 4 PM are already booked on Friday. I have 9 AM.",
    "I've successfully verified you.",
    "Thanks Maria, you're verified. What can I help you with?",
    "Friday is booked solid, but Monday is open.",
    "Doctor Novak is booked up this week.",
    "Shall I book Monday at 9 AM? Would you like it booked?",
    "I can schedule you for Friday at 3 PM or Monday at 9 AM.",
    "Would you like 9 AM, 3 PM, or 4 PM?",
]


@pytest.mark.parametrize("reply,is_claim", [*((r, True) for r in CLAIMS), *((r, False) for r in NOT_CLAIMS)])
def test_completion_claims_table(db, reply, is_claim):
    _, state = make_orchestrator(db)
    state.scheduling.known_times = {"09:00", "15:00", "16:00"}  # as if a tool had offered them
    caller_says(state, "Yes, book it.", confirmation="yes")  # nothing was confirmed this turn
    if is_claim:
        assert claims_unbacked(reply, state)
    else:
        assert check_reply(normalize_for_speech(reply), state.scheduling, state.conversation.caller_turn) == []


def test_listed_appointment_restated_is_not_a_claim(db):
    orch, state = verified_orchestrator(db)
    appt = orch.list_appointments()[0]
    assert not claims_unbacked(
        f"Your next appointment is scheduled with Doctor {appt['doc_name']} on {appt['start_time']}.", state)
    other = "Hayes" if "Hayes" not in appt["doc_name"] else "Novak"
    assert claims_unbacked(f"Your next appointment is scheduled with Doctor {other} on {appt['start_time']}.", state)


# ---- restates-superseded-txn ---------------------------------------------------------------------------

def test_cancelled_booking_is_not_restated_as_live(db):
    orch, state = verified_orchestrator(db)
    done = book(orch, state, db)
    caller_says(state, "actually cancel that")
    orch.prepare_cancellation(done["app_id"])
    caller_says(state, "yes cancel it", confirmation="yes")
    cancelled = orch.confirm()
    verify_ledger(state.scheduling, db)
    caller_says(state, "so what am I booked for?")
    assert status(db, done["app_id"]) == "cancelled"
    assert claims_unbacked(done["confirmation"], state)
    assert not claims_unbacked(cancelled["confirmation"], state)  # the cancellation itself may be restated


def test_moved_booking_is_not_restated_as_live(db):
    orch, state = verified_orchestrator(db)
    done = book(orch, state, db)
    later = [s["start_time"] for s in orch.next_available(doc_id="DOC-002", limit=3)][-1]
    caller_says(state, "move it please")
    orch.prepare_reschedule(done["app_id"], datetime.fromisoformat(later))
    caller_says(state, "yes", confirmation="yes")
    moved = orch.confirm()
    verify_ledger(state.scheduling, db)
    caller_says(state, "what do I have now?")
    assert claims_unbacked(done["confirmation"], state)
    assert not claims_unbacked(moved["confirmation"], state)


def test_cancelled_listed_appointment_is_not_restated_as_live(db):
    orch, state = verified_orchestrator(db)
    appt = orch.list_appointments()[0]
    orch.prepare_cancellation(appt["app_id"])
    caller_says(state, "yes", confirmation="yes")
    orch.confirm()
    verify_ledger(state.scheduling, db)
    caller_says(state, "and what's left?")
    assert claims_unbacked(f"Your appointment is scheduled with Doctor {appt['doc_name']} on {appt['start_time']}.",
                           state)


# ---- bare-clock-becomes-am -----------------------------------------------------------------------------

@pytest.mark.parametrize("raw,expected", [
    ("Doctor Chen has 1:30 or 2:45 PM on Friday.", "Doctor Chen has 1:30 PM or 2:45 PM on Friday."),
    ("She's free 1:30-3:00 PM on Friday.", "She's free 1:30 PM to 3 PM on Friday."),
    ("Can I do 3:30?", "Can I do 3:30 PM?"),
    ("How about 9:15 or 11:45?", "How about 9:15 AM or 11:45 AM?"),
    ("At 12:30.", "At 12:30 PM."),
    ("At 09:30, 14:00 or 00:15.", "At 9:30 AM, 2 PM or 12:15 AM."),  # zero-padded / 24-hour: as written
])
def test_bare_clock_read_as_clinic_hours(raw, expected):
    assert normalize_for_speech(raw, TODAY) == expected
    assert normalize_for_speech(expected, TODAY) == expected


def test_caller_bare_time_is_the_afternoon_one(db):
    orch, state = make_orchestrator(db)
    orch.note_times("Can I do 3:30 on Friday?")
    assert state.scheduling.known_times == {"15:30"}
    state.scheduling.known_times |= {"16:00"}
    caller_says(state, "Can I do 3:30 on Friday?")
    assert check_reply(normalize_for_speech("Sorry, 3:30 PM on Friday isn't open, but I have 4 PM."),
                       state.scheduling, state.conversation.caller_turn) == []


# ---- offer-check-bypass --------------------------------------------------------------------------------

@pytest.mark.parametrize("reply", [
    "I can get you in around 11:40 AM on Friday.",
    "Doctor Chen has an opening starting at 11:40 AM on Friday.",
    "Doctor Chen has Friday at 11:40 AM or later.",
    "Doctor Chen has something from 11:40 AM on Friday.",
    "I can get you in by 11:40 AM on Friday.",
])
def test_time_after_a_range_word_must_come_from_a_tool(db, reply):
    _, state = make_orchestrator(db)
    state.scheduling.known_times = {"09:00"}
    problems = check_reply(normalize_for_speech(reply), state.scheduling, 0)
    assert any(p.startswith(OFFER_PROBLEM) for p in problems), reply


@pytest.mark.parametrize("reply", [
    "Nothing is open after 3 PM on Friday.",
    "She has nothing before 10 AM or after 4 PM.",
    "I looked between 9 and 11 AM, but nothing is open.",
    "Nothing between 9 AM and 11 AM, sorry.",
    "She works 9 AM to 5 PM on Fridays.",
    "Doctor Chen is in from 9 AM to 5 PM.",
    "The clinic closes at 6 PM.",
])
def test_constraint_bounds_are_not_offers(db, reply):
    _, state = make_orchestrator(db)
    state.scheduling.known_times = {"09:00"}
    assert check_reply(normalize_for_speech(reply), state.scheduling, 0) == [], reply


def test_hold_expiry_is_not_a_time_the_caller_may_be_offered(db):
    orch, state = verified_orchestrator(db)
    start = orch.next_available(doc_id="DOC-002", limit=1)[0]["start_time"]
    orch.prepare_booking("DOC-002", datetime.fromisoformat(start), "x")
    assert state.scheduling.known_times == {start[11:16]}  # not the hold's expiry time


# ---- past-date-rolled-to-next-year ---------------------------------------------------------------------

@pytest.mark.parametrize("raw,expected", [
    ("Last time you saw Doctor Chen on Fri Aug 21.", "Last time you saw Doctor Chen on Friday, the 21st of August."),
    ("on the 3rd of November", "on Tuesday, the 3rd of November."),
    ("Dec 3", "Thursday, the 3rd of December."),
    ("Jan 5", "Tuesday, the 5th of January 2027."),
    ("Nov 20 2025", "Thursday, the 20th of November 2025."),
])
def test_year_less_date_is_the_nearest_one(raw, expected):
    assert normalize_for_speech(raw, TODAY) == expected


def test_leap_day_takes_the_nearest_year_that_has_one():
    assert normalize_for_speech("Feb 29", date(2027, 11, 5)) == "Tuesday, the 29th of February 2028."
    assert normalize_for_speech("Feb 29", TODAY) == "Feb 29."  # none within a year: left alone
