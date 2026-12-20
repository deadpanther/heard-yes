"""Source-owned SQLite records; never create these in the application Postgres database."""
import sqlite3

from app.booking_policy.models import BookingPolicy

SCHEMA = """
CREATE TABLE IF NOT EXISTS booking_policy_revisions (
    clinic_id TEXT NOT NULL,
    doc_id TEXT NOT NULL REFERENCES doctors(doc_id),
    revision INTEGER NOT NULL CHECK(revision > 0),
    policy TEXT NOT NULL,
    saved_by TEXT NOT NULL,
    saved_at TEXT NOT NULL,
    PRIMARY KEY(clinic_id, doc_id, revision)
);
"""


def latest(conn: sqlite3.Connection, clinic_id: str, provider_id: str) -> sqlite3.Row | None:
    return conn.execute('SELECT revision, policy, saved_by, saved_at FROM booking_policy_revisions '
                        'WHERE clinic_id=? AND doc_id=? ORDER BY revision DESC LIMIT 1',
                        (clinic_id, provider_id)).fetchone()


def read_policy(conn: sqlite3.Connection, clinic_id: str, provider_id: str, timezone: str | None) -> BookingPolicy | None:
    row = latest(conn, clinic_id, provider_id)
    if row is None:
        return None
    policy = BookingPolicy.model_validate_json(row['policy'])
    if timezone is not None and policy.timezone != timezone:
        raise ValueError('Booking timezone changed. An admin must review and save this provider’s booking settings.')
    return policy
