"""Consent gates from the adversarial review: a change runs only on a clear yes to a read-back the
caller actually heard, for the patient it names, at a time that hasn't passed."""

import asyncio
from contextlib import closing
from datetime import datetime, timedelta

import pytest

from app.agent.identity import verify_patient
from app.agent.tools.base import ToolError
from app.agent.triage import fallback_confirmation
from app.core.config import settings
from app.db.database import connect
from app.voice.turns import Utterance
from tests.helpers import (
    Clock, caller_says, first_free_slot, make_orchestrator, make_session, response, text, tool_use, triaged,
)
from tests.test_barge_in import FakeSpeaker, start, tts_states, wait_for

MARIA = ("Maria", "Gonzalez", "1978-03-14")


def holds(db) -> int:
    with closing(connect(db)) as conn:
        return conn.execute("SELECT COUNT(*) FROM slot_holds").fetchone()[0]


def okafor_prepared(db, later_triage=(), later_script=()):
    """Verified Maria; turn 1 prepares Doctor Okafor's first opening (read back by code)."""
    session, client, stub = make_session(db)
    verify_patient(session.session.identity, *MARIA, db_path=db)
    client.script = [response(tool_use("p", "prepare_booking", doc_id="DOC-002", start_time=first_free_slot(db))),
                     response(text("Shall I book it?")), *later_script]
    stub.results = [triaged(intents=["book_appointment"]), *later_triage]
    session.send("Book Doctor Okafor's first opening.")
    return session, client


# ---- fallback-hedge-is-yes ----------------------------------------------------------------

@pytest.mark.parametrize("hedge", ["Okay, let me check my calendar first.", "OK hold on", "Sure, but what's the address?",
                                   "Yeah maybe later", "Yes, the first one please.", "Right, and where is that?"])
def test_fallback_never_reads_a_hedge_as_yes(hedge):
    assert fallback_confirmation(hedge) == "unclear"


@pytest.mark.parametrize("said", ["Yes.", "Okay.", "Yes please, go ahead.", "Yeah, book it.", "Sure, thanks!",
                                  "Yep, sounds good.", "That works.", "Correct.", "Go ahead please."])
def test_fallback_still_reads_a_plain_yes(said):
    assert fallback_confirmation(said) == "yes"


@pytest.mark.parametrize("triage", [[], [triaged(confirms_pending="not_applicable")]], ids=["triage_down", "triage_na"])
def test_hedge_never_executes_the_pending_change(db, triage):
    session, _ = okafor_prepared(db, triage, [response(tool_use("c", "confirm_pending_action")),
                                              response(text("It's at our Northside Clinic.")), response(text("ok"))])
    session.send("Sure, but what's the address?")
    assert session.session.conversation.confirmation == "unclear"
    assert session.session.scheduling.ledger == [] and session.session.scheduling.pending.doc_id == "DOC-002"


# ---- declined-head-stays-confirmable ---------------------------------------------------------

def test_declined_read_back_is_never_confirmed_by_a_later_yes(db):
    session, _ = okafor_prepared(db, [triaged(confirms_pending="no"), triaged(confirms_pending="yes")], [
        response(text("Would you like to look at Doctor Patel instead?")),  # turn 2: no discard
        response(tool_use("c", "confirm_pending_action")), response(text("Let me check.")), response(text("ok")),
    ])
    session.send("No, I don't want that one.")
    session.send("Yes please.")
    assert session.session.scheduling.ledger == []
    assert session.session.scheduling.pending.declined


def test_new_choice_after_an_earlier_no_replaces_the_declined_read_back(db):
    session, client = okafor_prepared(db, [triaged(confirms_pending="no"), triaged(confirms_pending="yes")])
    chen = session.orchestrator.next_available(doc_id="DOC-001", limit=1)[0]["start_time"]
    client.script += [
        response(tool_use("s", "find_next_available", doc_id="DOC-001")),
        response(text("Doctor Chen has an opening. Would that work?")),
        response(tool_use("b", "prepare_booking", doc_id="DOC-001", start_time=chen)),
        response(text("One moment.")),
    ]
    session.send("No, what does Doctor Chen have?")
    session.send("Yes, the first one please.")
    sched = session.session.scheduling
    assert sched.pending.doc_id == "DOC-001" and sched.queued == [] and holds(db) == 1


# ---- voice-unheard-read-back / unheard-read-back-confirmed ----------------------------------------

def voice_booking(db, turn2):
    """Verified Maria; the bridge's first turn prepares Okafor, its second gets triage yes."""
    session, client, stub = make_session(db)
    verify_patient(session.session.identity, *MARIA, db_path=db)
    client.script = [response(tool_use("p", "prepare_booking", doc_id="DOC-002", start_time=first_free_slot(db))),
                     response(text("I found Doctor Okafor's first opening.")), *turn2]
    stub.results = [triaged(intents=["book_appointment"]), triaged(confirms_pending="yes")]
    return session


