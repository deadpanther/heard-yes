"""Synthetic owner settings exercised through the real authoritative local adapter."""
import asyncio
import json
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, date, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

from app.booking_policy.models import BookingPolicy, SaveBookingPolicy
from app.booking_policy.service import BookingPolicyStore
from app.core.config import settings
from app.db.database import connect, init_db, require_empty_sqlite_app_store
from app.ehr import EhrError, SlotUnavailable
from app.ehr.models import Slot
from app.ehr.sqlite import SqliteEhr
from app.main import app
from app.services.scheduling import slots_for_day
from app.workflows.auth import StaffIdentityStore
from app.workflows.models import Actor, WorkflowError

DAY = date(2030, 1, 7)  # Monday, independent of seeded appointment dates
START = datetime(2030, 1, 7)
END = START + timedelta(days=1)


@pytest.fixture
def setup(db, monkeypatch):
    for name, value in {'database_path': str(db), 'clinic_id': 'booking-test', 'clinic_timezone': 'America/Los_Angeles',
                        'ehr_backend': 'sqlite', 'staff_api_token': None, 'staff_oidc_issuer': None,
                        'workflow_enabled': False, 'business_profile': 'clinic'}.items():
        monkeypatch.setattr(settings, name, value)
    identities = StaffIdentityStore(db)
    admin, token = identities.create_user('booking-admin', 'admin', settings.clinic_id)
    store, ehr = BookingPolicyStore(), SqliteEhr(db)
    source = store.view(admin, 'DOC-002')
    location = source['provider']['locations'][0]
    policy = BookingPolicy(timezone=settings.clinic_timezone, duration_minutes=30, buffer_before_minutes=0,
                           buffer_after_minutes=0, weekly_windows=[{'day': 'mon', 'start': '09:00', 'end': '12:00',
                                                                    'location': location}], exceptions=[])
    return db, identities, admin, token, store, ehr, policy


def save(setup, policy=None, revision=0):
    _, _, admin, _, store, _, baseline = setup
    return store.save(admin, 'DOC-002', SaveBookingPolicy(base_revision=revision, policy=policy or baseline))


def change(policy, **values):
    return BookingPolicy.model_validate({**policy.model_dump(mode='python'), **values})


def times(ehr):
    return [s.start.strftime('%H:%M') for s in ehr.free_slots('DOC-002', START, END)]


def test_unsaved_preserves_exact_legacy_availability_and_directory(setup):
    db, _, admin, _, store, ehr, _ = setup
    with closing(connect(db)) as conn:
        for doctor in conn.execute('SELECT * FROM doctors'):
            expected = [Slot(doctor['doc_id'], s['start'], s['end'], s['location'])
                        for n in range(7) for s in slots_for_day(json.loads(doctor['doctor_time']),
                                                              doctor['slot_minutes'], DAY + timedelta(days=n))]
            assert ehr.free_slots(doctor['doc_id'], START, START + timedelta(days=7)) == expected
            assert [h.__dict__ for h in ehr.practitioner(doctor['doc_id']).weekly_hours] == json.loads(doctor['doctor_time'])
    assert store.view(admin, 'DOC-002')['revision'] == 0


def test_duration_buffers_both_edges_and_occupied_intervals(setup):
    db, _, admin, _, store, ehr, baseline = setup
    original_patients = ehr.patient('PAT-1001')
    policy = change(baseline, duration_minutes=40, buffer_before_minutes=10, buffer_after_minutes=10)
    save(setup, policy)
    assert times(ehr) == ['09:10', '09:50', '10:30', '11:10']
    slots = ehr.free_slots('DOC-002', START, END)
    assert all((s.end - s.start).seconds == 40 * 60 for s in slots)
    booked = ehr.book('PAT-1001', slots[1], 'Synthetic booking')
    # 09:10 ends at 09:50, but its cleanup conflicts with the booked prep interval.
    assert times(ehr) == ['11:10']
    with pytest.raises(SlotUnavailable):
        ehr.book('PAT-1002', slots[0], None)
    assert ehr.patient('PAT-1001') == original_patients
    assert ehr.appointment(booked.id) == booked
    assert store.view(admin, 'DOC-002')['revision'] == 1
    with closing(connect(db)) as conn:
        assert conn.execute("SELECT slot_minutes FROM doctors WHERE doc_id='DOC-002'").fetchone()[0] == 20


