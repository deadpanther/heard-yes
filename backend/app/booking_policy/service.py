"""Personal-admin scheduling settings with application auth and source-local policy storage."""
import json
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

from app.booking_policy.models import BookingPolicy, SaveBookingPolicy
from app.booking_policy.storage import latest
from app.core.clock import clinic_now
from app.core.config import Settings, settings
from app.db.backend import begin_write, is_postgres
from app.db.database import connect
from app.workflows.models import Actor, WorkflowError

UNSUPPORTED = 'Local booking settings are read-only for FHIR. Manage schedules in the authoritative EHR.'


class BookingPolicyStore:
    def __init__(self, app_db_path: str | Path | None = None, *, ehr_db_path: str | Path | None = None,
                 config: Settings = settings):
        self.app_db_path = app_db_path
        self.ehr_db_path = ehr_db_path or config.database_path
        self.config = config

    @property
    def timezone(self) -> str:
        return self.config.clinic_timezone or 'server-local'

    def _admin(self, actor: Actor, conn) -> None:
        if actor.clinic_id != self.config.clinic_id:
            raise WorkflowError('Not Found', 404)
        if actor.role != 'admin' or actor.id == 'legacy-operator' or actor.id.startswith('automation:'):
            raise WorkflowError('Booking settings require a personal admin identity.', 403)
        row = conn.execute('SELECT role,active FROM workflow_staff WHERE clinic_id=? AND id=?',
                           (actor.clinic_id, actor.id)).fetchone()
        if not row or not row['active'] or row['role'] != 'admin':
            raise WorkflowError('An active personal admin identity is required.', 403)

    def _supported(self) -> None:
        if self.config.ehr_backend != 'sqlite':
            raise WorkflowError(UNSUPPORTED, 409)

    @contextmanager
    def _source(self, auth_conn, *, writing: bool = False) -> Iterator[sqlite3.Connection]:
        # Reuse the application's SQLite transaction when both stores are the same file.
        # With PG app storage, the explicit path ALWAYS selects the local SQLite EHR.
        same_file = (not is_postgres(auth_conn) and
                     Path(self.app_db_path or self.config.database_path).resolve() == Path(self.ehr_db_path).resolve())
        if same_file:
            yield auth_conn
        else:
            with closing(connect(self.ehr_db_path, config=self.config)) as conn, conn:
                if writing:
                    begin_write(conn)
                yield conn

    def _bound_source(self, conn: sqlite3.Connection) -> None:
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='app_clinic'").fetchone():
            binding = conn.execute('SELECT clinic_id FROM app_clinic WHERE id=1').fetchone()
            if binding and binding['clinic_id'] != self.config.clinic_id:
                raise WorkflowError('Not Found', 404)
        if conn.execute('SELECT 1 FROM booking_policy_revisions WHERE clinic_id != ? LIMIT 1',
                        (self.config.clinic_id,)).fetchone():
            raise WorkflowError('Not Found', 404)

    def _provider(self, conn: sqlite3.Connection, provider_id: str) -> sqlite3.Row:
        row = conn.execute('SELECT * FROM doctors WHERE doc_id=?', (provider_id.upper(),)).fetchone()
        if row is None:
            raise WorkflowError('Provider not found.', 404)
        return row

    @staticmethod
    def _choice(row: sqlite3.Row) -> dict:
        return {'id': row['doc_id'], 'name': row['doc_name'], 'service': row['specialty'],
                'locations': json.loads(row['locations'])}

    def catalog(self, actor: Actor) -> dict:
        with closing(connect(self.app_db_path, config=self.config)) as auth_conn:
            self._admin(actor, auth_conn)
            if self.config.ehr_backend != 'sqlite':
                return {'kind': 'unsupported', 'source': 'fhir', 'message': UNSUPPORTED}
            with self._source(auth_conn) as conn:
                self._bound_source(conn)
                providers = [self._choice(row) for row in conn.execute('SELECT * FROM doctors ORDER BY doc_id')]
        return {'kind': 'local', 'source': 'sqlite', 'timezone': self.timezone, 'providers': providers}

    def _view(self, conn: sqlite3.Connection, provider: sqlite3.Row) -> dict:
        row = latest(conn, self.config.clinic_id, provider['doc_id'])
        policy = (BookingPolicy.model_validate_json(row['policy']) if row else BookingPolicy(
            timezone=self.timezone, duration_minutes=provider['slot_minutes'], buffer_before_minutes=0,
            buffer_after_minutes=0, weekly_windows=json.loads(provider['doctor_time']), exceptions=()))
        history = conn.execute('SELECT revision,saved_by,saved_at FROM booking_policy_revisions '
                               'WHERE clinic_id=? AND doc_id=? ORDER BY revision DESC LIMIT 8',
                               (self.config.clinic_id, provider['doc_id'])).fetchall()
        return {'provider': self._choice(provider), 'revision': row['revision'] if row else 0,
                'policy': policy.model_dump(mode='json'), 'runtime_timezone': self.timezone,
                'timezone_matches': policy.timezone == self.timezone,
                'updated_by': row['saved_by'] if row else None, 'updated_at': row['saved_at'] if row else None,
                'history': [dict(item) for item in history]}

    def view(self, actor: Actor, provider_id: str) -> dict:
        with closing(connect(self.app_db_path, config=self.config)) as auth_conn:
            self._admin(actor, auth_conn)
            self._supported()
            with self._source(auth_conn) as conn:
                self._bound_source(conn)
                return self._view_with_openings(conn, self._provider(conn, provider_id))

    def _view_with_openings(self, conn, provider: sqlite3.Row) -> dict:
        from app.ehr import EhrError
        from app.ehr.sqlite import SqliteEhr

        start = clinic_now(self.config)
        end = start + timedelta(days=7)
        view = self._view(conn, provider)
        if not view['timezone_matches']:
            return view
        try:
            slots = SqliteEhr(connection=conn, config=self.config).free_slots(provider['doc_id'], start, end)
        except EhrError:
            return view
        openings = [{'start': slot.start.isoformat(timespec='minutes'),
                     'duration_minutes': int((slot.end - slot.start).total_seconds() // 60),
                     'location': slot.location}
                    for slot in slots[:5]]
        return {**view, 'openings': openings}

    def save(self, actor: Actor, provider_id: str, body: SaveBookingPolicy) -> dict:
        with closing(connect(self.app_db_path, config=self.config)) as auth_conn, auth_conn:
            begin_write(auth_conn)  # membership cannot be revoked concurrently with this save
            self._admin(actor, auth_conn)
            self._supported()
            body = SaveBookingPolicy.model_validate(body.model_dump(mode='python'))
            if body.policy.timezone != self.timezone:
                raise WorkflowError('Booking timezone must match the runtime clinic timezone. Review the clock setting.', 422)
            with self._source(auth_conn, writing=True) as conn:
                self._bound_source(conn)
                provider = self._provider(conn, provider_id)
                allowed = set(json.loads(provider['locations']))
                windows = list(body.policy.weekly_windows)
                for rule in body.policy.exceptions:
                    if rule.kind == 'hours':
                        windows.extend(rule.windows)
                if any(w.location not in allowed for w in windows):
                    raise WorkflowError('Choose a source location assigned to this provider.', 422)
                row = latest(conn, self.config.clinic_id, provider['doc_id'])
                revision = row['revision'] if row else 0
                if revision != body.base_revision:
                    raise WorkflowError('Booking settings changed. Reload the latest revision before saving.', 409)
                conn.execute('INSERT INTO booking_policy_revisions '
                             '(clinic_id,doc_id,revision,policy,saved_by,saved_at) VALUES (?,?,?,?,?,?)',
                             (self.config.clinic_id, provider['doc_id'], revision + 1, body.policy.model_dump_json(),
                              actor.id, datetime.now(UTC).isoformat()))
                return self._view_with_openings(conn, provider)
