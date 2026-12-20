"""App database and the optional SQLite mock EHR. Times are naive local clinic time, ISO 8601 ("YYYY-MM-DDTHH:MM")."""

import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path

from app.booking_policy.storage import SCHEMA as BOOKING_POLICY_SCHEMA
from app.core.config import Settings, settings
from app.db.seed import insert_doctors, seed
from app.profiles import active as active_profile
from app.db.backend import Connection, PostgresConnection, DB_ERRORS, application_postgres, begin_write, is_postgres, table_columns

LOCAL_EHR_SCHEMA = """
CREATE TABLE IF NOT EXISTS doctors (
    id                     INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id                 TEXT NOT NULL UNIQUE,
    doc_name               TEXT NOT NULL,
    credentials            TEXT NOT NULL,
    specialty              TEXT NOT NULL,
    npi                    TEXT NOT NULL UNIQUE,
    phone                  TEXT,
    email                  TEXT,
    languages              TEXT NOT NULL,  -- JSON list
    locations              TEXT NOT NULL,  -- JSON list of location names
    doctor_time            TEXT NOT NULL,  -- JSON list of {day, start, end, location}
    slot_minutes           INTEGER NOT NULL CHECK (slot_minutes > 0),
    accepting_new_patients INTEGER NOT NULL DEFAULT 1,
    accepted_insurance     TEXT NOT NULL DEFAULT '[]',  -- JSON list of plan names
    bio                    TEXT
);

CREATE TABLE IF NOT EXISTS patients (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id          TEXT NOT NULL UNIQUE,
    first_name          TEXT NOT NULL,
    last_name           TEXT NOT NULL,
    dob                 TEXT NOT NULL,
    phone               TEXT NOT NULL,
    email               TEXT,
    insurance_provider  TEXT,
    insurance_member_id TEXT
);

CREATE TABLE IF NOT EXISTS appointments (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    app_id     TEXT NOT NULL UNIQUE,
    patient_id TEXT NOT NULL REFERENCES patients(patient_id),
    doc_id     TEXT NOT NULL REFERENCES doctors(doc_id),
    start_time TEXT NOT NULL,
    end_time   TEXT NOT NULL,
    location   TEXT NOT NULL,
    reason     TEXT,
    status     TEXT NOT NULL CHECK (status IN ('scheduled', 'completed', 'cancelled', 'no_show')),
    created_at TEXT NOT NULL
);

-- A doctor can't hold two live appointments at the same start time.
CREATE UNIQUE INDEX IF NOT EXISTS uq_appointments_doc_slot
    ON appointments(doc_id, start_time) WHERE status != 'cancelled';
CREATE INDEX IF NOT EXISTS idx_appointments_patient ON appointments(patient_id);
CREATE INDEX IF NOT EXISTS idx_appointments_doc_end
    ON appointments(doc_id, end_time) WHERE status != 'cancelled';

"""

