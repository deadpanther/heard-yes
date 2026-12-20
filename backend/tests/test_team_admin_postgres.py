"""Team contracts on a disposable Postgres schema, using the existing harness."""
import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier

import pytest

from app.db.database import connect
from app.workflows.auth import StaffIdentityStore
from app.workflows.models import WorkflowError
from app.workflows.team_admin import TeamAdminService
from tests.test_postgres import pg as pg

pytestmark = pytest.mark.skipif(not os.environ.get('TEST_POSTGRES_DSN'),
                                reason='Requires a disposable TEST_POSTGRES_DSN and TEST_POSTGRES_ADMIN_DSN')


def test_postgres_team_tokens_and_audit_survive_service_restart(pg):
    identities = StaffIdentityStore()
    admin, _ = identities.create_user('owner', 'admin')
    service = TeamAdminService()
    issued = service.enroll(admin, staff_id='desk', role='operator')
    old_actor = identities.authenticate(issued.issued_token)
    replacement = TeamAdminService().rotate_token(admin, staff_id='desk', revision=1)
    assert identities.authenticate(issued.issued_token) is None
    assert identities.authenticate(replacement.issued_token) == old_actor
    assert TeamAdminService().revoke(admin, staff_id='desk', revision=2).member.active is False
    assert identities.authenticate(replacement.issued_token) is None
    view = TeamAdminService().view(admin)
    assert [event.action for event in view.history[:3]] == ['revoked', 'token_rotated', 'created']
    assert all(event.actor_id == admin.id for event in view.history[:3])
    assert all(value not in view.model_dump_json() for value in [issued.issued_token, replacement.issued_token, 'token_hash', 'oidc_subject'])


@pytest.mark.parametrize('self_revoke', [False, True])
def test_postgres_serializes_admin_authority_and_last_admin_count(pg, self_revoke):
    identities = StaffIdentityStore()
    first, _ = identities.create_user('first', 'admin')
    second, _ = identities.create_user('second', 'admin')
    service = TeamAdminService()
    barrier = Barrier(2)
    def revoke(pair):
        actor, target = pair
        barrier.wait(timeout=5)
        try:
            service.revoke(actor, staff_id=target.id, revision=1)
            return 200
        except WorkflowError as error:
            return error.status_code
    pairs = [(first, first), (second, second)] if self_revoke else [(first, second), (second, first)]
    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(revoke, pairs)) == [200, 409 if self_revoke else 403]
    with closing(connect()) as conn:
        assert conn.execute("SELECT COUNT(*) FROM workflow_staff WHERE active=1 AND role='admin'").fetchone()[0] == 1
