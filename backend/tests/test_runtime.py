"""ChatSession: per-turn triage + routing, speculation, escalation, verification, read-backs."""

from contextlib import closing
from datetime import datetime

import anthropic
import httpx2
import pytest

from app.agent.runtime import NO_REPLY
from app.db.database import connect
from tests.helpers import FakeClient, first_free_slot, make_session, response, text, tool_use, triaged


def assert_valid_history(agent):
    messages = [agent.model._to_wire(m) for m in agent.history]  # what the provider receives
    for i, m in enumerate(messages):
        if m["role"] == "system":
            assert i > 0 and messages[i - 1]["role"] == "user"
            assert i == len(messages) - 1 or messages[i + 1]["role"] == "assistant"
        if m["role"] == "assistant":
            uses = {b.id for b in m["content"] if b.type == "tool_use"}
            if uses and i + 1 < len(messages):
                assert uses == {r["tool_use_id"] for r in messages[i + 1]["content"]}


def to_scheduling(db, agent_script, triage_results=(), **kw):
    """Session already routed to scheduling by a first-turn triage."""
    session, client, stub = make_session(
        db, [response(text("Sure, which doctor?")), *agent_script],
        [triaged(intents=["discover_doctors"], summary="Looking for a doctor."), *triage_results], **kw)
    session.send("Which doctors do you have?")
    return session, client, stub


# ---- routing ------------------------------------------------------------------

def test_supervisor_extracts_details_and_hands_off(db):
    session, client, _ = make_session(db, [
        response(
            tool_use("t1", "update_caller_details", first_name="Maria", intents=["book_appointment"],
                     specialty="Cardiology"),
            tool_use("t2", "transfer_to_agent", target="scheduling", reason="booking", summary="Wants cardiology"),
        ),
        response(text("Happy to help with that. What's your last name and date of birth?")),
    ])  # no triage scripted: triage fails, supervisor handles it
    reply = session.send("Hi, I'm Maria and I need a heart doctor")
    state = session.session
    assert reply.startswith("Happy to help") and state.conversation.active_agent == "scheduling"
    assert state.identity.claims.first_name == "Maria"
    assert state.scheduling.request.specialty == "Cardiology"
    assert "book_appointment" in state.conversation.intents
    note, user_msg = client.calls[1]["messages"][-1], client.calls[1]["messages"][-2]
    assert note["role"] == "system" and "Maria" not in note["content"] and "Wants cardiology" not in note["content"]
    assert "Wants cardiology" in user_msg["content"] and "Maria" in user_msg["content"]
    for agent in session.agents.values():
        assert_valid_history(agent)


def test_rule_emergency_skips_all_llm_calls(db):
    session, client, stub = make_session(db)
    reply = session.send("I'm having chest pain and my left arm is numb")
    assert "911" in reply and "ESC-0001" in reply and client.calls == [] and stub.calls == 0
    # Later turns are still answered (no canned dead end); the ticket stays, no duplicate.
    client.script = [response(text("Our staff have your details. Are you safe right now?"))]
    hello = session.send("hello?")
    assert hello.startswith("Our staff have your details. Are you safe right now?") and "911" in hello
    assert session.session.conversation.escalation_ticket == "ESC-0001" and len(session.escalation_queue.tickets) == 1


def test_first_turn_staff_request_escalates(db):
    session, client, _ = make_session(db, [], [triaged(intents=["other"], needs_human=True)])
    assert "within 1 business day" in session.send("I need a refill")
    assert client.calls == []


def test_scheduling_intent_skips_supervisor_and_identifies_caller(db):
    session, client, _ = make_session(db, [response(text("Hi Maria! What's your date of birth?"))],
                                      [triaged(first_name="Maria", last_name="Gonzalez")])
    session.send("This is Maria Gonzalez, I want to book")
    state = session.session
    assert state.conversation.active_agent == "scheduling" and len(client.calls) == 1
    assert state.identity.lookup.status == "matched" and state.identity.verified_patient_id is None
    assert "Patient not verified." in client.calls[0]["messages"][-1]["content"]  # not whether it's on file


def test_mid_task_followup_keeps_speculative_call(db):
    session, client, stub = to_scheduling(
        db, [response(text("Doctor Chen is free on Monday."))],
        [triaged(intents=["check_availability"], summary="Asks when Chen is free.")])
    reply = session.send("When is she free?")
    assert reply.startswith("Doctor Chen") and len(client.calls) == 2 and stub.calls == 2


def test_mid_task_topic_change_discards_speculation(db):
    session, client, _ = to_scheduling(
        db, [response(text("SPECULATIVE")), response(text("Parking is free in the main lot."))],
        [triaged(intents=["other"], topic_change=True, summary="Asks about parking.")])
    reply = session.send("Where do I park?")
    state = session.session
    assert reply == "Parking is free in the main lot." and state.conversation.active_agent == "supervisor"
    sched = session.agents["scheduling"]
    assert all("SPECULATIVE" not in str(getattr(m, "text", "")) for m in sched.history)
    assert_valid_history(sched)