APP_SCHEMA = """
CREATE TABLE IF NOT EXISTS model_provider_outcomes (
    id TEXT PRIMARY KEY,
    clinic_id TEXT NOT NULL,
    provider TEXT NOT NULL,
    model_fingerprint TEXT NOT NULL,
    operation TEXT NOT NULL,
    outcome TEXT NOT NULL,
    observed_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_provider_outcomes_recent
ON model_provider_outcomes (clinic_id, observed_at, id);

CREATE TABLE IF NOT EXISTS agent_config_revisions (
    clinic_id TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK (revision > 0),
    config TEXT NOT NULL,
    saved_by TEXT NOT NULL,
    saved_at TEXT NOT NULL,
    PRIMARY KEY(clinic_id, revision)
);
CREATE TABLE IF NOT EXISTS runtime_owner (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    owner TEXT NOT NULL,
    started_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS rate_limit_buckets (
    key_hash TEXT PRIMARY KEY,
    tokens DOUBLE PRECISION NOT NULL,
    updated_at DOUBLE PRECISION NOT NULL,
    per_minute INTEGER NOT NULL CHECK (per_minute > 0)
);
CREATE INDEX IF NOT EXISTS idx_rate_limit_expiry ON rate_limit_buckets(updated_at);
-- Short-lived reservation of a slot while the caller confirms. Counts as busy for other
-- sessions until expires_at; confirmed holds become appointments and are deleted.
CREATE TABLE IF NOT EXISTS slot_holds (
    hold_id    TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    doc_id     TEXT NOT NULL,
    start_time TEXT NOT NULL,
    end_time   TEXT NOT NULL,
    location   TEXT NOT NULL,
    expires_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_slot_holds_doc_slot ON slot_holds(doc_id, start_time);

-- Short-term memory (app.agent.persistence): typed session state, written through every turn.
-- `state` is SessionState as JSON minus the transcript (session_turns) and patient memory.
CREATE TABLE IF NOT EXISTS sessions (
    session_id TEXT PRIMARY KEY,
    state      TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS session_turns (  -- append-only transcript
    session_id TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
    seq        INTEGER NOT NULL,
    speaker    TEXT NOT NULL,
    text       TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (session_id, seq)
);

-- Long-term memory (app.agent.memory): curated, per verified patient. Values are canonical
-- (clinic locations, languages and doctor IDs from the EHR, weekday codes, time-of-day words).
CREATE TABLE IF NOT EXISTS patient_preferences (
    patient_id     TEXT NOT NULL,
    key            TEXT NOT NULL CHECK (key IN ('preferred_location', 'language', 'preferred_days',
                                                'preferred_time_of_day', 'preferred_doctor')),
    value          TEXT NOT NULL,
    source_session TEXT NOT NULL,
    updated_at     TEXT NOT NULL,
    PRIMARY KEY (patient_id, key)  -- latest wins
);
-- Links a session (and so its turns) to each patient verified in it, with a code-written outcome.
CREATE TABLE IF NOT EXISTS patient_interactions (
    session_id TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
    patient_id TEXT NOT NULL,
    outcome    TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (session_id, patient_id)
);
CREATE INDEX IF NOT EXISTS idx_patient_interactions_patient ON patient_interactions(patient_id, updated_at);

-- Human escalation tickets (app.agent.escalation). ESC-0001 is id 1: AUTOINCREMENT never reuses an
-- id, so numbering survives restarts. No FK to sessions: ad-hoc (unsaved) sessions escalate too.
CREATE TABLE IF NOT EXISTS escalation_tickets (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id          TEXT NOT NULL,
    reason              TEXT NOT NULL,
    urgency             TEXT NOT NULL,
    callback_eta        TEXT NOT NULL,
    caller              TEXT NOT NULL,  -- JSON: caller details collected so far
    verified_patient_id TEXT,
    requested_action    TEXT,
    created_at          TEXT NOT NULL,
    status              TEXT NOT NULL DEFAULT 'open',  -- 'open' or 'resolved' (staff queue)
    resolved_at         TEXT
);
"""

LOCAL_EHR_SCHEMA += BOOKING_POLICY_SCHEMA
SCHEMA = LOCAL_EHR_SCHEMA + APP_SCHEMA