def test_buffer_reaches_actual_appointment_outside_query_and_window(setup):
    _, _, _, _, _, ehr, baseline = setup
    # Book under an older policy outside the later bookable window.
    save(setup, change(baseline, weekly_windows=[{'day': 'mon', 'start': '08:00', 'end': '12:00',
                                                'location': baseline.weekly_windows[0].location}]))
    old = ehr.book('PAT-1001', ehr.free_slots('DOC-002', START, END)[0], None)
    policy = change(baseline, buffer_before_minutes=10, buffer_after_minutes=60)
    save(setup, policy, revision=1)
    assert times(ehr) == ['09:40', '10:10']
    # Old actual service ends at 08:30; cleanup extends to 09:30. Query starts after old end.
    assert [s.start.strftime('%H:%M') for s in ehr.free_slots('DOC-002', START.replace(hour=9), END)] == ['09:40', '10:10']
    assert ehr.appointment(old.id) == old


@pytest.mark.parametrize('busy_start,busy_end,blocked', [
    ('2030-01-06T23:50', '2030-01-07T08:41', True),
    ('2030-01-06T23:50', '2030-01-07T08:40', False),
    ('2030-01-07T10:09', '2030-01-07T10:30', True),
    ('2030-01-07T10:10', '2030-01-07T10:30', False),
    ('2030-01-06T23:50', '2030-01-08T00:10', True),
])
def test_narrow_search_keeps_both_buffers_and_spanning_appointments(setup, busy_start, busy_end, blocked):
    db, _, _, _, _, ehr, baseline = setup
    save(setup, change(baseline, buffer_before_minutes=10, buffer_after_minutes=20))
    offer = ehr.free_slots('DOC-002', START, END)[0]  # 09:10 to 09:40, with 30 total buffer minutes
    with closing(connect(db)) as conn, conn:
        conn.execute('INSERT INTO appointments (app_id,patient_id,doc_id,start_time,end_time,location,status,created_at) '
                     "VALUES ('APT-RANGE','PAT-1002','DOC-002',?,?,?,'scheduled',?)",
                     (busy_start, busy_end, offer.location, START.isoformat()))
    # Availability limits slot starts; the appointment can end beyond this one-minute query.
    assert ehr.free_slots('DOC-002', offer.start, offer.start + timedelta(minutes=1)) == ([] if blocked else [offer])
    if blocked:
        with pytest.raises(SlotUnavailable):
            ehr.book('PAT-1001', offer, None)
    else:
        assert ehr.book('PAT-1001', offer, None).start == offer.start


def test_closed_special_hours_time_off_and_locations_override_weekly(setup):
    _, _, _, _, _, ehr, baseline = setup
    loc = baseline.weekly_windows[0].location
    policy = change(baseline, buffer_before_minutes=10, buffer_after_minutes=5, exceptions=[
        {'kind': 'hours', 'date': DAY.isoformat(), 'windows': [{'start': '13:00', 'end': '16:00', 'location': loc}]},
        {'kind': 'time_off', 'date': DAY.isoformat(), 'start': '14:00', 'end': '15:00'},
        {'kind': 'closed', 'date': (DAY + timedelta(days=7)).isoformat()},
    ])
    save(setup, policy)
    assert times(ehr) == ['13:10', '15:10']  # 13:40 cleanup and 14:40 prep touch time off
    assert ehr.free_slots('DOC-002', START + timedelta(days=7), END + timedelta(days=7)) == []
    assert ehr.free_slots('DOC-002', START + timedelta(days=1), END + timedelta(days=1)) == []
    save(setup, change(policy, weekly_windows=[], exceptions=[policy.exceptions[0]]), revision=1)
    assert times(ehr) == ['13:10', '13:40', '14:10', '14:40', '15:10']


@pytest.mark.parametrize('edit', [
    {'duration_minutes': 45}, {'buffer_before_minutes': 10}, {'buffer_after_minutes': 20},
    {'exceptions': [{'kind': 'closed', 'date': DAY.isoformat()}]},
    {'exceptions': [{'kind': 'time_off', 'date': DAY.isoformat(), 'start': '09:00', 'end': '10:00'}]},
    {'weekly_windows': []},
])
def test_stale_offers_refused_and_failed_reschedule_preserves_existing_appointment(setup, edit):
    _, _, _, _, _, ehr, baseline = setup
    save(setup)
    slots = ehr.free_slots('DOC-002', START, END)
    existing = ehr.book('PAT-1001', slots[0] if 'buffer_after_minutes' in edit else slots[-1], 'Keep me')
    save(setup, change(baseline, **edit), revision=1)
    stale = slots[-1] if 'buffer_after_minutes' in edit else slots[0]
    with pytest.raises(SlotUnavailable):
        ehr.book('PAT-1002', stale, None)
    with pytest.raises(SlotUnavailable):
        ehr.reschedule(existing.id, stale)
    assert ehr.appointment(existing.id) == existing


