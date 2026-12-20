"""Synthetic full-history callback search and deliberate ownership behavior."""
import json
import logging
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from itertools import product

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.agent.escalation import HumanEscalationQueue, _order_key
from app.agent.state import Claims, SessionState
from app.api.routes import staff
from app.core.config import settings
from app.db.backend import DB_ERRORS
from app.db.database import connect, init_db
from app.main import app
from app.schemas.staff import TicketSearch
from app.workflows.auth import StaffIdentityStore
from app.workflows.models import Actor, WorkflowError


@pytest.fixture
def ops(db, monkeypatch):
    monkeypatch.setattr(settings, 'database_path', str(db))
    monkeypatch.setattr(settings, 'clinic_id', 'default')
    monkeypatch.setattr(settings, 'staff_api_token', SecretStr('synthetic-shared-' + 's' * 32))
    monkeypatch.setattr(settings, 'staff_oidc_issuer', None)
    queue = HumanEscalationQueue(db)
    monkeypatch.setattr(staff, 'human_queue', queue)
    store = StaffIdentityStore(db)
    members = {}
    for name, role, clinic in [('alice', 'operator', 'default'), ('bob', 'nurse', 'default'),
                               ('casey', 'clinician', 'default'), ('owner', 'admin', 'default'),
                               ('auditor', 'auditor', 'default'), ('outside', 'operator', 'other')]:
        actor, token = store.create_user(name, role, clinic)
        members[name] = (actor, {'Authorization': 'Bearer ' + token})
    return queue, store, members, TestClient(app)


def make_ticket(queue, urgency='routine', name='María', phone='(415) 555-0142'):
    state = SessionState.new('private-session-bearer-never-searchable')
    state.identity.claims = Claims(first_name=name, last_name='González', phone=phone)
    state.conversation.caller_id = '+1 650 555 0123'
    return queue.create_ticket(state, 'Synthetic callback concern', urgency)['ticket_id']


def search(ops, body=None, who='alice'):
    return ops[3].post('/staff/tickets/search', headers=ops[2][who][1], json=body or {})


def change(ops, ticket, action, revision, who='alice', **body):
    return ops[3].post(f'/staff/tickets/{ticket}/{action}', headers=ops[2][who][1],
                       json={'revision': revision, **body})


def test_full_history_exact_counts_and_priority_before_every_page(ops):
    queue = ops[0]
    with closing(connect()) as conn, conn:
        conn.executemany("INSERT INTO escalation_tickets(session_id,reason,urgency,callback_eta,caller,created_at) "
                         "VALUES (?, 'Synthetic routine', 'routine', 'soon', ?, '2026-11-01T09:00:00')",
                         [(f'secret-{i}', json.dumps({'first_name': f'Caller{i}'})) for i in range(351)])
    urgent = make_ticket(queue, 'urgent')
    emergency = make_ticket(queue, 'emergency')
    resolved = make_ticket(queue, 'emergency')
    queue.resolve(resolved)
    first = search(ops, {'status': 'all', 'page_size': 100}).json()
    assert first['total'] == 354 and first['pages'] == 4
    assert first['has_next'] and not first['has_previous']
    assert [ticket['ticket_id'] for ticket in first['tickets'][:2]] == [emergency, urgent]
    second = search(ops, {'status': 'all', 'page': 2, 'page_size': 100}).json()
    third = search(ops, {'status': 'all', 'page': 3, 'page_size': 100}).json()
    last = search(ops, {'status': 'all', 'page': 4, 'page_size': 100}).json()
    assert len(second['tickets']) == 100 and len(last['tickets']) == 54
    ids = [ticket['ticket_id'] for page in [first, second, third, last] for ticket in page['tickets']]
    assert len(set(ids)) == 354 and ids[-1] == resolved
    assert last['has_previous'] and not last['has_next']
    deep = search(ops, {'query': 'Caller350'}).json()
    assert deep['total'] == 1 and deep['tickets'][0]['caller']['first_name'] == 'Caller350'
    # Nonempty query scans more than one driver batch with no omissions at equal times.
    text_pages = [search(ops, {'status': 'all', 'query': 'synthetic', 'page': page, 'page_size': 100}).json()
                  for page in (1, 2, 3, 4)]
    assert all(page['total'] == 354 for page in text_pages)
    assert [ticket['ticket_id'] for page in text_pages for ticket in page['tickets']] == ids
    beyond = search(ops, {'page': 99}).json()
    assert beyond['tickets'] == [] and beyond['total'] == 353
    assert len(ops[3].get('/staff/tickets', headers=ops[2]['alice'][1]).json()['tickets']) == 200


