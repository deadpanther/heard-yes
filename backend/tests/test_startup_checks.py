import os
import sqlite3

import pytest

from app.core.checks import config_errors, worker_count
from app.core.config import settings
from app.db.database import write_error
from app.main import check_startup


@pytest.mark.parametrize("env, argv, expected", [
    ({}, ["fastapi", "dev", "app/main.py"], 1),
    ({"WEB_CONCURRENCY": "3"}, ["uvicorn", "app.main:app"], 3),
    ({}, ["uvicorn", "app.main:app", "--workers", "4"], 4),
    ({}, ["fastapi", "run", "--workers=2"], 2),
    ({}, ["gunicorn", "-w", "5"], 5),
    ({"WEB_CONCURRENCY": "junk"}, ["uvicorn", "--workers", "1"], 1),
])
def test_worker_count(env, argv, expected):
    assert worker_count(env, argv) == expected


@pytest.fixture
def startup(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "database_path", str(tmp_path / "data" / "ehr.db"))
    monkeypatch.delenv("WEB_CONCURRENCY", raising=False)
    monkeypatch.setattr("sys.argv", ["uvicorn", "app.main:app"])
    return monkeypatch


def test_startup_ok_creates_db(startup):
    check_startup()
    assert write_error() is None


def test_startup_refuses_more_than_one_worker(startup):
    startup.setenv("WEB_CONCURRENCY", "2")
    with pytest.raises(RuntimeError, match="single worker"):
        check_startup()


def test_startup_lists_every_bad_number_and_model(startup):
    startup.setattr(settings, "session_cache_size", 0)
    startup.setattr(settings, "rate_limit_messages_per_minute", -1)
    startup.setattr(settings, "deepgram_eot_threshold", 2.0)
    startup.setattr(settings, "triage_model", "nope:model")
    with pytest.raises(RuntimeError) as e:
        check_startup()
    for name in ("SESSION_CACHE_SIZE", "RATE_LIMIT_MESSAGES_PER_MINUTE", "DEEPGRAM_EOT_THRESHOLD", "Bad model spec"):
        assert name in str(e.value)


def test_current_defaults_are_valid():
    assert config_errors(settings.model_copy()) == []


def test_explicitly_empty_database_url_selects_local_storage():
    from app.core.config import Settings
    assert Settings(_env_file=None, database_url='').database_url is None


def test_startup_fails_clearly_when_db_path_unusable(startup, tmp_path):
    (tmp_path / "file").write_text("not a directory")
    startup.setattr(settings, "database_path", str(tmp_path / "file" / "ehr.db"))
    with pytest.raises(RuntimeError, match="DATABASE_PATH=.* can't be opened"):
        check_startup()


@pytest.mark.skipif(os.name != "posix" or os.geteuid() == 0, reason="root ignores file permissions")
def test_write_probe_catches_read_only_db(db):
    os.chmod(db, 0o444)
    try:
        assert "readonly" in write_error(db)
    finally:
        os.chmod(db, 0o644)
    assert write_error(db) is None
    with sqlite3.connect(db) as conn:  # the probe leaves nothing behind
        assert conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE name = '_write_probe'").fetchone()[0] == 0


def test_production_requires_keys_timezone_debug_off_and_rate_limits():
    from app.core.config import Settings

    config = Settings(_env_file=None, deployment_mode="production", debug=True,
                      clinic_timezone=None, anthropic_api_key=None, openai_api_key=None,
                      rate_limit_messages_per_minute=0)
    errors = config_errors(config)
    for field in ("DEBUG", "CLINIC_TIMEZONE", "ANTHROPIC_API_KEY", "RATE_LIMIT_MESSAGES_PER_MINUTE"):
        assert any(field in e for e in errors)
    assert config_errors(config.model_copy(update={"debug": False, "clinic_timezone": "UTC",
                         "anthropic_api_key": "unit-test-only", "rate_limit_messages_per_minute": 30})) == []


def test_production_fhir_rejects_open_test_server_and_example_identifier():
    from app.core.config import Settings

    config = Settings(_env_file=None, deployment_mode="production", clinic_timezone="UTC",
                      anthropic_api_key="unit-test-only", ehr_backend="fhir", fhir_base_url="http://localhost:8080/fhir")
    errors = config_errors(config)
    assert any("HTTPS" in e for e in errors)
    assert any("SMART" in e for e in errors)
    assert any("FHIR_APPOINTMENT_ID_SYSTEM" in e for e in errors)


def test_staff_alert_connector_must_be_a_message_builtin_or_come_from_a_configured_plugin(startup):
    startup.setattr(settings, "workflow_enabled", True)
    startup.setattr(settings, "clinic_timezone", "UTC")
    startup.setattr(settings, "automation_enabled", True)
    startup.setattr(settings, "staff_alerts_enabled", True)
    startup.setattr(settings, "staff_alert_recipient", "configured-webhook")
    startup.setattr(settings, "integration_plugin_modules", [])
    problem = "STAFF_ALERT_CONNECTOR must be"
    for builtin in ("sandbox.message", "twilio.sms", "smtp.email"):
        startup.setattr(settings, "staff_alert_connector", builtin)
        assert not any(problem in error for error in config_errors(settings))
    startup.setattr(settings, "staff_alert_connector", "slack.webhook")
    assert any(problem in error for error in config_errors(settings))
    startup.setattr(settings, "integration_plugin_modules", ["webhook_connectors"])
    assert not any(problem in error for error in config_errors(settings))
    startup.setattr(settings, "staff_alerts_enabled", False)
    startup.setattr(settings, "integration_plugin_modules", [])
    assert not any(problem in error for error in config_errors(settings))