def connect(path: str | Path | None = None, *, config: Settings = settings) -> Connection:
    if application_postgres(path, config):
        return PostgresConnection(config.database_url.get_secret_value())
    candidate = str(path or config.database_path)
    if candidate.lower().startswith(('postgres:', 'postgresql:')):
        raise ValueError('Use the private DATABASE_URL setting for Postgres; DATABASE_PATH and explicit paths select SQLite files.')
    db_path = Path(candidate)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def require_empty_sqlite_app_store(path: str | Path) -> None:
    """A new Postgres store must not silently abandon SQLite consent, identity or workflow records."""
    source = Path(path)
    if not source.exists():
        return
    ehr_tables = {'doctors', 'patients', 'appointments', 'clinical_resources', 'clinical_resource_coverage',
                  'ehr_source', 'app_clinic', 'booking_policy_revisions'}
    with closing(sqlite3.connect(source.resolve().as_uri()+'?mode=ro', uri=True, timeout=2)) as conn:
        tables = [row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        for table in tables:
            if table not in ehr_tables:
                quoted = '"' + table.replace('"', '""') + '"'
                if conn.execute(f'SELECT 1 FROM {quoted} LIMIT 1').fetchone():
                    raise RuntimeError('Existing SQLite application records require a reviewed data migration before DATABASE_URL can be enabled. '
                                       'Preserve the original database and use a separate local EHR file after migration.')


_ADDED_DOCTOR_COLUMNS = {
    "accepted_insurance": "TEXT NOT NULL DEFAULT '[]'",
    "bio": "TEXT",
}


_ADDED_TICKET_COLUMNS = {"status": "TEXT NOT NULL DEFAULT 'open'", "resolved_at": "TEXT",
                         "acknowledged_at": "TEXT", "acknowledged_by": "TEXT",
                         "revision": "INTEGER NOT NULL DEFAULT 1", "assigned_to": "TEXT",
                         "assigned_at": "TEXT", "assigned_by": "TEXT"}


def _migrate_callbacks(conn: Connection) -> None:
    """Portable callback indexes and audit metadata, after legacy columns have been added."""
    if 'details' not in table_columns(conn, 'staff_queue_events'):
        conn.execute("ALTER TABLE staff_queue_events ADD COLUMN details TEXT NOT NULL DEFAULT '{}'")
    order = ("(CASE status WHEN 'open' THEN 0 ELSE 1 END), "
             "(CASE urgency WHEN 'emergency' THEN 0 WHEN 'urgent' THEN 1 ELSE 2 END), created_at, id")
    conn.execute(f'CREATE INDEX IF NOT EXISTS idx_callback_order ON escalation_tickets ({order})')
    conn.execute(f'CREATE INDEX IF NOT EXISTS idx_callback_status_order ON escalation_tickets (status, {order})')
    conn.execute(f'CREATE INDEX IF NOT EXISTS idx_callback_priority_order ON escalation_tickets (status, urgency, {order})')


def _migrate(conn: sqlite3.Connection, seed_mock: bool) -> None:
    """Bring a DB created by an older version up to date without losing appointments."""
    existing = {r["name"] for r in conn.execute("PRAGMA table_info(doctors)")}
    missing = [c for c in _ADDED_DOCTOR_COLUMNS if c not in existing]
    for column in missing:
        conn.execute(f"ALTER TABLE doctors ADD COLUMN {column} {_ADDED_DOCTOR_COLUMNS[column]}")
    if missing:
        conn.executemany(
            "UPDATE doctors SET accepted_insurance = ?, bio = ? WHERE doc_id = ?",
            [(json.dumps(d["accepted_insurance"]), d["bio"], d["doc_id"]) for d in active_profile().providers],
        )
    if seed_mock:
        insert_doctors(conn, ignore_existing=True)  # doctors added to the seed later
    tickets = {r["name"] for r in conn.execute("PRAGMA table_info(escalation_tickets)")}
    for column, declaration in _ADDED_TICKET_COLUMNS.items():
        if column not in tickets:  # existing tickets become open
            conn.execute(f"ALTER TABLE escalation_tickets ADD COLUMN {column} {declaration}")
    conn.execute('CREATE TABLE IF NOT EXISTS staff_queue_events (id INTEGER PRIMARY KEY AUTOINCREMENT, '
                 'clinic_id TEXT NOT NULL, actor_id TEXT NOT NULL, ticket_id TEXT, action TEXT NOT NULL, created_at TEXT NOT NULL)')
    _migrate_callbacks(conn)
    _migrate_ehr_references(conn)


def _migrate_ehr_references(conn: sqlite3.Connection) -> None:
    """App data stores opaque EHR IDs; they need not exist in the mock tables. Preserve rows
    and session foreign keys when upgrading the original SQLite-only schema."""
    for table in ("slot_holds", "patient_preferences", "patient_interactions"):
        if not any(r["table"] in ("doctors", "patients") for r in conn.execute(f"PRAGMA foreign_key_list({table})")):
            continue
        definition = re.search(rf"CREATE TABLE IF NOT EXISTS {table} \(.*?\n\);", SCHEMA, re.S).group()
        conn.execute(definition.replace(f"EXISTS {table}", f"EXISTS {table}_upgrade"))
        columns = ", ".join(r["name"] for r in conn.execute(f"PRAGMA table_info({table})"))
        conn.execute(f"INSERT INTO {table}_upgrade ({columns}) SELECT {columns} FROM {table}")
        conn.execute(f"DROP TABLE {table}")
        conn.execute(f"ALTER TABLE {table}_upgrade RENAME TO {table}")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_slot_holds_doc_slot ON slot_holds(doc_id, start_time)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_patient_interactions_patient "
                 "ON patient_interactions(patient_id, updated_at)")