def test_still_valid_offer_and_valid_reschedule_work(setup):
    _, _, _, _, _, ehr, baseline = setup
    save(setup)
    slots = ehr.free_slots('DOC-002', START, END)
    existing = ehr.book('PAT-1001', slots[-1], None)
    save(setup, change(baseline, exceptions=[{'kind': 'closed', 'date': '2030-01-08'}]), revision=1)
    moved = ehr.reschedule(existing.id, slots[0])
    assert moved.start == slots[0].start and moved.status == 'booked'
    assert ehr.appointment(existing.id).status == 'cancelled'
    assert '09:00' not in times(ehr)


def test_saves_audit_revisions_without_changing_existing_records(setup):
    db, _, admin, _, store, ehr, baseline = setup
    with closing(connect(db)) as conn:
        before = [tuple(row) for row in conn.execute('SELECT * FROM appointments ORDER BY id')]
    result = save(setup)
    assert result['revision'] == 1 and result['updated_by'] == admin.id
    assert result['timezone_matches'] and result['policy']['duration_minutes'] == 30
    assert [h.start for h in ehr.practitioner('DOC-002').weekly_hours] == ['09:00']
    with pytest.raises(WorkflowError) as error:
        save(setup)
    assert error.value.status_code == 409
    with closing(connect(db)) as conn:
        assert [tuple(row) for row in conn.execute('SELECT * FROM appointments ORDER BY id')] == before
        rows = conn.execute('SELECT * FROM booking_policy_revisions').fetchall()
        assert len(rows) == 1 and rows[0]['saved_by'] == admin.id
        assert datetime.fromisoformat(rows[0]['saved_at']).tzinfo == UTC
    assert store.view(admin, 'DOC-002')['history'][0]['revision'] == 1


@pytest.mark.parametrize('edit', [
    {'duration_minutes': 0}, {'duration_minutes': 481}, {'duration_minutes': True}, {'duration_minutes': '30'},
    {'buffer_before_minutes': -1}, {'buffer_after_minutes': 241}, {'timezone': 'Mars/Test'},
    {'timezone': '+04:00'}, {'authority': 'admin'},
    {'weekly_windows': [{'day': 'mon', 'start': '09:00Z', 'end': '12:00', 'location': 'A'}]},
    {'weekly_windows': [{'day': 'mon', 'start': '09:00:30', 'end': '12:00', 'location': 'A'}]},
    {'weekly_windows': [{'day': 'mon', 'start': '23:00', 'end': '02:00', 'location': 'A'}]},
    {'weekly_windows': [{'day': 'mon', 'start': '09:00', 'end': '09:15', 'location': 'A'}]},
    {'weekly_windows': [{'day': 'mon', 'start': '09:00', 'end': '12:00', 'location': 'A'},
                        {'day': 'mon', 'start': '11:00', 'end': '13:00', 'location': 'B'}]},
    {'exceptions': [{'kind': 'closed', 'date': '2030-02-30'}]},
    {'exceptions': [{'kind': 'closed', 'date': '20300101'}]},
    {'exceptions': [{'kind': 'closed', 'date': '2030-01-07'}, {'kind': 'closed', 'date': '2030-01-07'}]},
    {'exceptions': [{'kind': 'closed', 'date': '2030-01-07'},
                    {'kind': 'time_off', 'date': '2030-01-07', 'start': '09:00', 'end': '10:00'}]},
    {'exceptions': [{'kind': 'hours', 'date': '2030-01-07', 'windows': []}]},
    {'exceptions': [{'kind': 'hours', 'date': '2030-01-07', 'windows': [
        {'start': '09:00', 'end': '11:00', 'location': 'A'}, {'start': '10:00', 'end': '12:00', 'location': 'A'}]}]},
    {'exceptions': [{'kind': 'time_off', 'date': '2030-01-07', 'start': '09:00', 'end': '10:00'},
                    {'kind': 'time_off', 'date': '2030-01-07', 'start': '09:00', 'end': '10:00'}]},
])
def test_policy_shape_rejects_invalid_rules(setup, edit):
    baseline = setup[-1]
    with pytest.raises(ValidationError):
        change(baseline, **edit)


