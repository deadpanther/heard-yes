import pytest

from app.db.database import init_db


@pytest.fixture(autouse=True)
def _no_external_app_database(monkeypatch):
    """Ordinary tests must never inherit a developer's DATABASE_URL. PG contracts opt in later."""
    from app.core.config import settings
    monkeypatch.setattr(settings, 'database_url', None)


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "ehr.db"
    init_db(path)
    return path


@pytest.fixture(scope="session")
def _routes_db(tmp_path_factory):
    path = tmp_path_factory.mktemp("routes") / "ehr.db"
    init_db(path)
    return path


@pytest.fixture(autouse=True)
def _routes_sessions_in_temp_db(_routes_db, monkeypatch):
    """The routes' session registry writes through to SQLite and tests skip the app lifespan:
    keep those sessions out of data/ehr.db."""
    from app.agent.session_store import SessionStore
    from app.api.routes import chat
    from app.core.config import settings

    monkeypatch.setattr(settings, 'database_path', str(_routes_db))
    monkeypatch.setattr(chat, "_sessions", SessionStore(_routes_db))


@pytest.fixture(autouse=True)
def _no_turn_grace(monkeypatch):
    """Voice tests send finished utterances immediately unless a test opts into the end-of-turn
    grace period (tests/test_turn_grace.py)."""
    from app.core.config import settings

    monkeypatch.setattr(settings, "turn_end_grace_ms", 0)
    monkeypatch.setattr(settings, "turn_end_grace_connector_ms", 0)


@pytest.fixture(autouse=True)
def _fresh_rate_limits():
    """Rate-limit buckets are process-wide; each test starts with full buckets."""
    from app.api import rate_limit

    rate_limit.buckets.clear()
