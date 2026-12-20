"""Owner access management uses disposable identities and never calls a provider."""
import hashlib
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.core.config import settings
from app.db.database import connect
from app.main import app
from app.workflows.auth import StaffIdentityStore, actor_from_token
from app.workflows.models import Actor, WorkflowError
from app.workflows.team_admin import TeamAdminService


@pytest.fixture
def team(db, monkeypatch):
    monkeypatch.setattr(settings, 'database_path', str(db))
    monkeypatch.setattr(settings, 'clinic_id', 'business-a')
    monkeypatch.setattr(settings, 'staff_api_token', None)
    monkeypatch.setattr(settings, 'staff_oidc_issuer', None)
    identities = StaffIdentityStore(db)
    admin, token = identities.create_user('owner', 'admin', 'business-a')
    return TeamAdminService(db, clinic_id='business-a'), identities, admin, token


def test_enroll_rotate_revoke_affect_actual_auth_and_audit(team, db):
    service, _, admin, _ = team
    added = service.enroll(admin, staff_id='desk-alex', role='operator')
    assert added.member.active and added.member.revision == 1
    assert added.event.actor_id == admin.id and added.event.action == 'created'
    actor = actor_from_token(added.issued_token, db)
    assert actor.id == 'desk-alex' and actor.role == 'operator' and actor.clinic_id == 'business-a'
    rotated = service.rotate_token(admin, staff_id=actor.id, revision=1)
    assert rotated.member.revision == 2 and rotated.issued_token != added.issued_token
    assert actor_from_token(added.issued_token, db) is None
    assert actor_from_token(rotated.issued_token, db) == actor
    revoked = service.revoke(admin, staff_id=actor.id, revision=2)
    assert revoked.member.active is False and revoked.member.revision == 3
    assert actor_from_token(rotated.issued_token, db) is None
    snapshot = service.view(admin).model_dump()
    assert [event['action'] for event in snapshot['history'][:3]] == ['revoked', 'token_rotated', 'created']
    encoded = json.dumps(snapshot)
    for secret in [added.issued_token, rotated.issued_token, hashlib.sha256(rotated.issued_token.encode()).hexdigest()]:
        assert secret not in encoded
    with closing(connect(db)) as conn:
        persisted = '\n'.join(conn.iterdump())
        assert added.issued_token not in persisted and rotated.issued_token not in persisted


def test_snapshot_projects_safe_fields_and_business_only(team):
    service, identities, admin, _ = team
    identities.create_user('other-owner', 'admin', 'business-b')
    identities.create_user('sso-staff', 'nurse', 'business-a', issuer='https://identity.example.test', subject='PRIVATE-SUBJECT')
    identities.revoke('sso-staff', 'business-a')
    view = service.view(admin)
    assert {member.id for member in view.members} == {'owner', 'sso-staff'}
    assert next(m for m in view.members if m.id == 'sso-staff').auth_method == 'oidc'
    assert view.actor_id == admin.id and view.clinic_id == 'business-a'
    text = view.model_dump_json()
    assert all(forbidden not in text for forbidden in ['token_hash', 'oidc_subject', 'oidc_issuer', 'PRIVATE-SUBJECT', 'https://', 'other-owner'])


@pytest.mark.parametrize('operation', ['view', 'enroll', 'revoke', 'rotate_token'])
def test_service_rechecks_personal_active_admin_and_scope(team, operation):
    service, identities, admin, _ = team
    operator, _ = identities.create_user('desk', 'operator', 'business-a')
    other, _ = identities.create_user('other', 'admin', 'business-b')
    actors = [operator, other, Actor(id='legacy-operator', role='admin', clinic_id='business-a'),
              Actor(id=operator.id, role='admin', clinic_id='business-a'),
              Actor(id='missing', role='admin', clinic_id='business-a'),
              admin.model_copy(update={'clinic_id': 'business-b'})]
    identities.revoke(admin.id, 'business-a')
    actors.append(admin)
    for actor in actors:
        with pytest.raises(WorkflowError) as error:
            if operation == 'view':
                service.view(actor)
            elif operation == 'enroll':
                service.enroll(actor, staff_id='new-person', role='operator')
            else:
                getattr(service, operation)(actor, staff_id='desk', revision=1)
        assert error.value.status_code in {403, 404}


def test_last_admin_stale_revision_inactive_and_wrong_business_refusals(team):
    service, identities, admin, _ = team
    with pytest.raises(WorkflowError, match='last active admin'):
        service.revoke(admin, staff_id=admin.id, revision=1)
    added = service.enroll(admin, staff_id='desk', role='operator')
    service.rotate_token(admin, staff_id=added.member.id, revision=1)
    for operation in [service.rotate_token, service.revoke]:
        with pytest.raises(WorkflowError) as error:
            operation(admin, staff_id='desk', revision=1)
        assert error.value.status_code == 409
    identities.create_user('foreign', 'admin', 'business-b')
    identities.create_user('sso', 'admin', 'business-a', issuer='https://id.example.test', subject='secret-subject')
    with pytest.raises(WorkflowError) as error:
        service.rotate_token(admin, staff_id='sso', revision=1)
    assert error.value.status_code == 409 and 'secret-subject' not in str(error.value)
    for operation in [service.rotate_token, service.revoke]:
        with pytest.raises(WorkflowError) as error:
            operation(admin, staff_id='foreign', revision=1)
        assert error.value.status_code == 404
    service.revoke(admin, staff_id='desk', revision=2)
    with pytest.raises(WorkflowError):
        service.rotate_token(admin, staff_id='desk', revision=3)