def test_provider_location_timezone_and_revision_validation(setup):
    _, _, admin, _, store, ehr, baseline = setup
    for edit in [change(baseline, timezone='UTC'), change(baseline, weekly_windows=[
        {'day': 'mon', 'start': '09:00', 'end': '12:00', 'location': 'Unassigned location'}]),
        change(baseline, exceptions=[{'kind': 'hours', 'date': '2030-01-07', 'windows': [
            {'start': '09:00', 'end': '12:00', 'location': 'Unassigned location'}]}])]:
        with pytest.raises(WorkflowError) as error:
            save(setup, edit)
        assert error.value.status_code == 422
    with pytest.raises(WorkflowError) as error:
        store.save(admin, 'MISSING', SaveBookingPolicy(base_revision=0, policy=baseline))
    assert error.value.status_code == 404
    with pytest.raises(ValidationError):
        store.save(admin, 'DOC-002', SaveBookingPolicy.model_construct(base_revision=True, policy=baseline))
    with pytest.raises(EhrError, match='naive clinic-local'):
        ehr.free_slots('DOC-002', START.replace(tzinfo=UTC), END.replace(tzinfo=UTC))
    assert store.view(admin, 'DOC-002')['revision'] == 0


def test_timezone_change_blocks_scheduling_until_explicit_review(setup, monkeypatch):
    _, _, admin, _, store, ehr, baseline = setup
    save(setup)
    monkeypatch.setattr(settings, 'clinic_timezone', 'UTC')
    view = store.view(admin, 'DOC-002')
    assert not view['timezone_matches'] and view['runtime_timezone'] == 'UTC'
    assert ehr.practitioners()  # directory/startup still usable for recovery
    with pytest.raises(EhrError, match='admin review'):
        times(ehr)
    save(setup, change(baseline, timezone='UTC'), revision=1)
    assert times(ehr)


def test_server_local_clock_is_explicit_when_no_timezone_configured(setup, monkeypatch):
    _, _, admin, _, store, ehr, baseline = setup
    monkeypatch.setattr(settings, 'clinic_timezone', None)
    assert store.catalog(admin)['timezone'] == 'server-local'
    save(setup, change(baseline, timezone='server-local'))
    assert times(ehr)


def test_unauthorized_forged_cross_business_and_revoked_actors_cannot_read_or_edit(setup):
    _, identities, admin, _, store, _, policy = setup
    operator, _ = identities.create_user('staff', 'operator', settings.clinic_id)
    actors = [operator, Actor(id=operator.id, role='admin', clinic_id=settings.clinic_id),
              Actor(id=admin.id, role='admin', clinic_id='other'),
              Actor(id='legacy-operator', role='admin', clinic_id=settings.clinic_id),
              Actor(id='automation:fake', role='admin', clinic_id=settings.clinic_id)]
    identities.revoke(admin.id, admin.clinic_id)
    for actor in [*actors, admin]:
        for action in [lambda: store.catalog(actor), lambda: store.view(actor, 'DOC-002'),
                       lambda: store.save(actor, 'DOC-002', SaveBookingPolicy(base_revision=0, policy=policy))]:
            with pytest.raises(WorkflowError):
                action()


def test_cross_business_source_binding_is_not_reinterpreted(setup):
    db, _, admin, _, store, _, _ = setup
    with closing(connect(db)) as conn, conn:
        conn.execute('CREATE TABLE app_clinic (id INTEGER PRIMARY KEY,clinic_id TEXT)')
        conn.execute("INSERT INTO app_clinic VALUES (1,'other')")
    with pytest.raises(WorkflowError) as error:
        store.catalog(admin)
    assert error.value.status_code == 404


def test_concurrent_saves_have_one_winner(setup):
    _, _, _, _, _, _, _ = setup
    def attempt(_):
        try:
            return save(setup)['revision']
        except WorkflowError as error:
            return error.status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(attempt, range(2))) == [1, 409]


