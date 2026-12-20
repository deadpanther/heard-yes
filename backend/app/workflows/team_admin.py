"""Personal-admin operations; serialize authority, target revision, writes and audit."""
from contextlib import closing
from pathlib import Path

from app.core.config import settings
from app.db.backend import Connection, begin_write
from app.db.database import connect
from app.schemas.team_admin import IdentityEvent, IssuedAccess, MemberChange, StaffRole, TeamMember, TeamView
from app.workflows.auth import STAFF_ROLES, StaffIdentityStore
from app.workflows.models import Actor, WorkflowError

HISTORY_LIMIT = 50
PERSONAL = "(token_hash IS NOT NULL OR (oidc_issuer IS NOT NULL AND oidc_subject IS NOT NULL))"
MEMBER_COLUMNS = ("id,role,active,revision,created_at, "
                  "CASE WHEN token_hash IS NOT NULL THEN 'local_token' ELSE 'oidc' END AS auth_method")
EVENT_COLUMNS = 'id,staff_id,actor_id,action,created_at'


class TeamAdminService:
    def __init__(self, db_path: str | Path | None = None, *, clinic_id: str | None = None):
        self.db_path = db_path
        self.clinic_id = clinic_id if clinic_id is not None else settings.clinic_id
        self.identities = StaffIdentityStore(db_path)

    def _admin(self, conn: Connection, actor: Actor) -> None:
        if actor.clinic_id != self.clinic_id:
            raise WorkflowError('Not Found', 404)
        if actor.role != 'admin' or actor.id == 'legacy-operator' or actor.id.startswith('automation:'):
            raise WorkflowError('Team administration requires an active personal admin identity.', 403)
        row = conn.execute("SELECT 1 FROM workflow_staff WHERE clinic_id=? AND id=? AND role='admin' "
                           f'AND active=1 AND {PERSONAL}', (self.clinic_id, actor.id)).fetchone()
        if row is None:
            raise WorkflowError('Team administration requires an active personal admin identity.', 403)

    def _member(self, conn: Connection, staff_id: str) -> TeamMember:
        row = conn.execute(f'SELECT {MEMBER_COLUMNS} FROM workflow_staff WHERE clinic_id=? AND id=?',
                           (self.clinic_id, staff_id)).fetchone()
        if row is None:
            raise WorkflowError('Staff identity not found.', 404)
        return TeamMember.model_validate(dict(row))

    def _target(self, conn: Connection, staff_id: str, revision: int) -> TeamMember:
        member = self._member(conn, staff_id)
        if member.revision != revision:
            raise WorkflowError('Staff access changed. Reload the team before trying again.', 409)
        if not member.active:
            raise WorkflowError('Active staff identity not found.', 404)
        return member

    def _change(self, conn: Connection, staff_id: str) -> MemberChange:
        event = conn.execute(f'SELECT {EVENT_COLUMNS} FROM staff_identity_events WHERE clinic_id=? AND staff_id=? '
                             'ORDER BY id DESC LIMIT 1', (self.clinic_id, staff_id)).fetchone()
        return MemberChange(member=self._member(conn, staff_id), event=IdentityEvent.model_validate(dict(event)))

    def view(self, actor: Actor) -> TeamView:
        with closing(connect(self.db_path)) as conn, conn:
            # Keep authority, membership and history in one consistent view on both backends.
            begin_write(conn)
            self._admin(conn, actor)
            members = [TeamMember.model_validate(dict(row)) for row in conn.execute(
                f'SELECT {MEMBER_COLUMNS} FROM workflow_staff WHERE clinic_id=? ORDER BY id', (self.clinic_id,))]
            history = [IdentityEvent.model_validate(dict(row)) for row in conn.execute(
                f'SELECT {EVENT_COLUMNS} FROM staff_identity_events WHERE clinic_id=? ORDER BY id DESC LIMIT ?',
                (self.clinic_id, HISTORY_LIMIT))]
        return TeamView(clinic_id=self.clinic_id, actor_id=actor.id, allowed_roles=sorted(STAFF_ROLES),
                        members=members, history=history, history_limit=HISTORY_LIMIT)

    def enroll(self, actor: Actor, *, staff_id: str, role: StaffRole) -> IssuedAccess:
        with closing(connect(self.db_path)) as conn, conn:
            begin_write(conn)
            self._admin(conn, actor)
            _, token = self.identities._create_user(conn, staff_id, role, self.clinic_id, actor_id=actor.id)
            change = self._change(conn, staff_id.strip())
            return IssuedAccess(member=change.member, event=change.event, issued_token=token)

    def revoke(self, actor: Actor, *, staff_id: str, revision: int) -> MemberChange:
        with closing(connect(self.db_path)) as conn, conn:
            begin_write(conn)
            self._admin(conn, actor)
            member = self._target(conn, staff_id, revision)
            if member.role == 'admin':
                count = conn.execute("SELECT COUNT(*) FROM workflow_staff WHERE clinic_id=? AND role='admin' "
                                     f'AND active=1 AND {PERSONAL}', (self.clinic_id,)).fetchone()[0]
                if count <= 1:
                    raise WorkflowError('The last active admin cannot be revoked. Enroll another admin first.', 409)
            self.identities._revoke(conn, staff_id, self.clinic_id, actor_id=actor.id)
            return self._change(conn, staff_id)

    def rotate_token(self, actor: Actor, *, staff_id: str, revision: int) -> IssuedAccess:
        with closing(connect(self.db_path)) as conn, conn:
            begin_write(conn)
            self._admin(conn, actor)
            member = self._target(conn, staff_id, revision)
            if member.auth_method != 'local_token':
                raise WorkflowError('Only a local personal credential can be rotated here.', 409)
            token = self.identities._rotate_token(conn, staff_id, self.clinic_id, actor_id=actor.id)
            change = self._change(conn, staff_id)
            return IssuedAccess(member=change.member, event=change.event, issued_token=token)
