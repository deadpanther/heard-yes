"""Real PG application identities plus the canonical local SQLite booking source.

Uses only the disposable Postgres harness, never an operator's application database.
"""
import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.booking_policy.models import BookingPolicy, SaveBookingPolicy
from app.booking_policy.service import BookingPolicyStore
from app.core.config import settings
from app.db.backend import is_postgres, table_columns
from app.db.database import connect
from app.ehr.sqlite import SqliteEhr
from app.main import app
from app.workflows.auth import StaffIdentityStore
from app.workflows.models import WorkflowError
from tests.test_postgres import pg as disposable_pg

pg = disposable_pg

pytestmark = pytest.mark.skipif(not os.environ.get('TEST_POSTGRES_DSN'), reason='Requires the disposable Postgres harness')


def test_policy_stays_with_real_local_ehr_when_app_auth_is_postgres(pg):
    identities = StaffIdentityStore()
    admin, token = identities.create_user('synthetic-booking-admin', 'admin')
    store, ehr = BookingPolicyStore(), SqliteEhr()
    provider = store.catalog(admin)['providers'][0]
    policy = BookingPolicy(timezone='UTC', duration_minutes=45, buffer_before_minutes=10, buffer_after_minutes=5,
        weekly_windows=[{'day': 'mon', 'start': '09:00', 'end': '12:00', 'location': provider['locations'][0]}],
        exceptions=[{'kind': 'closed', 'date': '2030-01-14'}])
    body = SaveBookingPolicy(base_revision=0, policy=policy)
    def save(_):
        try:
            return store.save(admin, provider['id'], body)['revision']
        except WorkflowError as error:
            return error.status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(save, range(2))) == [1, 409]
    view = store.view(admin, provider['id'])
    assert view['revision'] == 1 and view['updated_by'] == admin.id
    start = datetime(2030, 1, 7)
    slots = ehr.free_slots(provider['id'], start, start + timedelta(days=1))
    assert [s.start.strftime('%H:%M') for s in slots] == ['09:10', '09:55', '10:40']
    assert ehr.free_slots(provider['id'], start + timedelta(days=7), start + timedelta(days=8)) == []
    booking = ehr.book('PAT-1001', slots[0], 'Synthetic PG/local booking')
    assert booking.start == slots[0].start and booking.status == 'booked'
    with closing(connect()) as conn:
        assert is_postgres(conn)
        assert not table_columns(conn, 'doctors')
        assert not table_columns(conn, 'booking_policy_revisions')
    with closing(connect(settings.database_path)) as conn:
        assert not is_postgres(conn)
        assert conn.execute('SELECT COUNT(*) FROM booking_policy_revisions').fetchone()[0] == 1
        assert conn.execute('SELECT saved_by FROM booking_policy_revisions').fetchone()[0] == admin.id
    client = TestClient(app)  # skips lifespan, no external calls
    headers = {'Authorization': 'Bearer ' + token}
    assert client.get('/staff/booking-settings', headers=headers).json()['kind'] == 'local'
    assert client.get('/staff/booking-settings/' + provider['id'], headers=headers).json()['revision'] == 1
    identities.revoke(admin.id)
    assert client.post('/staff/booking-settings/' + provider['id'], headers=headers,
                       json=body.model_dump(mode='json')).status_code in (401, 404)