@pytest.mark.parametrize('query', ['MARIA GONZALEZ', 'mari\u0301a', '4155550142', '(415) 555-0142',
                                    '+16505550123', '650.555.0123', 'callback concern', 'esc-0001'])
def test_unicode_and_phone_searches(ops, query):
    ticket = make_ticket(ops[0])
    response = search(ops, {'query': query})
    assert response.status_code == 200
    assert [row['ticket_id'] for row in response.json()['tickets']] == [ticket]


def test_extended_combining_marks_casefold_literal_patterns_and_no_session_search(ops):
    make_ticket(ops[0], name='Straße\u1ab0')
    assert search(ops, {'query': 'STRASSE'}).json()['total'] == 1
    for query in ['%', '_', "' OR 1=1 --", '+++', 'private-session-bearer-never-searchable']:
        assert search(ops, {'query': query}).json()['total'] == 0
    with closing(connect()) as conn, conn:
        conn.execute('UPDATE escalation_tickets SET caller=?',
                     (json.dumps({'first_name': 'Synthetic', 'session_id': 'hidden-secret'}),))
    response = search(ops)
    assert 'hidden-secret' not in response.text and 'session_id' not in response.text
    assert search(ops, {'query': 'hidden-secret'}).json()['total'] == 0


def test_paging_filter_combinations_and_fallback_merge(ops, monkeypatch):
    queue = ops[0]
    first = make_ticket(queue, 'emergency')
    second = make_ticket(queue, 'urgent')
    third = make_ticket(queue)
    fourth = make_ticket(queue, 'emergency')
    change(ops, second, 'acknowledge', 1)
    change(ops, third, 'handover', 1, who='owner', assignee_id='bob', reason='Synthetic shift')
    change(ops, fourth, 'resolve', 1)
    monkeypatch.setattr(queue, '_insert', lambda _: None)
    lost = make_ticket(queue, 'emergency')
    lost_resolved = make_ticket(queue)
    change(ops, lost_resolved, 'resolve', 1)
    change(ops, lost, 'handover', 1, who='owner', assignee_id='casey', reason='Synthetic shift')
    all_tickets = queue.queue('all')
    for status, urgency, ownership, query in product(('open', 'resolved', 'all'), ('all', 'priority', 'routine'),
        ('all', 'unacknowledged', 'acknowledged', 'assigned', 'unassigned'), ('', 'gonzalez')):
        expected = [ticket for ticket in all_tickets if (status == 'all' or ticket['status'] == status)
                    and (urgency == 'all' or ticket['urgency'] != 'routine' if urgency == 'priority' else urgency == 'all' or ticket['urgency'] == urgency)
                    and {'all': True, 'unacknowledged': ticket['status'] == 'open' and not ticket['acknowledged_at'],
                         'acknowledged': bool(ticket['acknowledged_at']),
                         'assigned': ticket['status'] == 'open' and bool(ticket['assigned_to']) and not ticket['acknowledged_at'],
                         'unassigned': ticket['status'] == 'open' and not ticket['assigned_to'] and not ticket['acknowledged_at']}[ownership]]
        expected.sort(key=_order_key)
        base = {'status': status, 'urgency': urgency, 'ownership': ownership, 'query': query, 'page_size': 2}
        pages = [search(ops, {**base, 'page': page}).json() for page in range(1, (len(expected) + 1) // 2 + 2)]
        assert all(page['total'] == len(expected) for page in pages), base
        assert [ticket['ticket_id'] for page in pages for ticket in page['tickets']] == [ticket['ticket_id'] for ticket in expected], base
    assert first != lost


@pytest.mark.parametrize('body', [
    {'status': 'closed'}, {'urgency': 'critical'}, {'ownership': 'mine'}, {'page': 0}, {'page': -1},
    {'page': 1.1}, {'page': True}, {'page': '1'}, {'page': 1_000_001}, {'page_size': 0}, {'page_size': 101},
    {'query': 'a' * 201}, {'query': None}, {'query': 42}, {'query': 'null\0text'}, {'session_id': 'private'},
])
def test_search_inputs_validated_no_store_and_no_patient_logs(ops, body, caplog):
    caplog.set_level(logging.INFO, logger='app.request')
    response = search(ops, body)
    assert response.status_code == 422 and response.headers['cache-control'] == 'no-store'
    assert str(body) not in caplog.text


def test_search_and_roster_are_private_no_store_and_operational_only(ops, caplog):
    make_ticket(ops[0])
    caplog.set_level(logging.INFO, logger='app.request')
    response = search(ops, {'query': 'María 4155550142'})
    assert response.headers['cache-control'] == 'no-store'
    assert 'María' not in caplog.text and '4155550142' not in caplog.text
    assert response.request.url.path == '/staff/tickets/search' and not response.request.url.query
    for who, code in [('auditor', 403), ('outside', 404)]:
        assert search(ops, who=who).status_code == code
        assert ops[3].get('/staff/roster', headers=ops[2][who][1]).status_code == code
    for path in ('/staff/tickets/search', '/staff/roster'):
        response = ops[3].post(path, json={}) if path.endswith('search') else ops[3].get(path)
        assert response.status_code == 401 and response.headers['cache-control'] == 'no-store'
    roster = ops[3].get('/staff/roster', headers=ops[2]['bob'][1])
    assert roster.headers['cache-control'] == 'no-store'
    assert roster.json() == {'actor': {'id': 'bob', 'role': 'nurse', 'personal': True}, 'members': [
        {'id': 'alice', 'role': 'operator'}, {'id': 'bob', 'role': 'nurse'},
        {'id': 'casey', 'role': 'clinician'}, {'id': 'owner', 'role': 'admin'}]}
    assert all(secret not in roster.text for secret in ['token', 'hash', 'oidc', 'outside', 'auditor'])
    ops[1].revoke('alice')
    assert search(ops).status_code == 401
    assert 'alice' not in [member['id'] for member in ops[3].get('/staff/roster', headers=ops[2]['bob'][1]).json()['members']]


def test_deliberate_handover_acceptance_revisions_resolution_and_audit(ops):
    ticket = make_ticket(ops[0])
    accepted = change(ops, ticket, 'acknowledge', 1)
    assert accepted.status_code == 200 and accepted.json()['revision'] == 2
    assert accepted.json()['acknowledged_by'] == 'alice'
    accepted_at = accepted.json()['acknowledged_at']
    handed = change(ops, ticket, 'handover', 2, assignee_id='bob', reason='Next shift should call back')
    assert handed.status_code == 200
    body = handed.json()
    assert body['revision'] == 3 and body['assigned_to'] == 'bob' and body['assigned_by'] == 'alice'
    assert body['acknowledged_at'] is None and body['acknowledged_by'] is None
    assert change(ops, ticket, 'acknowledge', 3, who='casey').status_code == 403
    assert change(ops, ticket, 'acknowledge', 3, who='owner').status_code == 403
    assert change(ops, ticket, 'resolve', 3).status_code == 403
    assert change(ops, ticket, 'handover', 3, who='bob', assignee_id='casey', reason='Not accepted yet').status_code == 403
    accepted = change(ops, ticket, 'acknowledge', 3, who='bob').json()
    assert accepted['revision'] == 4 and accepted['acknowledged_by'] == 'bob'
    assert change(ops, ticket, 'acknowledge', 4, who='bob').json()['revision'] == 4
    assert change(ops, ticket, 'resolve', 3, who='bob').status_code == 409
    resolved = change(ops, ticket, 'resolve', 4, who='bob').json()
    assert resolved['revision'] == 5 and resolved['resolved_at']
    assert change(ops, ticket, 'resolve', 5, who='bob').json() == resolved
    assert change(ops, ticket, 'handover', 5, who='owner', assignee_id='alice', reason='Too late').status_code == 409
    with closing(connect()) as conn:
        events = [dict(row) for row in conn.execute('SELECT * FROM staff_queue_events ORDER BY id')]
    assert [event['action'] for event in events] == ['acknowledged', 'handed_over', 'acknowledged', 'resolved']
    assert json.loads(events[1]['details']) == {'revision': 3, 'previous_assignee': None,
        'previous_accepted_by': 'alice', 'previous_accepted_at': accepted_at,
        'assignee': 'bob', 'reason': 'Next shift should call back'}


def test_admin_reassignment_requires_reason_and_cannot_claim_acceptance(ops):
    ticket = make_ticket(ops[0])
    for who in ('alice', 'bob'):
        assert change(ops, ticket, 'handover', 1, who=who, assignee_id='casey', reason='Synthetic').status_code == 403
    for extra in ({'reason': ''}, {'reason': '   '}, {'reason': 'bad\0reason'}, {'reason': None}, {'reason': 'r' * 1001}):
        assert change(ops, ticket, 'handover', 1, who='owner', assignee_id='alice', **extra).status_code == 422
    assigned = change(ops, ticket, 'handover', 1, who='owner', assignee_id='alice', reason='Owner routing').json()
    assert assigned['acknowledged_by'] is None and assigned['assigned_to'] == 'alice'
    reassigned = change(ops, ticket, 'handover', 2, who='owner', assignee_id='bob', reason='Shift coverage').json()
    assert reassigned['revision'] == 3 and reassigned['acknowledged_at'] is None
    assert change(ops, ticket, 'acknowledge', 2).status_code == 409
    assert change(ops, ticket, 'acknowledge', 3).status_code == 403
    assert change(ops, ticket, 'handover', 3, who='owner', assignee_id='bob', reason='Same').status_code == 409


@pytest.mark.parametrize('assignee', ['outside', 'auditor', 'missing', 'legacy-operator', 'revoked'])
def test_assignees_must_be_active_operational_personal_and_same_business(ops, assignee):
    ops[1].create_user('revoked', 'operator')
    ops[1].revoke('revoked')
    ticket = make_ticket(ops[0])
    assert change(ops, ticket, 'handover', 1, who='owner', assignee_id=assignee, reason='Synthetic').status_code == 422
    assert ops[0].ticket(ticket)['revision'] == 1


@pytest.mark.parametrize('action', ['acknowledge', 'resolve', 'handover'])
def test_revision_and_access_are_required_on_every_http_write(ops, action):
    ticket = make_ticket(ops[0])
    extra = {'assignee_id': 'bob', 'reason': 'Synthetic'} if action == 'handover' else {}
    path = f'/staff/tickets/{ticket}/{action}'
    for revision in (None, 0, -1, '1', True, 1.5):
        body = extra if revision is None else {'revision': revision, **extra}
        assert ops[3].post(path, headers=ops[2]['owner'][1], json=body).status_code == 422
    for who, code in [('outside', 404), ('auditor', 403)]:
        response = change(ops, ticket, action, 1, who=who, **extra)
        assert response.status_code == code and response.headers['cache-control'] == 'no-store'
    assert ops[3].post(path, json={'revision': 1, **extra}).status_code == 401
    assert change(ops, ticket, action, 1, who='owner', actor={'id': 'bob'}, **extra).status_code == 422
    ops[1].revoke('owner')
    assert change(ops, ticket, action, 1, who='owner', **extra).status_code == 401
    assert ops[0].ticket(ticket)['revision'] == 1


def test_service_rechecks_revocation_role_and_clinic_after_authentication(ops):
    ticket = make_ticket(ops[0])
    actor = ops[2]['alice'][0]
    ops[1].revoke('alice')
    for invalid in (actor, Actor(id='bob', role='admin'), Actor(id='outside', role='operator', clinic_id='other')):
        with pytest.raises(WorkflowError):
            ops[0].change(ticket, invalid, 1, 'acknowledged')
    assert ops[0].ticket(ticket)['revision'] == 1


def test_competing_acceptances_and_handover_updates_only_one_wins(ops):
    ticket = make_ticket(ops[0])
    def accept(who):
        # Separate queue instances prove the DB lock/CAS, not this worker's memory lock.
        try:
            return HumanEscalationQueue().change(ticket, ops[2][who][0], 1, 'acknowledged')['revision']
        except WorkflowError as error:
            return error.status_code
    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(accept, ['alice', 'bob'])) == [2, 409]
    owner = ops[0].ticket(ticket)['acknowledged_by']
    def handover(target):
        try:
            return HumanEscalationQueue().change(ticket, ops[2][owner][0], 2, 'handed_over',
                assignee_id=target, reason='Synthetic shift')['revision']
        except WorkflowError as error:
            return error.status_code
    targets = [name for name in ('alice', 'bob', 'casey') if name != owner]
    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(handover, targets)) == [3, 409]
    assert ops[0].ticket(ticket)['acknowledged_by'] is None