def test_two_admins_cannot_concurrently_revoke_each_other(team, db):
    service, identities, first, _ = team
    second, _ = identities.create_user('second', 'admin', 'business-a')
    barrier = Barrier(2)
    def remove(pair):
        actor, target = pair
        barrier.wait(timeout=5)
        try:
            service.revoke(actor, staff_id=target.id, revision=1)
            return 200
        except WorkflowError as error:
            return error.status_code
    with ThreadPoolExecutor(2) as pool:
        outcomes = list(pool.map(remove, [(first, second), (second, first)]))
    assert sorted(outcomes) == [200, 403]
    with closing(connect(db)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM workflow_staff WHERE role='admin' AND active=1 AND clinic_id='business-a'").fetchone()[0] == 1


def test_competing_self_revocations_leave_one_admin(team, db):
    service, identities, first, _ = team
    second, _ = identities.create_user('second', 'admin', 'business-a')
    barrier = Barrier(2)
    def remove(actor):
        barrier.wait(timeout=5)
        try:
            service.revoke(actor, staff_id=actor.id, revision=1)
            return 200
        except WorkflowError as error:
            return error.status_code
    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(remove, [first, second])) == [200, 409]
    with closing(connect(db)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM workflow_staff WHERE role='admin' AND active=1").fetchone()[0] == 1


def test_failed_audit_rolls_back_membership_and_credential(team, db):
    service, identities, admin, token = team
    with closing(connect(db)) as conn, conn:
        conn.execute("CREATE TRIGGER no_identity_event BEFORE INSERT ON staff_identity_events BEGIN SELECT RAISE(ABORT,'synthetic failure'); END")
    with pytest.raises(sqlite3.IntegrityError):
        service.enroll(admin, staff_id='rolled-back', role='operator')
    with pytest.raises(sqlite3.IntegrityError):
        service.rotate_token(admin, staff_id=admin.id, revision=1)
    assert identities.authenticate(token) == admin
    assert [member.id for member in service.view(admin).members] == ['owner']


def test_routes_enforce_bearer_and_mutations_without_leaking_inputs(team, monkeypatch, caplog):
    _, identities, admin, token = team
    client = TestClient(app)
    headers = {'Authorization': 'Bearer ' + token}
    assert client.get('/staff/team').status_code == 401
    monkeypatch.setattr(settings, 'staff_api_token', SecretStr('synthetic-shared-token'))
    assert client.get('/staff/team', headers={'Authorization': 'Bearer synthetic-shared-token'}).status_code == 403
    other, wrong_token = identities.create_user('foreign', 'admin', 'business-b')
    assert client.get('/staff/team', headers={'Authorization': 'Bearer '+wrong_token}).status_code == 404
    with caplog.at_level('INFO', logger='app.request'):
        read = client.get('/staff/team', headers=headers)
        assert read.status_code == 200 and read.headers['cache-control'] == 'no-store'
        for body in [{'staff_id': 'alex', 'role': 'caller'}, {'staff_id': 'alex', 'role': 'operator', 'actor_id': admin.id},
                     {'staff_id': 'alex', 'role': 'operator', 'clinic_id': other.clinic_id},
                     {'staff_id': 'SECRET-INPUT', 'role': 'SECRET-ROLE'}, {'staff_id': 'automation:agent', 'role': 'admin'}]:
            rejected = client.post('/staff/team/members', json=body, headers=headers)
            assert rejected.status_code == 422
            assert 'SECRET-' not in rejected.text and 'input' not in rejected.text
        assert client.post('/staff/team/members', content='{"broken":', headers=headers).status_code == 422
        created = client.post('/staff/team/members', json={'staff_id': 'alex', 'role': 'operator'}, headers=headers)
        assert created.status_code == 201
        issued = created.json()['issued_token']
        assert client.post('/staff/team/members', json={'staff_id': 'alex', 'role': 'admin'}, headers=headers).status_code == 409
        rotated = client.post('/staff/team/rotate-token', json={'staff_id': 'alex', 'revision': 1}, headers=headers)
        assert rotated.status_code == 200 and rotated.headers['cache-control'] == 'no-store'
        stale = client.post('/staff/team/revoke', json={'staff_id': 'alex', 'revision': 1}, headers=headers)
        assert stale.status_code == 409
        revoked = client.post('/staff/team/revoke', json={'staff_id': 'alex', 'revision': 2}, headers=headers)
        assert revoked.status_code == 200 and 'issued_token' not in revoked.json()
        history = client.get('/staff/team', headers=headers)
        assert issued not in history.text and rotated.json()['issued_token'] not in history.text
    assert token not in caplog.text and issued not in caplog.text and 'SECRET-' not in caplog.text
    identities.revoke(admin.id, 'business-a')
    assert client.post('/staff/team/members', json={'staff_id': 'forbidden', 'role': 'admin'}, headers=headers).status_code == 401


def test_routes_sanitize_database_failure_and_strict_revision(team, monkeypatch):
    _, _, _, token = team
    client = TestClient(app)
    headers = {'Authorization': 'Bearer '+token}
    for revision in [True, '1', 0, -1, 1.5]:
        response = client.post('/staff/team/revoke', json={'staff_id': 'owner', 'revision': revision}, headers=headers)
        assert response.status_code == 422
    def unavailable(*args, **kwargs):
        raise sqlite3.OperationalError('PRIVATE-CONNECTION-CREDENTIAL')
    monkeypatch.setattr(TeamAdminService, 'view', unavailable)
    response = client.get('/staff/team', headers=headers)
    assert response.status_code == 503 and 'PRIVATE-' not in response.text


def test_existing_store_migrates_idempotently_without_losing_cli_recovery(tmp_path):
    from app.workflows.auth import SCHEMA
    path = tmp_path / 'old-identities.db'
    token = 'staff_' + 'm' * 64
    with closing(connect(path)) as conn, conn:
        conn.executescript(SCHEMA)
        conn.execute('INSERT INTO workflow_staff (id,clinic_id,role,token_hash,created_at) VALUES (?,?,?,?,?)',
                     ('owner', 'business-a', 'admin', hashlib.sha256(token.encode()).hexdigest(), '2026-11-13T12:00:00Z'))
        conn.execute('INSERT INTO staff_identity_events (clinic_id,staff_id,action,created_at) VALUES (?,?,?,?)',
                     ('business-a', 'owner', 'created', '2026-11-13T12:00:00Z'))
    identities = StaffIdentityStore(path)
    service = TeamAdminService(path, clinic_id='business-a')
    admin = identities.authenticate(token)
    view = service.view(admin)
    assert view.members[0].revision == 1 and view.history[0].actor_id is None
    # The privileged local recovery path can still rotate or enroll without an admin token.
    replacement = identities.rotate_token(admin.id, 'business-a')
    assert identities.authenticate(token) is None and identities.authenticate(replacement) == admin
    with pytest.raises(WorkflowError) as error:
        service.revoke(admin, staff_id=admin.id, revision=1)
    assert error.value.status_code == 409
    identities.create_user('recovery-admin', 'admin', 'business-a')
    assert service.revoke(admin, staff_id=admin.id, revision=2).member.active is False


def test_self_rotation_retains_role_and_history_is_bounded(team, db):
    service, identities, admin, token = team
    result = service.rotate_token(admin, staff_id=admin.id, revision=1)
    assert identities.authenticate(token) is None
    assert identities.authenticate(result.issued_token) == admin
    for index in range(55):
        identities.create_user(f'member-{index}', 'auditor', 'business-a')
    view = service.view(admin)
    assert len(view.history) == view.history_limit == 50
    assert len(view.members) == 56
    assert [event.id for event in view.history] == sorted((event.id for event in view.history), reverse=True)
    with closing(connect(db)) as conn:
        assert conn.execute('SELECT actor_id FROM staff_identity_events WHERE action=?', ('token_rotated',)).fetchone()[0] == admin.id


def test_concurrent_rotation_cannot_silently_replace_a_just_issued_token(team, db):
    service, _, admin, _ = team
    barrier = Barrier(2)
    def rotate(_):
        barrier.wait(timeout=5)
        try:
            return service.rotate_token(admin, staff_id=admin.id, revision=1).issued_token
        except WorkflowError as error:
            assert error.status_code == 409
            return None
    with ThreadPoolExecutor(2) as pool:
        tokens = [token for token in pool.map(rotate, range(2)) if token]
    assert len(tokens) == 1 and actor_from_token(tokens[0], db) == admin


def test_personal_oidc_admin_can_manage_local_staff_without_subject_disclosure(team):
    service, identities, _, _ = team
    admin, token = identities.create_user('sso-admin', 'admin', 'business-a', issuer='https://id.example.test', subject='PRIVATE-ADMIN-SUBJECT')
    assert token is None
    actor = identities.enrolled('https://id.example.test', 'PRIVATE-ADMIN-SUBJECT')
    result = service.enroll(actor, staff_id='local-staff', role='nurse')
    assert result.event.actor_id == admin.id and result.member.role == 'nurse'
    assert 'PRIVATE-ADMIN-SUBJECT' not in service.view(actor).model_dump_json()
    identities.revoke(admin.id, 'business-a')
    with pytest.raises(WorkflowError):
        service.enroll(actor, staff_id='blocked', role='operator')