def test_fhir_catalog_is_readonly_and_writes_never_touch_local_source(setup, monkeypatch):
    db, _, admin, _, store, _, policy = setup
    monkeypatch.setattr(settings, 'ehr_backend', 'fhir')
    # Source path deliberately missing: FHIR refusal must not open/create it.
    store.ehr_db_path = db.parent / 'must-not-exist.db'
    assert store.catalog(admin)['kind'] == 'unsupported'
    for action in [lambda: store.view(admin, 'DOC-002'), lambda: save(setup)]:
        with pytest.raises(WorkflowError) as error:
            action()
        assert error.value.status_code == 409 and 'FHIR' in str(error.value)
    assert not store.ehr_db_path.exists()


def test_separate_application_database_never_supplies_provider_or_policy_tables(setup, tmp_path):
    db, _, _, _, _, _, baseline = setup
    app_db = tmp_path / 'only-identities.db'
    identities = StaffIdentityStore(app_db)
    admin, _ = identities.create_user('separate-admin', 'admin', settings.clinic_id)
    store = BookingPolicyStore(app_db, ehr_db_path=db)
    assert store.catalog(admin)['providers']
    store.save(admin, 'DOC-002', SaveBookingPolicy(base_revision=0, policy=baseline))
    assert times(SqliteEhr(db)) == ['09:00', '09:30', '10:00', '10:30', '11:00', '11:30']
    with closing(connect(app_db)) as conn:
        assert conn.execute("SELECT name FROM sqlite_master WHERE name IN ('doctors','booking_policy_revisions')").fetchall() == []
    # Canonical EHR policies are allowed to coexist with PG app storage (not mistaken for abandoned app data).
    source_only = tmp_path / 'source-only.db'
    init_db(source_only)
    with closing(connect(source_only)) as conn, conn:
        conn.execute('INSERT INTO booking_policy_revisions VALUES (?,?,?,?,?,?)',
                     (settings.clinic_id, 'DOC-002', 1, baseline.model_dump_json(), admin.id, datetime.now(UTC).isoformat()))
    require_empty_sqlite_app_store(source_only)


def test_routes_auth_scoping_revision_readonly_and_safe_errors(setup, monkeypatch):
    db, identities, admin, token, _, _, policy = setup
    _, op_token = identities.create_user('operator', 'operator', settings.clinic_id)
    _, other_token = identities.create_user('other-admin', 'admin', 'other')
    client = TestClient(app)  # no lifespan or provider calls
    path = '/staff/booking-settings/DOC-002'
    headers = {'Authorization': 'Bearer ' + token}
    body = {'base_revision': 0, 'policy': policy.model_dump(mode='json')}
    for method, url in [('GET', '/staff/booking-settings'), ('GET', path), ('POST', path)]:
        for auth, status in [(None, 401), (op_token, 403), (other_token, 404)]:
            response = client.request(method, url, headers={'Authorization': 'Bearer ' + auth} if auth else {}, json=body)
            assert response.status_code == status
    assert client.get('/staff/booking-settings', headers=headers).json()['kind'] == 'local'
    response = client.get(path, headers=headers)
    assert response.status_code == 200 and response.headers['cache-control'] == 'no-store'
    assert client.post(path, headers=headers, json=body).status_code == 200
    assert client.post(path, headers=headers, json=body).status_code == 409
    assert client.get('/staff/booking-settings/UNKNOWN', headers=headers).status_code == 404
    assert client.post(path, headers=headers, json={**body, 'secret': 'never-echo-this'}).status_code == 422
    assert 'never-echo-this' not in client.post(path, headers=headers, json={**body, 'policy': {'bad': 'never-echo-this'}}).text
    monkeypatch.setattr(settings, 'ehr_backend', 'fhir')
    assert client.get('/staff/booking-settings', headers=headers).json()['kind'] == 'unsupported'
    response = client.post(path, headers=headers, json=body)
    assert response.status_code == 409 and 'FHIR' in response.text
    identities.revoke(admin.id, settings.clinic_id)
    assert client.post(path, headers=headers, json=body).status_code == 401
    with closing(connect(db)) as conn:
        assert conn.execute('SELECT COUNT(*) FROM booking_policy_revisions').fetchone()[0] == 1


def test_shared_operator_does_not_grant_admin(setup, monkeypatch):
    monkeypatch.setattr(settings, 'staff_api_token', SecretStr('synthetic-shared-token'))
    response = TestClient(app).get('/staff/booking-settings', headers={'Authorization': 'Bearer synthetic-shared-token'})
    assert response.status_code == 403