def test_shared_identity_cannot_handover_or_accept_another_persons_assignment(ops):
    ticket = make_ticket(ops[0])
    headers = {'Authorization': 'Bearer ' + settings.staff_api_token.get_secret_value()}
    assert ops[3].post(f'/staff/tickets/{ticket}/acknowledge', headers=headers, json={'revision': 1}).status_code == 200
    assert ops[3].post(f'/staff/tickets/{ticket}/handover', headers=headers,
        json={'revision': 2, 'assignee_id': 'bob', 'reason': 'Shared login'}).status_code == 403
    assert change(ops, ticket, 'handover', 2, who='owner', assignee_id='bob', reason='Personal assignment').status_code == 200
    assert ops[3].post(f'/staff/tickets/{ticket}/acknowledge', headers=headers, json={'revision': 3}).status_code == 403


def test_fallback_handover_survives_failed_audit_without_claiming_success(ops, monkeypatch):
    queue = ops[0]
    monkeypatch.setattr(queue, '_insert', lambda _: None)
    ticket = make_ticket(queue, 'emergency')
    assert change(ops, ticket, 'acknowledge', 1).status_code == 200
    original_audit = queue._audit
    def broken_audit(*args):
        import sqlite3
        raise sqlite3.OperationalError('Synthetic full disk')
    monkeypatch.setattr(queue, '_audit', broken_audit)
    with pytest.raises(DB_ERRORS):
        queue.change(ticket, ops[2]['alice'][0], 2, 'handed_over', assignee_id='bob', reason='Synthetic')
    assert queue.ticket(ticket)['revision'] == 2 and queue.ticket(ticket)['acknowledged_by'] == 'alice'
    monkeypatch.setattr(queue, '_audit', original_audit)
    assert change(ops, ticket, 'handover', 2, assignee_id='bob', reason='Storage recovered').status_code == 200
    assert change(ops, ticket, 'acknowledge', 3, who='bob').status_code == 200
    assert change(ops, ticket, 'resolve', 4, who='bob').status_code == 200
    assert search(ops, {'status': 'resolved'}).json()['tickets'][0]['ticket_id'] == ticket


