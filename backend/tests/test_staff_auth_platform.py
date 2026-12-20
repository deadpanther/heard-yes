"""Personal staff identities and validated enrolled OIDC subjects, not caller-supplied roles."""

import hashlib
import time
from contextlib import closing
from types import SimpleNamespace

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from pydantic import SecretStr

from app.core.config import settings
from app.db.database import connect
from app.workflows import auth
from app.workflows.auth import StaffIdentityStore, actor_from_token
from app.workflows.models import WorkflowError


def test_personal_token_is_hashed_and_revocation_is_immediate(db, monkeypatch):
    monkeypatch.setattr(settings, 'staff_api_token', None)
    store = StaffIdentityStore(db)
    actor, token = store.create_user('reviewer', 'clinician', 'clinic-a')
    assert actor_from_token(token, db) == actor
    with closing(connect(db)) as conn:
        row = conn.execute('SELECT * FROM workflow_staff').fetchone()
        assert row['token_hash'] == hashlib.sha256(token.encode()).hexdigest()
        assert token not in '\n'.join(conn.iterdump())
    store.revoke('reviewer', 'clinic-a')
    assert actor_from_token(token, db) is None


def test_legacy_token_is_operator_only(db, monkeypatch):
    token = 'unit-legacy-' + 'x' * 48
    monkeypatch.setattr(settings, 'staff_api_token', SecretStr(token))
    monkeypatch.setattr(settings, 'clinic_id', 'clinic-a')
    actor = actor_from_token(token, db)
    assert actor.role == 'operator' and actor.clinic_id == 'clinic-a'


def test_caller_cannot_be_provisioned_as_staff(db):
    with pytest.raises(WorkflowError):
        StaffIdentityStore(db).create_user('caller', 'caller')


@pytest.fixture
def oidc(db, monkeypatch):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    monkeypatch.setattr(settings, 'staff_api_token', None)
    monkeypatch.setattr(settings, 'staff_oidc_issuer', 'https://identity.example.test')
    monkeypatch.setattr(settings, 'staff_oidc_audience', 'clinic-api')
    monkeypatch.setattr(settings, 'staff_oidc_jwks_url', 'https://identity.example.test/jwks')
    monkeypatch.setattr(auth, '_jwks_client', lambda url: SimpleNamespace(
        get_signing_key_from_jwt=lambda token: SimpleNamespace(key=key.public_key())))
    store = StaffIdentityStore(db)
    store.create_user('oidc-user', 'operator', 'clinic-a', issuer=settings.staff_oidc_issuer, subject='external-subject')

    def token(**updates):
        claims = {'iss': settings.staff_oidc_issuer, 'aud': 'clinic-api', 'sub': 'external-subject',
                  'exp': int(time.time()) + 60, 'role': 'clinician', 'clinic_id': 'wrong-clinic'}
        return jwt.encode({**claims, **updates}, key, algorithm='RS256')

    return store, token


def test_oidc_signature_and_enrollment_are_both_required(db, oidc):
    store, token = oidc
    actor = actor_from_token(token(), db)
    assert actor.id == 'oidc-user' and actor.role == 'operator' and actor.clinic_id == 'clinic-a'
    assert actor_from_token(token(sub='not-enrolled'), db) is None
    store.revoke('oidc-user', 'clinic-a')
    assert actor_from_token(token(), db) is None


@pytest.mark.parametrize('claims', [{'aud': 'wrong-client'}, {'iss': 'https://wrong.example.test'},
                                   {'exp': 1}, {'sub': None}])
def test_bad_oidc_claims_are_rejected(db, oidc, claims):
    _, token = oidc
    assert actor_from_token(token(**claims), db) is None


def test_unsigned_or_forged_oidc_token_cannot_assign_roles(db, oidc):
    _, token = oidc
    unsigned = jwt.encode({'iss': settings.staff_oidc_issuer, 'sub': 'external-subject', 'aud': 'clinic-api',
                           'role': 'admin', 'exp': int(time.time()) + 60}, key='', algorithm='none')
    assert actor_from_token(unsigned, db) is None
    wrong = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    forged = jwt.encode({'iss': settings.staff_oidc_issuer, 'sub': 'external-subject', 'aud': 'clinic-api',
                         'exp': int(time.time()) + 60}, wrong, algorithm='RS256')
    assert actor_from_token(forged, db) is None


def test_rotation_invalidates_the_previous_token_without_changing_role(db, monkeypatch):
    monkeypatch.setattr(settings, 'staff_api_token', None)
    store = StaffIdentityStore(db)
    actor, old = store.create_user('reviewer', 'nurse', 'clinic-a')
    new = store.rotate_token('reviewer', 'clinic-a')
    assert new != old and actor_from_token(old, db) is None
    assert actor_from_token(new, db) == actor
    store.revoke('reviewer', 'clinic-a')
    with pytest.raises(WorkflowError):
        store.rotate_token('reviewer', 'clinic-a')


def test_malformed_oidc_url_is_rejected_without_a_network_lookup(db, monkeypatch):
    monkeypatch.setattr(settings, 'staff_oidc_issuer', 'https://[')
    monkeypatch.setattr(settings, 'staff_oidc_audience', 'clinic-api')
    monkeypatch.setattr(settings, 'staff_oidc_jwks_url', 'https://identity.example.test/jwks')
    monkeypatch.setattr(auth, '_jwks_client', lambda url: pytest.fail('Malformed configuration must not fetch keys'))
    assert actor_from_token('not-a-credential', db) is None