@pytest.fixture
def no_filler(monkeypatch):
    """These voice tests are about the reply's read-back itself: no "One moment." before it
    (tests/test_voice_filler.py covers a read-back skipped after a cut-off acknowledgement)."""
    monkeypatch.setattr(settings, "voice_filler", False)


REFUSED_THEN_READ_BACK = [response(tool_use("c", "confirm_pending_action")), response(text("One moment.")),
                          response(text("ok"))]  # spare: a wrongly confirmed booking costs a verifier retry


def test_skipped_voice_read_back_is_read_again_before_a_yes_counts(db, no_filler):
    session = voice_booking(db, REFUSED_THEN_READ_BACK)

    async def main():
        speaker = FakeSpeaker()
        speaker.finish.set()
        bridge, published = start(session, speaker)
        worker = asyncio.create_task(bridge.run())
        await bridge.on_event(Utterance("Book Doctor Okafor's first opening."))
        await bridge.on_event(Utterance("Yes please, go ahead."))  # queued: turn 1's reply is skipped
        await wait_for(published, lambda p: tts_states(p)[-1:] == ["done"])
        worker.cancel()
        return speaker, published

    speaker, published = asyncio.run(main())
    assert tts_states(published)[0] == "skipped"
    assert session.session.scheduling.ledger == []
    assert "To confirm" in speaker.spoken[-1]  # code reads it back; the next yes can confirm


def test_read_back_cut_off_by_barge_in_is_not_confirmed_by_the_next_yes(db, no_filler):
    session = voice_booking(db, REFUSED_THEN_READ_BACK)

    async def main():
        speaker = FakeSpeaker()  # talks until interrupted
        bridge, published = start(session, speaker)
        worker = asyncio.create_task(bridge.run())
        await bridge.on_event(Utterance("Book Doctor Okafor's first opening."))
        await wait_for(published, lambda p: "speaking" in tts_states(p))
        await bridge.on_event(Utterance("Okay."))  # a backchannel cuts the read-back off
        await wait_for(published, lambda p: tts_states(p) == ["speaking", "interrupted", "speaking"])
        speaker.finish.set()
        await wait_for(published, lambda p: tts_states(p)[-1] == "done")
        worker.cancel()
        return speaker

    speaker = asyncio.run(main())
    assert session.session.scheduling.ledger == []
    assert "To confirm" in speaker.spoken[-1]


def test_read_back_shown_for_the_browser_to_speak_counts_as_heard(db):
    session = voice_booking(db, [response(tool_use("c", "confirm_pending_action")),
                                 response(text("Done.")), response(text("Done."))])

    async def main():
        bridge, published = start(session, None)  # no agent voice: the browser speaks the text
        worker = asyncio.create_task(bridge.run())
        await bridge.on_event(Utterance("Book Doctor Okafor's first opening."))
        await wait_for(published, lambda p: tts_states(p) == ["unavailable"])
        await bridge.on_event(Utterance("Yes please, go ahead."))
        await wait_for(published, lambda p: len(tts_states(p)) == 2)
        worker.cancel()

    asyncio.run(main())
    assert [t.doc_id for t in session.session.scheduling.ledger] == ["DOC-002"]


# ---- booking-not-bound-to-patient -------------------------------------------------------------

def test_booking_prepared_before_verification_is_read_back_for_the_patient_verified_later(db):
    session, client, stub = make_session(db)
    okafor = session.orchestrator.next_available(doc_id="DOC-002", limit=1)[0]["start_time"]
    client.script = [
        response(tool_use("p", "prepare_booking", doc_id="DOC-002", start_time=okafor)),
        response(text("Shall I book it?")),
        response(text("speculative, discarded")),  # the date of birth verifies in code: rerun
        response(tool_use("c", "confirm_pending_action")), response(text("One moment.")),
        response(tool_use("c2", "confirm_pending_action")), response(text("Done.")), response(text("Done.")),
    ]
    stub.results = [
        triaged(intents=["book_appointment"], first_name="Ana", last_name="Lee"),
        triaged(confirms_pending="yes", first_name="Olivia", last_name="Martinez", dob="December 3rd 2019"),
        triaged(confirms_pending="yes"),
    ]
    session.send("Hi, I'm Ana Lee. Doctor Okafor's first opening for me please.")
    reply = session.send("Yes. My daughter Olivia Martinez, born December 3rd 2019, needs one too.")
    pending = session.session.scheduling.pending
    assert session.session.scheduling.ledger == []
    assert pending.patient_id == "PAT-1007" and "for Olivia Martinez" in pending.read_back
    assert "for Olivia Martinez" in reply  # the caller hears who it is for before the next yes
    session.send("Yes, book it.")
    txn = session.session.scheduling.ledger[-1]
    assert (txn.patient_id, txn.doc_id, txn.verified) == ("PAT-1007", "DOC-002", True)


