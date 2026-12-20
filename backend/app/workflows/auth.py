"""Per-person staff credentials and enrolled OIDC identities; roles are server-owned."""

from __future__ import annotations

import hashlib
import math
import secrets
from contextlib import closing
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

import jwt
from fastapi import HTTPException, Request

from app.api.rate_limit import buckets
from app.core.config import settings
from app.db.backend import Connection, INTEGRITY_ERRORS, begin_write, table_columns
from app.db.database import connect
from app.workflows.models import Actor, Role, WorkflowError

SCHEMA = """
CREATE TABLE IF NOT EXISTS workflow_staff (
 id TEXT NOT NULL, clinic_id TEXT NOT NULL, role TEXT NOT NULL,
 token_hash TEXT UNIQUE, oidc_issuer TEXT, oidc_subject TEXT,
 active INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL,
 PRIMARY KEY(clinic_id,id), UNIQUE(oidc_issuer,oidc_subject)
);
CREATE TABLE IF NOT EXISTS staff_identity_events (
 id INTEGER PRIMARY KEY AUTOINCREMENT, clinic_id TEXT NOT NULL, staff_id TEXT NOT NULL,
 action TEXT NOT NULL, created_at TEXT NOT NULL
);
"""
STAFF_ROLES = frozenset({'operator', 'nurse', 'clinician', 'admin', 'auditor'})


def _https(url: str) -> bool:
    try:
        parsed = urlsplit(url)
        return parsed.scheme == 'https' and bool(parsed.hostname) and not (parsed.username or parsed.password or parsed.fragment)
    except ValueError:
        return False


class StaffIdentityStore:
    def __init__(self, db_path: str | Path | None = None):
        self.db_path = db_path
        with closing(connect(db_path)) as conn, conn:
            conn.executescript(SCHEMA)
            begin_write(conn)
            if 'revision' not in table_columns(conn, 'workflow_staff'):
                conn.execute('ALTER TABLE workflow_staff ADD COLUMN revision INTEGER NOT NULL DEFAULT 1')
            if 'actor_id' not in table_columns(conn, 'staff_identity_events'):
                conn.execute('ALTER TABLE staff_identity_events ADD COLUMN actor_id TEXT')

    def create_user(self, user_id: str, role: Role, clinic_id: str = 'default', *,
                    issuer: str | None = None, subject: str | None = None) -> tuple[Actor, str | None]:
        with closing(connect(self.db_path)) as conn, conn:
            begin_write(conn)
            return self._create_user(conn, user_id, role, clinic_id, issuer=issuer, subject=subject)

    def _create_user(self, conn: Connection, user_id: str, role: Role, clinic_id: str, *,
                     issuer: str | None = None, subject: str | None = None,
                     actor_id: str | None = None) -> tuple[Actor, str | None]:
        user_id = user_id.strip()
        if (user_id == 'legacy-operator' or user_id.startswith('automation:') or role not in STAFF_ROLES
                or not user_id or len(user_id) > 200 or not clinic_id.strip() or len(clinic_id) > 200):
            raise WorkflowError('A valid staff identity, role, and clinic are required.', 422)
        if bool(issuer) != bool(subject):
            raise WorkflowError('OIDC enrollment requires both issuer and subject.', 422)
        if issuer and not _https(issuer):
            raise WorkflowError('OIDC issuer must be an HTTPS URL.', 422)
        token = None if issuer else 'staff_' + secrets.token_urlsafe(48)
        stamp = datetime.now(UTC).isoformat()
        if conn.execute('SELECT 1 FROM workflow_staff WHERE clinic_id=? AND id=?', (clinic_id, user_id)).fetchone():
            raise WorkflowError('That staff identity already exists.')
        try:
            conn.execute('INSERT INTO workflow_staff (id,clinic_id,role,token_hash,oidc_issuer,oidc_subject,created_at) '
                         'VALUES (?,?,?,?,?,?,?)', (user_id, clinic_id, role,
                         hashlib.sha256(token.encode()).hexdigest() if token else None, issuer, subject, stamp))
        except INTEGRITY_ERRORS:
            raise WorkflowError('This external identity is already enrolled.', 409) from None
        self._event(conn, clinic_id, user_id, 'created', actor_id)
        return Actor(id=user_id, clinic_id=clinic_id, role=role), token

    @staticmethod
    def _event(conn: Connection, clinic_id: str, user_id: str, action: str, actor_id: str | None) -> None:
        conn.execute('INSERT INTO staff_identity_events (clinic_id,staff_id,action,created_at,actor_id) VALUES (?,?,?,?,?)',
                     (clinic_id, user_id, action, datetime.now(UTC).isoformat(), actor_id))

    def revoke(self, user_id: str, clinic_id: str = 'default') -> None:
        with closing(connect(self.db_path)) as conn, conn:
            begin_write(conn)
            self._revoke(conn, user_id, clinic_id)

    def _revoke(self, conn: Connection, user_id: str, clinic_id: str, *, actor_id: str | None = None) -> None:
        changed = conn.execute('UPDATE workflow_staff SET active=0,revision=revision+1 WHERE clinic_id=? AND id=? AND active=1',
                               (clinic_id, user_id)).rowcount
        if not changed:
            raise WorkflowError('Active staff identity not found.', 404)
        self._event(conn, clinic_id, user_id, 'revoked', actor_id)

    def rotate_token(self, user_id: str, clinic_id: str = 'default') -> str:
        with closing(connect(self.db_path)) as conn, conn:
            begin_write(conn)
            return self._rotate_token(conn, user_id, clinic_id)

    def _rotate_token(self, conn: Connection, user_id: str, clinic_id: str, *, actor_id: str | None = None) -> str:
        token = 'staff_' + secrets.token_urlsafe(48)
        changed = conn.execute('UPDATE workflow_staff SET token_hash=?,revision=revision+1 WHERE clinic_id=? AND id=? '
                               'AND active=1 AND token_hash IS NOT NULL',
                               (hashlib.sha256(token.encode()).hexdigest(), clinic_id, user_id)).rowcount
        if not changed:
            raise WorkflowError('Active local-token staff identity not found.', 404)
        self._event(conn, clinic_id, user_id, 'token_rotated', actor_id)
        return token

    def authenticate(self, token: str) -> Actor | None:
        digest = hashlib.sha256(token.encode()).hexdigest()
        with closing(connect(self.db_path)) as conn:
            row = conn.execute('SELECT id,clinic_id,role FROM workflow_staff WHERE token_hash=? AND active=1',
                               (digest,)).fetchone()
        return Actor(**dict(row)) if row else None

    def enrolled(self, issuer: str, subject: str) -> Actor | None:
        with closing(connect(self.db_path)) as conn:
            row = conn.execute('SELECT id,clinic_id,role FROM workflow_staff '
                               'WHERE oidc_issuer=? AND oidc_subject=? AND active=1', (issuer, subject)).fetchone()
        return Actor(**dict(row)) if row else None

    def members(self, clinic_id: str) -> list[dict]:
        with closing(connect(self.db_path)) as conn:
            return [dict(row) for row in conn.execute('SELECT id,role FROM workflow_staff WHERE clinic_id=? AND active=1 '
                                                     'ORDER BY id', (clinic_id,))]


