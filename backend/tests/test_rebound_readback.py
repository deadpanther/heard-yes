"""A repeated model question must not erase the code-owned, patient-bound consent read-back."""
from app.agent.normalize import normalize_for_speech
from tests.helpers import first_free_slot, make_session, response, text, tool_use, triaged


def test_patient_bound_readback_is_heard_when_the_model_repeats_the_previous_question(db):
    session, client, triage = make_session(db)
    session.session.conversation.active_agent = 'scheduling'
    start = first_free_slot(db)
    session.orchestrator.next_available(doc_id='DOC-002', limit=50)
    client.script = [response(tool_use('prepare', 'prepare_booking', doc_id='DOC-002', start_time=start)),
                     response(text('Let me read that back.'))]
    triage.results = [triaged(intents=['book_appointment'])]
    session.send('Book the opening with Doctor Okafor.')
    old = normalize_for_speech(session.session.scheduling.pending.read_back)
    client.script = [response(tool_use('verify', 'verify_patient', first_name='Maria', last_name='Gonzalez', dob='1978-03-14')),
                     response(text(old))]
    triage.results = [triaged(intents=['book_appointment'])]
    reply = session.send("I'm Maria Gonzalez, born March 14, 1978.")
    pending = session.session.scheduling.pending
    assert pending.patient_id is not None and 'for Maria Gonzalez' in reply
    assert normalize_for_speech(pending.read_back) in reply
    assert pending.heard_turn == session.session.conversation.caller_turn
    assert session.session.scheduling.ledger == []
    client.script = [response(tool_use('confirm', 'confirm_pending_action')), response(text('')), response(text(''))]
    triage.results = [triaged(intents=['book_appointment'], confirms_pending='yes')]
    confirmed = session.send('Yes, book it.')
    ledger = session.session.scheduling.ledger
    assert len(ledger) == 1 and ledger[0].verified and ledger[0].app_id in confirmed