def test_mid_task_routine_staff_need_goes_to_supervisor_without_lock(db):
    session, _, _ = to_scheduling(
        db, [response(text("SPECULATIVE")), response(text("I can connect you with billing."))],
        [triaged(intents=["other"], needs_human=True, topic_change=True, summary="Billing question.")])
    session.send("Actually, my last bill looks wrong")
    conversation = session.session.conversation
    assert conversation.active_agent == "supervisor" and conversation.escalation_ticket is None


def test_mid_task_urgent_escalates_and_releases_hold(db):
    session, _, _ = to_scheduling(db, [response(text("SPECULATIVE"))],
                                  [triaged(intents=["other"], urgency="urgent", needs_human=True)])
    orch = session.orchestrator
    orch.prepare_booking("DOC-002", datetime.fromisoformat(
        orch.next_available(doc_id="DOC-002", limit=1)[0]["start_time"]), "x")
    reply = session.send("My son's fever just hit 104")
    assert "within 1 hour" in reply and session.session.scheduling.pending is None
    with closing(connect(db)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM slot_holds").fetchone()[0] == 0


# ---- full booking through fake tool calls ------------------------------------------

def test_two_step_booking_with_code_read_back_and_confirmation(db):
    session, client, _ = make_session(db)
    start = first_free_slot(db)
    client.script = [
        response(tool_use("a", "verify_patient", first_name="Maria", last_name="Gonzalez", dob="1978-03-14"),
                 tool_use("b", "prepare_booking", doc_id="DOC-002", start_time=start, reason="checkup")),
        response(text("Okay.")),  # model forgot to read back: code must add it
        response(tool_use("c", "confirm_pending_action")),
        response(text("Great.")),  # model omitted the exact confirmation: verifier rejects it
        response(text("Great, all good.")),  # correction still vague: code-written confirmation wins
    ]
    session.triage_model.results = [triaged(first_name="Maria", last_name="Gonzalez", summary="Book Okafor.")]
    reply1 = session.send("Book me with Doctor Okafor at the first opening. Maria Gonzalez, 3/14/1978.")
    assert "To confirm, that's Doctor James Okafor" in reply1 and "Shall I book it?" in reply1
    assert session.session.scheduling.pending is not None

    # Triage unavailable on turn 2: keyword fallback reads "yes".
    reply2 = session.send("Yes, please.")
    txn = session.session.scheduling.ledger[-1]
    assert txn.verified is True and txn.app_id in reply2 and "You're booked with Doctor James Okafor" in reply2
    assert [t.speaker for t in session.session.conversation.transcript].count("system") == 1  # turn-1 read-back


def test_confirm_blocked_when_caller_says_no(db):
    session, client, _ = make_session(db)
    start = first_free_slot(db)
    client.script = [
        response(tool_use("a", "verify_patient", first_name="Maria", last_name="Gonzalez", dob="1978-03-14"),
                 tool_use("b", "prepare_booking", doc_id="DOC-002", start_time=start, reason="x")),
        response(text("To confirm, Doctor Okafor at that time?")),
        response(tool_use("c", "confirm_pending_action")),  # model ignores the "no"
        response(text("No problem, which time works better?")),
    ]
    session.triage_model.results = [triaged(), triaged(confirms_pending="no")]
    session.send("Book Okafor's first opening, Maria Gonzalez 3/14/1978")
    session.send("No, the later one")
    assert session.session.scheduling.ledger == []
    result = session.agents["scheduling"].history[-2].results[0]
    assert result.is_error and "said no to this read-back" in result.content


# ---- verifier ----------------------------------------------------------------------

def test_false_booking_claim_is_corrected(db):
    session, client, _ = to_scheduling(
        db, [response(text("You're all set for Monday at 9 AM!")),
             response(text("Sorry, I haven't booked anything yet. Which time would you like?"))],
        [triaged(intents=["book_appointment"])])
    reply = session.send("Monday at 9 works")
    assert reply.startswith("Sorry, I haven't booked")
    assert "[Verifier]" in client.calls[-1]["messages"][-2]["content"]
    assert_valid_history(session.agents["scheduling"])


def test_repeated_false_claim_falls_back_to_code_text(db):
    session, _, _ = to_scheduling(
        db, [response(text("You're booked!")), response(text("Done, you're all set."))],
        [triaged(intents=["book_appointment"])])
    assert session.send("book it") == "Sorry, I misspoke. Nothing has been changed yet."


# ---- robustness ----------------------------------------------------------------------

def test_handoff_ping_pong_is_capped(db):
    bounce = lambda target: response(tool_use("x", "transfer_to_agent", target=target, reason="r", summary="s"))
    session, client, _ = make_session(db, [bounce("scheduling"), bounce("supervisor")] * 5)
    assert session.send("hi") == NO_REPLY and len(client.calls) == 4


def test_api_error_keeps_history_valid(db):
    class Boom(FakeClient):
        def _create(self, **kwargs):
            if not self.script:
                raise anthropic.APIConnectionError(request=httpx2.Request("POST", "https://x"))
            return super()._create(**kwargs)

    session, _, _ = make_session(db)
    boom = Boom([])
    for agent in session.agents.values():
        agent.model._client = boom
    assert "trouble" in session.send("hi")
    assert session.agents["supervisor"].history == []
    boom.script.append(response(text("How can I help?")))
    assert session.send("hello again") == "How can I help?"
    retried = boom.calls[-1]["messages"][0]["content"]
    assert "Caller: hi\n" in retried and "Caller: hello again" in retried


def test_rejects_empty_message(db):
    session, _, _ = make_session(db)
    with pytest.raises(ValueError):
        session.send("   ")
    before = list(session.session.conversation.transcript)
    with pytest.raises(ValueError, match='null character'):
        session.send('hello\x00there')
    assert session.session.conversation.transcript == before


def test_triage_names_never_unverify_the_caller(db):
    session, _, _ = to_scheduling(db, [response(text("Sure."))],
                                  [triaged(first_name="Laura", last_name="Mendez", summary="Book with Mendez.")])
    from app.agent.identity import verify_patient
    verify_patient(session.session.identity, "Maria", "Gonzalez", "1978-03-14", db_path=db)
    session.send("Book me with Laura Mendez")
    identity = session.session.identity
    assert identity.verified_patient_id == "PAT-1001" and identity.claims.first_name == "Maria"


def test_read_back_added_when_reply_lacks_exact_date(db):
    session, client, _ = make_session(db)
    start = session.orchestrator.next_available(doc_id="DOC-002", limit=1)[0]["start_time"]
    hh = int(start[11:13])
    spoken = f"{hh % 12 or 12}{start[13:16] if start[14:16] != '00' else ''} {'PM' if hh >= 12 else 'AM'}"
    client.script = [
        response(tool_use("b", "prepare_booking", doc_id="DOC-002", start_time=start, reason="x")),
        response(text(f"I can do {spoken} on a few days, which works?")),  # time but not the date
    ]
    session.triage_model.results = [triaged()]
    reply = session.send("Book Okafor")
    assert "To confirm, that's Doctor James Okafor" in reply


def test_triage_timeout_keeps_route(db, monkeypatch):
    import time as time_mod
    from app.core.config import settings
    monkeypatch.setattr(settings, "triage_timeout_seconds", 0.05)
    session, client, stub = to_scheduling(db, [response(text("Still here, which time?"))])
    stub.structured = lambda *a: time_mod.sleep(0.5)  # stalls
    assert session.send("hmm") == "Still here, which time?"
    assert session.session.conversation.active_agent == "scheduling"


def test_cancel_confirmation_reported_once_and_normalized(db):
    session, client, _ = make_session(db)
    orch, state = session.orchestrator, session.session
    from app.agent.identity import verify_patient
    verify_patient(state.identity, "Maria", "Gonzalez", "1978-03-14", db_path=db)
    app_id = orch.list_appointments()[0]["app_id"]
    client.script = [
        response(tool_use("a", "prepare_cancellation", app_id=app_id)),
        response(text("Shall I cancel it?")),
        response(tool_use("b", "confirm_pending_action")),
        response(text("It's cancelled.")), response(text("Done.")),  # vague twice -> code text
    ]
    session.triage_model.results = [triaged(intents=["cancel_appointment"]), triaged(confirms_pending="yes")]
    session.send("Cancel my next appointment")
    reply = session.send("Yes")
    import re
    assert reply.count(app_id) == 1 and "is cancelled" in reply  # said once
    assert not re.search(r"\d{4}-\d{2}-\d{2}", reply)  # no raw ISO dates leak to the caller



def test_fallback_never_denies_an_earlier_booking(db):
    """Eval issue 1 (i05): after a real booking, the fallback said 'Nothing has been changed yet.'"""
    session, client, _ = make_session(db)
    start = first_free_slot(db)
    client.script = [
        response(tool_use("a", "verify_patient", first_name="Maria", last_name="Gonzalez", dob="1978-03-14"),
                 tool_use("b", "prepare_booking", doc_id="DOC-002", start_time=start, reason="checkup")),
        response(text("Shall I book it?")),
        response(tool_use("c", "confirm_pending_action")),
        response(text("Done.")), response(text("Great.")),  # vague twice -> code confirmation
        response(text("You're all set!")), response(text("Yes, you're booked!")),  # turn 3: vague claims
    ]
    session.triage_model.results = [triaged(), triaged(confirms_pending="yes"), triaged()]
    session.send("Book Okafor's first opening, Maria Gonzalez 3/14/1978")
    booked = session.send("Yes")
    app_id = session.session.scheduling.ledger[-1].app_id
    assert app_id in booked

    reply = session.send("Yes, book it.")
    assert "Nothing has been changed yet" not in reply
    assert reply.startswith("Sorry, I misspoke. Nothing new was changed just now.") and app_id in reply
