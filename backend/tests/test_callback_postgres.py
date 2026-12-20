"""Callback contracts on a disposable Postgres application store, never a live provider."""
import os
from contextlib import closing

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.agent.escalation import HumanEscalationQueue
from app.api.routes import staff
from app.core.config import settings
from app.db.database import connect, init_db
from app.main import app
from app.workflows.auth import StaffIdentityStore
from tests.test_postgres import pg as pg  # Reuse the suite's isolated schema lifecycle.
from tests import test_callback_operations as contracts

pytestmark = pytest.mark.skipif(not os.environ.get('TEST_POSTGRES_DSN'), reason='Requires disposable TEST_POSTGRES_DSN')


@pytest.fixture
def pg_ops(pg, monkeypatch):
    monkeypatch.setattr(settings, 'staff_api_token', SecretStr('synthetic-shared-' + 's' * 32))
    monkeypatch.setattr(settings, 'staff_oidc_issuer', None)
    queue = HumanEscalationQueue(persist=True)
    monkeypatch.setattr(staff, 'human_queue', queue)
    store = StaffIdentityStore()
    members = {}
    for name, role, clinic in [('alice', 'operator', 'default'), ('bob', 'nurse', 'default'),
                               ('casey', 'clinician', 'default'), ('owner', 'admin', 'default'),
                               ('auditor', 'auditor', 'default'), ('outside', 'operator', 'other')]:
        actor, token = store.create_user(name, role, clinic)
        members[name] = (actor, {'Authorization': 'Bearer ' + token})
    return queue, store, members, TestClient(app)


def test_postgres_callback_history_priority_substring_and_exact_paging(pg_ops):
    contracts.test_full_history_exact_counts_and_priority_before_every_page(pg_ops)


def test_postgres_callback_ownership_acceptance_concurrency_and_revocation(pg_ops):
    contracts.test_deliberate_handover_acceptance_revisions_resolution_and_audit(pg_ops)
    contracts.test_competing_acceptances_and_handover_updates_only_one_wins(pg_ops)
    contracts.test_service_rechecks_revocation_role_and_clinic_after_authentication(pg_ops)


def test_postgres_callback_unicode_phone_filters_and_unsaved_merge(pg_ops, monkeypatch):
    contracts.test_paging_filter_combinations_and_fallback_merge(pg_ops, monkeypatch)
    assert contracts.search(pg_ops, {'query': 'MARIA GONZALEZ (415) 555-0142', 'status': 'all'}).json()['total'] == 6
    assert contracts.search(pg_ops, {'query': '+16505550123', 'status': 'all'}).json()['total'] == 6


def test_postgres_callback_migration_is_idempotent_and_order_index_is_available(pg_ops):
    contracts.make_ticket(pg_ops[0])
    assert contracts.change(pg_ops, 'ESC-0001', 'acknowledge', 1).status_code == 200
    init_db(seed_mock=False)
    init_db(seed_mock=False)
    assert pg_ops[0].ticket('ESC-0001')['revision'] == 2
    with closing(connect()) as conn:
        conn.execute('SET enable_seqscan=off')
        plan = conn.execute("EXPLAIN SELECT * FROM escalation_tickets WHERE status='open' ORDER BY "
            "CASE status WHEN 'open' THEN 0 ELSE 1 END, CASE urgency WHEN 'emergency' THEN 0 WHEN 'urgent' THEN 1 ELSE 2 END, created_at,id LIMIT 25").fetchall()
    assert any('idx_callback_status_order' in row[0] for row in plan)
    assert not any('Sort' in row[0] for row in plan)