@lru_cache(maxsize=4)
def _jwks_client(url: str):
    return jwt.PyJWKClient(url, cache_keys=False, lifespan=300, timeout=5)


def _oidc(token: str, store: StaffIdentityStore) -> Actor | None:
    issuer = getattr(settings, 'staff_oidc_issuer', None)
    audience = getattr(settings, 'staff_oidc_audience', None)
    jwks_url = getattr(settings, 'staff_oidc_jwks_url', None)
    if not all((issuer, audience, jwks_url)):
        return None
    if not all(_https(url) for url in (issuer, jwks_url)):
        return None
    try:
        header = jwt.get_unverified_header(token)
        if header.get('alg') not in ('RS256', 'ES256'):
            return None
        key = _jwks_client(jwks_url).get_signing_key_from_jwt(token).key
        claims = jwt.decode(token, key, algorithms=['RS256', 'ES256'], issuer=issuer, audience=audience,
                            options={'require': ['exp', 'iss', 'sub', 'aud']})
        if not isinstance(claims.get('sub'), str):
            return None
    except (jwt.PyJWTError, ValueError, OSError):
        return None
    return store.enrolled(issuer, claims['sub'])  # Never grant authority from signed but unenrolled role claims.


def actor_from_token(token: str, db_path: str | Path | None = None) -> Actor | None:
    if not 1 <= len(token) <= 8192:
        return None
    legacy = settings.staff_api_token.get_secret_value() if settings.staff_api_token else ''
    if legacy and secrets.compare_digest(token.encode(), legacy.encode()):
        return Actor(id='legacy-operator', role='operator', clinic_id=getattr(settings, 'clinic_id', 'default'))
    store = StaffIdentityStore(db_path)
    return store.authenticate(token) or _oidc(token, store)


def staff_actor(request: Request) -> Actor:
    scheme, _, token = request.headers.get('authorization', '').partition(' ')
    actor = actor_from_token(token.strip()) if scheme.lower() == 'bearer' else None
    if actor is None:
        limit = settings.rate_limit_staff_per_minute
        host = request.client.host if request.client else 'unknown'
        if limit > 0 and (wait := buckets.take([f'staff-failed:ip:{host}'], limit)):
            seconds = max(1, math.ceil(wait))
            raise HTTPException(429, 'Too many failed staff authentication attempts.', headers={'Retry-After': str(seconds)})
        raise HTTPException(401, 'A valid staff identity is required.', headers={'WWW-Authenticate': 'Bearer'})
    return actor