def test_existing_tickets_migrate_once_and_sqlite_uses_status_order_index(ops):
    make_ticket(ops[0])
    change(ops, 'ESC-0001', 'acknowledge', 1)
    init_db(settings.database_path)
    init_db(settings.database_path)
    assert ops[0].ticket('ESC-0001')['revision'] == 2
    with closing(connect()) as conn:
        plan = conn.execute("EXPLAIN QUERY PLAN SELECT * FROM escalation_tickets WHERE status='open' ORDER BY "
            "CASE status WHEN 'open' THEN 0 ELSE 1 END, CASE urgency WHEN 'emergency' THEN 0 WHEN 'urgent' THEN 1 ELSE 2 END, created_at,id LIMIT 25").fetchall()
    assert any('idx_callback_status_order' in row['detail'] for row in plan)
    assert not any('TEMP B-TREE' in row['detail'] for row in plan)


def test_many_unsaved_positions_merge_without_gaps_or_duplicates(ops, monkeypatch):
    queue = ops[0]
    with closing(connect()) as conn, conn:
        conn.executemany("INSERT INTO escalation_tickets(session_id,reason,urgency,callback_eta,caller,created_at,status) "
                         "VALUES ('private', 'Synthetic match', ?, 'soon', '{}', ?, ?)",
                         [(('routine', 'urgent', 'emergency')[i % 3], f'2026-11-01T09:{i % 60:02d}:00',
                           'resolved' if i % 7 == 0 else 'open') for i in range(83)])
    monkeypatch.setattr(queue, '_insert', lambda _: None)
    for i in range(17):
        ticket = make_ticket(queue, ('routine', 'urgent', 'emergency')[i % 3])
        queue._tickets[-1]['created_at'] = f'2026-11-01T09:{i * 3:02d}:00'
        if i % 5 == 0:
            queue.resolve(ticket)
    expected = sorted(queue.queue('all'), key=_order_key)
    for query, size in product(('', 'synthetic'), (1, 7, 25)):
        found = []
        for page in range(1, (len(expected) + size - 1) // size + 2):
            result = queue.search(TicketSearch(status='all', query=query, page=page, page_size=size))
            assert result['total'] == 100
            found.extend(ticket['ticket_id'] for ticket in result['tickets'])
        assert found == [ticket['ticket_id'] for ticket in expected]


def test_persisted_ownership_and_revision_roll_back_with_failed_audit(ops, monkeypatch):
    ticket = make_ticket(ops[0])
    def broken_audit(*args):
        import sqlite3
        raise sqlite3.OperationalError('Synthetic full disk')
    monkeypatch.setattr(ops[0], '_audit', broken_audit)
    with pytest.raises(DB_ERRORS):
        ops[0].change(ticket, ops[2]['alice'][0], 1, 'acknowledged')
    found = ops[0].ticket(ticket)
    assert found['revision'] == 1 and found['acknowledged_by'] is None