def test_save_is_off_event_loop_and_storage_failure_is_safe(setup, monkeypatch):
    _, _, _, token, _, _, baseline = setup
    original = BookingPolicyStore.save
    async def exercise():
        loop = asyncio.get_running_loop()
        def guarded(self, *args, **kwargs):
            released = threading.Event()
            loop.call_soon_threadsafe(released.set)
            assert released.wait(2)
            return original(self, *args, **kwargs)
        monkeypatch.setattr(BookingPolicyStore, 'save', guarded)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
            response = await client.post('/staff/booking-settings/DOC-002', headers={'Authorization': 'Bearer ' + token},
                                         json={'base_revision': 0, 'policy': baseline.model_dump(mode='json')})
            assert response.status_code == 200
    asyncio.run(exercise())
    def unavailable(*args, **kwargs):
        raise sqlite3.OperationalError('private-source-connection')
    monkeypatch.setattr(BookingPolicyStore, 'save', unavailable)
    response = TestClient(app).post('/staff/booking-settings/DOC-002', headers={'Authorization': 'Bearer ' + token},
                                   json={'base_revision': 1, 'policy': baseline.model_dump(mode='json')})
    assert response.status_code == 503 and 'private-source-connection' not in response.text


def test_shorter_new_duration_still_blocks_actual_existing_occupancy(setup):
    _, _, _, _, _, ehr, baseline = setup
    save(setup, change(baseline, duration_minutes=60))
    old = ehr.book('PAT-1001', ehr.free_slots('DOC-002', START, END)[0], None)
    save(setup, change(baseline, duration_minutes=15, buffer_before_minutes=5, buffer_after_minutes=10), revision=1)
    assert times(ehr)[0] == '10:20'  # old service ends at 10:00, cleanup ends 10:10
    assert ehr.appointment(old.id) == old


def test_stale_location_offer_is_refused_and_source_locations_are_enforced(setup):
    _, _, admin, _, store, ehr, baseline = setup
    provider = store.view(admin, 'DOC-001')['provider']
    loc_a, loc_b = provider['locations'][:2]
    def at(location):
        return change(baseline, weekly_windows=[{'day': 'mon', 'start': '09:00', 'end': '12:00', 'location': location}])
    store.save(admin, provider['id'], SaveBookingPolicy(base_revision=0, policy=at(loc_a)))
    stale = ehr.free_slots(provider['id'], START, END)[0]
    store.save(admin, provider['id'], SaveBookingPolicy(base_revision=1, policy=at(loc_b)))
    assert all(s.location == loc_b for s in ehr.free_slots(provider['id'], START, END))
    with pytest.raises(SlotUnavailable):
        ehr.book('PAT-1001', stale, None)


def test_failed_reschedule_rolls_back_on_caller_supplied_connection(setup):
    db, _, _, _, _, _, baseline = setup
    save(setup)
    with closing(connect(db)) as conn:
        ehr = SqliteEhr(db, connection=conn)
        slots = ehr.free_slots('DOC-002', START, END)
        old = ehr.book('PAT-1001', slots[-1], None)
        save(setup, change(baseline, exceptions=[{'kind': 'closed', 'date': DAY.isoformat()}]), revision=1)
        with pytest.raises(SlotUnavailable):
            ehr.reschedule(old.id, slots[0])
        assert not conn.in_transaction
        assert ehr.appointment(old.id) == old


def test_agent_does_not_mistake_exceptional_open_and_closed_days_for_normal_weekly_hours(setup):
    from app.agent.orchestrator import SchedulingOrchestrator
    from app.agent.state import SessionState
    db, _, _, _, _, ehr, baseline = setup
    save(setup, change(baseline, exceptions=[
        {'kind': 'hours', 'date': '2030-01-06', 'windows': [
            {'start': '10:00', 'end': '12:00', 'location': baseline.weekly_windows[0].location}]},
        {'kind': 'closed', 'date': DAY.isoformat()},
    ]))
    state = SessionState.new('synthetic-exception-session')
    scheduler = SchedulingOrchestrator(state.scheduling, state.identity, state.conversation, db,
                                      clock=lambda: datetime(2030, 1, 1), ehr=ehr)
    opened = scheduler.availability('DOC-002', date(2030, 1, 6))
    assert opened['bookable_slots'] and opened['works_this_day'] is True
    closed = scheduler.availability('DOC-002', DAY)
    assert not closed['bookable_slots'] and closed['works_this_day'] is not True
