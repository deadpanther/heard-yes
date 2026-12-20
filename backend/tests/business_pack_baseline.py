"""Capture existing salon behavior, with scripted models, synthetic data and a fixed clock.

Regenerate only for an intended salon change:
    uv run python -m tests.business_pack_baseline > tests/fixtures/salon_baseline.json
"""
import socket
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

from app.agent.identity import verify_patient
from app.business.legacy import export_catalog
from app.core.config import settings
from tests.helpers import make_orchestrator, response, text, tool_use, triaged
from tests.profile_baseline import FIXED, _flow, _session, dumps, fixed_db, pinned_clock

EMMA = dict(first_name='Emma', last_name='Wilson', phone='(415) 555-0142')


def capture_salon(folder: Path) -> dict:
    def deny(*args, **kwargs):
        raise AssertionError('Synthetic baseline attempted network access.')
    with (patch.object(settings, 'business_profile', 'salon'),
          patch.object(settings, 'database_path', str(folder / 'ehr.db')),
          patch.object(settings, 'database_url', None),
          patch.object(settings, 'clinic_id', 'default'),
          patch.object(settings, 'workflow_enabled', True),
          patch.object(socket.socket, 'connect', deny), patch.object(socket.socket, 'connect_ex', deny),
          pinned_clock()):
        db = fixed_db(folder)
        orch, state = make_orchestrator(db, session_id='probe', clock=lambda: FIXED)
        verify_patient(state.identity, 'Emma', 'Wilson', None, db_path=db, phone=EMMA['phone'])
        slot = orch.next_available(doc_id='STY-001', limit=1)[0]['start_time']
        session, client, stub = _session(db, [
            response(tool_use('v', 'verify_patient', **EMMA),
                     tool_use('p', 'prepare_booking', doc_id='STY-001', start_time=slot, reason='balayage')),
            response(text('Shall I book it?')), response(tool_use('c', 'confirm_pending_action')),
            response(text('Done.')), response(text('Great.')),
        ], [triaged(first_name='Emma', last_name='Wilson', summary='Book Ana.'), triaged(confirms_pending='yes'),
            triaged(intents=['cancel_appointment'], summary='Cancel it.'),
            triaged(intents=['cancel_appointment'], confirms_pending='yes')])
        booking = _flow(session, client, stub, [
            "Book Ana's first opening for Emma Wilson, 415 555 0142.", 'Yes.'])
        app_id = session.session.scheduling.ledger[-1].app_id
        client.script += [response(tool_use('x', 'prepare_cancellation', app_id=app_id)), response(text('Cancel it?')),
                          response(tool_use('y', 'confirm_pending_action')), response(text('Done.')), response(text('Great.'))]
        cancel = [session.send('Actually, please cancel that appointment.'), session.send('Yes, cancel it.')]
        booking = {**booking, 'cancel_replies': cancel,
                   'model_calls': [{'system': c['system'], 'tools': c['tools'], 'messages': c['messages']}
                                   for c in client.calls]}
        assert [entry.verified for entry in session.session.scheduling.ledger] == [True, True]

        session, client, stub = _session(db, [
            response(tool_use('v', 'verify_patient', **EMMA),
                     tool_use('p', 'prepare_workflow_request', kind='communication',
                              payload={'connector_id': 'twilio.sms', 'recipient': '+14155550142',
                                       'body': 'Running ten minutes late'})),
            response(text('Shall I record it?')), response(tool_use('c', 'confirm_workflow_request')),
            response(text('Anything else?')),
        ], [triaged(intents=['communication_request'], first_name='Emma', last_name='Wilson'),
            triaged(intents=['communication_request'], confirms_pending='yes')])
        message = _flow(session, client, stub, [
            "This is Emma Wilson, 415 555 0142. Please text the salon that I'm running late.", 'Yes, record it.'])
        assert 'No external message has been sent.' in message['replies'][-1]
        session, client, stub = _session(db, [response(text('Let me get someone.'))], [])
        escalation = _flow(session, client, stub, ['I want to talk to a real person.'])
        return {'legacy_reference': export_catalog('salon').as_dict()['legacy_reference'],
                'booking_and_cancel': booking, 'communication': message, 'escalation': escalation}


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as folder:
        sys.stdout.write(dumps(capture_salon(Path(folder))) + '\n')