def bind_ehr_source(source: str, path: str | Path | None = None) -> None:
    """A database belongs to one EHR source. Never reinterpret saved verification or memory
    after switching a backend/server. Use a separate DATABASE_PATH for another EHR."""
    with closing(connect(path)) as conn, conn:
        begin_write(conn)
        conn.execute("CREATE TABLE IF NOT EXISTS ehr_source (id INTEGER PRIMARY KEY CHECK (id = 1), source TEXT NOT NULL)")
        row = conn.execute("SELECT source FROM ehr_source WHERE id = 1").fetchone()
        if row and row["source"] != source:
            raise RuntimeError("DATABASE_PATH belongs to another EHR source. Choose a separate database for this EHR.")
        if row is None:
            has_app_data = any(conn.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone() for table in
                               ("sessions", "slot_holds", "patient_preferences", "patient_interactions", "escalation_tickets"))
            if not is_postgres(conn) and source.startswith("sqlite|") and conn.execute("SELECT 1 FROM doctors LIMIT 1").fetchone():
                raise RuntimeError("This DATABASE_PATH already holds another business's mock directory. "
                                   "Choose a separate database for this business profile.")
            if source != "sqlite" and has_app_data:
                raise RuntimeError("This DATABASE_PATH contains unbound app data from the mock EHR. "
                                   "Choose a separate database for FHIR.")
            conn.execute("INSERT INTO ehr_source (id, source) VALUES (1, ?) ON CONFLICT(id) DO NOTHING", (source,))


def write_error(path: str | Path | None = None) -> str | None:
    """None if the existing DB file takes a real write (a table created and rolled back), else why
    not. A lock alone isn't enough: SQLite opens a write-protected file read-only and still locks it."""
    if application_postgres(path):
        try:
            with closing(connect()) as conn:
                begin_write(conn)
                conn.execute('CREATE TABLE _write_probe (id INTEGER)')
                conn.rollback()
        except DB_ERRORS as error:
            return 'Postgres write check failed (' + type(error).__name__ + ')'
        return None
    db_path = Path(path or settings.database_path)
    try:
        with closing(sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=rw", uri=True, timeout=2)) as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("CREATE TABLE main._write_probe (x)")
            conn.rollback()
    except sqlite3.Error as e:
        return f"{type(e).__name__}: {e}"
    return None


def init_db(path: str | Path | None = None, *, seed_mock: bool = True) -> None:
    """Create app tables, migrate existing data, and optionally seed the mock EHR."""
    with closing(connect(path)) as conn:
        conn.executescript(APP_SCHEMA if is_postgres(conn) else SCHEMA)
        begin_write(conn)
        if is_postgres(conn):
            for column, declaration in _ADDED_TICKET_COLUMNS.items():
                if column not in table_columns(conn, 'escalation_tickets'):
                    conn.execute(f'ALTER TABLE escalation_tickets ADD COLUMN {column} {declaration}')
            conn.execute('CREATE TABLE IF NOT EXISTS staff_queue_events (id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY, '
                         'clinic_id TEXT NOT NULL, actor_id TEXT NOT NULL, ticket_id TEXT, action TEXT NOT NULL, created_at TEXT NOT NULL)')
            _migrate_callbacks(conn)
            conn.commit()
            return
        if seed_mock and conn.execute("SELECT COUNT(*) FROM doctors").fetchone()[0] == 0:
            seed(conn)
        _migrate(conn, seed_mock)
        conn.commit()