def test_declined_booking_is_not_read_back_again_once_verified_or_after_an_unheard_reply(db):
    session, client, stub = make_session(db)
    okafor = session.orchestrator.next_available(doc_id="DOC-002", limit=1)[0]["start_time"]
    client.script = [response(tool_use("p", "prepare_booking", doc_id="DOC-002", start_time=okafor)),
                     response(text("Shall I book it?")), response(text("speculative, discarded")),
                     response(text("Which doctor would you like instead?"))]
    stub.results = [triaged(first_name="Ana", last_name="Lee"), triaged(
        confirms_pending="no", first_name="Olivia", last_name="Martinez", dob="December 3rd 2019")]
    session.send("Hi, I'm Ana Lee. Doctor Okafor's first opening please.")
    session.read_back_unheard()  # voice cut the read-back off
    reply = session.send("No. It's for my daughter Olivia Martinez, born December 3rd 2019.")
    assert session.session.identity.verified_patient_id == "PAT-1007"
    assert session.session.scheduling.pending.declined and "Shall I book it?" not in reply


def test_patient_switch_reads_the_booking_back_again_for_the_new_patient(db):
    orch, state = make_orchestrator(db)
    verify_patient(state.identity, *MARIA, db_path=db)
    caller_says(state, "Okafor's first opening")
    slot = orch.next_available(doc_id="DOC-002", limit=1)[0]["start_time"]
    assert "for Maria Gonzalez" in orch.prepare_booking("DOC-002", datetime.fromisoformat(slot), "x")["read_back"]
    state.identity.claim(first_name="Olivia", last_name="Martinez")  # rename drops verification
    verify_patient(state.identity, "Olivia", "Martinez", "2019-12-03", db_path=db)
    caller_says(state, "yes", confirmation="yes")
    with pytest.raises(ToolError, match="for Olivia Martinez"):
        orch.confirm()  # the same yes never books it for someone else
    assert state.scheduling.ledger == [] and state.scheduling.pending.patient_id == "PAT-1007"
    caller_says(state, "Yes, for Olivia.", confirmation="yes")
    orch.confirm()
    assert state.scheduling.ledger[-1].patient_id == "PAT-1007"


def test_cancel_prepared_for_another_patient_is_refused_without_a_reprepare_hint(db):
    orch, state = make_orchestrator(db)
    verify_patient(state.identity, *MARIA, db_path=db)
    caller_says(state, "cancel it")
    orch.prepare_cancellation(orch.list_appointments()[0]["app_id"])
    state.identity.claim(first_name="Olivia", last_name="Martinez")
    verify_patient(state.identity, "Olivia", "Martinez", "2019-12-03", db_path=db)
    caller_says(state, "yes", confirmation="yes")
    with pytest.raises(ToolError, match="different patient") as refused:
        orch.confirm()
    assert "prepare it again" not in str(refused.value) and state.scheduling.ledger == []


# ---- consent-kind-only ------------------------------------------------------------------------

def test_yes_naming_only_a_queued_change_does_not_execute_the_one_read_back(db):
    orch, state = make_orchestrator(db)
    verify_patient(state.identity, *MARIA, db_path=db)
    caller_says(state, "cancel both")
    appts = {}
    for a in orch.list_appointments():
        appts.setdefault(a["specialty"], a)
    fm, other = appts["Family Medicine"], next(a for s, a in appts.items() if s != "Family Medicine")
    orch.prepare_cancellation(other["app_id"])
    orch.prepare_cancellation(fm["app_id"])
    caller_says(state, "Yes, cancel the Family Medicine one.", confirmation="yes")
    with pytest.raises(ToolError, match="named a different change"):
        orch.confirm()
    assert state.scheduling.ledger == []
    orch.note_heard(state.scheduling.pending.read_back)  # as the refusal asks: read this one back on its own
    caller_says(state, f"Yes, cancel the {other['specialty']} one.", confirmation="yes")
    assert orch.confirm()["app_id"] == other["app_id"]


# ---- active-hold-books-past-slot ------------------------------------------------------------------

def test_confirm_refuses_a_held_slot_whose_time_has_passed(db):
    clock = Clock()
    orch, state = make_orchestrator(db, clock=clock)
    verify_patient(state.identity, *MARIA, db_path=db)
    caller_says(state, "soonest please")
    slot = datetime.fromisoformat(orch.next_available(doc_id="DOC-002", limit=1)[0]["start_time"])
    clock.now = slot - timedelta(minutes=1)
    orch.prepare_booking("DOC-002", slot, "x")
    clock.now = slot + timedelta(minutes=3)  # the hold is still active
    caller_says(state, "yes", confirmation="yes")
    with pytest.raises(ToolError, match="passed"):
        orch.confirm()
    assert state.scheduling.ledger == [] and state.scheduling.pending is None and holds(db) == 0
