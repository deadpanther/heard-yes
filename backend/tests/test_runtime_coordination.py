"""Production coordination across independent connections and OS processes, without providers."""
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from contextlib import closing
from multiprocessing import get_context

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.api.rate_limit import RateLimits
from app.api.shared_limits import SharedTokenBuckets
from app.core.config import settings
from app.core.runtime_owner import RuntimeOwner, current, recover
from app.db.database import connect


def _spend(path):
    return SharedTokenBuckets(path, namespace='business-a').take(['ip:synthetic', 'session:opaque-token'], 1)


def test_independent_processes_share_one_atomic_budget(db):
    with ProcessPoolExecutor(2, mp_context=get_context('spawn')) as pool:
        results = list(pool.map(_spend, [str(db), str(db)]))
    assert sum(wait == 0 for wait in results) == 1
    assert SharedTokenBuckets(db, namespace='business-a').take(['session:opaque-token'], 1) > 0
    assert SharedTokenBuckets(db, namespace='business-b').take(['session:opaque-token'], 1) == 0
    with closing(connect(db)) as conn:
        keys = [row[0] for row in conn.execute('SELECT key_hash FROM rate_limit_buckets')]
    assert all(len(key) == 64 and 'opaque-token' not in key for key in keys)


def test_shared_refusal_takes_nothing_and_restart_preserves_budget(db):
    a, b = SharedTokenBuckets(db, namespace='a'), SharedTokenBuckets(db, namespace='a')
    assert a.take(['ip:a', 'session:1'], 1) == 0
    assert b.take(['ip:b', 'session:1'], 1) > 0
    assert a.take(['ip:b'], 1) == 0
    assert b.take(['ip:a'], 1) > 0
    with closing(connect(db)) as conn, conn:
        conn.execute('UPDATE rate_limit_buckets SET updated_at=updated_at-61')
    assert b.take(['ip:a'], 1) == 0


def test_shared_store_capacity_never_evicts_spent_budgets(db, monkeypatch):
    monkeypatch.setattr('app.api.shared_limits.MAX_KEYS', 2)
    limits = SharedTokenBuckets(db, namespace='a')
    assert limits.take(['spent'], 1) == limits.take(['other'], 1) == 0
    assert limits.take(['sprayed'], 1) == 60
    assert limits.take(['spent'], 1) > 0
    with closing(connect(db)) as conn:
        assert conn.execute('SELECT COUNT(*) FROM rate_limit_buckets').fetchone()[0] == 2


def test_rate_change_preserves_spent_fraction(db):
    limits = SharedTokenBuckets(db, namespace='a')
    assert limits.take(['same', 'same'], 1) == 0
    assert limits.take(['same'], 100) > 0  # changing configuration must not grant a fresh burst
    assert limits.take(['disabled'], 0) == 0


def test_production_budget_storage_failure_refuses_request(monkeypatch):
    import sqlite3
    monkeypatch.setattr(settings, 'deployment_mode', 'production')
    def broken(*args):
        raise sqlite3.OperationalError('private error details')
    monkeypatch.setattr(SharedTokenBuckets, 'take', broken)
    with pytest.raises(HTTPException) as error:
        RateLimits().take(['x'], 1)
    assert error.value.status_code == 503 and 'private' not in error.value.detail


def test_only_one_runtime_claims_store_and_stale_owner_cannot_clear_replacement(db):
    first, second = RuntimeOwner(db), RuntimeOwner(db)
    def acquire(owner):
        try:
            owner.acquire()
            return owner
        except RuntimeError:
            return None
    with ThreadPoolExecutor(2) as pool:
        winners = [owner for owner in pool.map(acquire, [first, second]) if owner]
    assert len(winners) == 1
    winner = winners[0]
    assert current(db)['owner'] == winner.owner
    assert not recover('wrong-claim', db)
    assert winner.release()
    replacement = RuntimeOwner(db)
    replacement.acquire()
    assert not winner.release()
    assert current(db)['owner'] == replacement.owner
    assert replacement.release() and current(db) is None


def test_claim_has_no_timeout_or_restart_takeover(db):
    owner = RuntimeOwner(db)
    owner.acquire()
    with closing(connect(db)) as conn, conn:
        conn.execute("UPDATE runtime_owner SET started_at='2000-01-01T00:00:00+00:00'")
    with pytest.raises(RuntimeError, match='never expire'):
        RuntimeOwner(db).acquire()
    assert recover(owner.owner, db)


def test_recovery_cli_requires_stopped_runtime_confirmation_and_exact_owner(db, monkeypatch, capsys):
    from app.core.runtime_owner import main
    monkeypatch.setattr(settings, 'database_path', str(db))
    owner = RuntimeOwner(db)
    owner.acquire()
    monkeypatch.setattr('sys.argv', ['runtime_owner', 'recover', '--owner', owner.owner])
    with pytest.raises(SystemExit):
        main()
    assert current(db)['owner'] == owner.owner
    monkeypatch.setattr('sys.argv', ['runtime_owner', 'recover', '--owner', 'wrong',
                                    '--confirm-all-runtimes-stopped'])
    assert main() == 1 and current(db)['owner'] == owner.owner
    monkeypatch.setattr('sys.argv', ['runtime_owner', 'recover', '--owner', owner.owner,
                                    '--confirm-all-runtimes-stopped'])
    assert main() == 0 and current(db) is None
    assert 'Claim cleared' in capsys.readouterr().out


def test_lifespan_holds_claim_until_voice_shutdown_and_releases_afterwards(db, monkeypatch):
    from app import main
    monkeypatch.setattr(settings, 'database_path', str(db))
    monkeypatch.setattr(settings, 'deployment_mode', 'production')
    monkeypatch.setattr(settings, 'automation_enabled', False)
    monkeypatch.setattr(main, 'check_startup', lambda: None)
    async def stop_voice():
        assert current(db) is not None
    monkeypatch.setattr(main.voice, 'stop_all', stop_voice)
    with TestClient(main.app):
        assert current(db) is not None
        with pytest.raises(RuntimeError):
            RuntimeOwner(db).acquire()
    assert current(db) is None


def test_startup_failure_releases_claim_when_no_work_survives(db, monkeypatch):
    from app import main
    monkeypatch.setattr(settings, 'database_path', str(db))
    monkeypatch.setattr(settings, 'deployment_mode', 'production')
    monkeypatch.setattr(main, 'check_startup', lambda: None)
    def broken():
        raise RuntimeError('synthetic EHR failure')
    monkeypatch.setattr(main, 'ehr_from_settings', broken)
    with pytest.raises(RuntimeError, match='synthetic EHR failure'), TestClient(main.app):
        pass
    assert current(db) is None
