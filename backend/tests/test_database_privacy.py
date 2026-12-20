import psycopg
import pytest
from pydantic import SecretStr

from app.core.config import settings
from app.db import database
from app.main import check_startup
from contextlib import closing


def test_postgres_readiness_never_returns_driver_error_values(monkeypatch):
    monkeypatch.setattr(settings, 'database_url', SecretStr('postgresql://host/database'))
    def fail(*args, **kwargs):
        raise psycopg.OperationalError('private connection detail')
    monkeypatch.setattr(database, 'connect', fail)
    result = database.write_error()
    assert result == 'Postgres write check failed (OperationalError)'
    assert 'private' not in result and 'postgresql://' not in result


def test_postgres_startup_errors_do_not_include_driver_values(monkeypatch, tmp_path):
    from app import main
    monkeypatch.setattr(settings, 'database_url', SecretStr('postgresql://host/database'))
    monkeypatch.setattr(settings, 'database_path', str(tmp_path/'new.db'))
    monkeypatch.setattr(main, 'config_errors', lambda _: [])
    def fail(*args, **kwargs):
        raise psycopg.OperationalError('private connection detail')
    monkeypatch.setattr(main, 'init_db', fail)
    with pytest.raises(RuntimeError) as failure:
        check_startup()
    assert 'OperationalError' in str(failure.value)
    assert 'private connection' not in str(failure.value) and 'postgresql://' not in str(failure.value)


def test_existing_sqlite_sessions_cannot_be_silently_abandoned(db):
    database.require_empty_sqlite_app_store(db)  # synthetic EHR data alone is allowed
    with closing(database.connect(db)) as conn, conn:
        conn.execute("INSERT INTO sessions VALUES ('synthetic','{}','2026-11-01','2026-11-01')")
    with pytest.raises(RuntimeError, match='reviewed data migration'):
        database.require_empty_sqlite_app_store(db)


def test_existing_sms_suppression_also_requires_migration(db):
    from app.workflows.service import WorkflowService
    from app.workflows.sms_consent import SmsConsent
    SmsConsent(WorkflowService(db)).receive('SM'+'a'*32, '+15550100101', 'STOP')
    with pytest.raises(RuntimeError, match='reviewed data migration'):
        database.require_empty_sqlite_app_store(db)
