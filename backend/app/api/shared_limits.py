"""Atomic application-store token buckets; opaque keys and bounded, fail-closed storage."""
import hashlib
from contextlib import closing

from app.db.backend import begin_write, is_postgres
from app.db.database import connect

MAX_KEYS = 10_000


class SharedTokenBuckets:
    def __init__(self, db_path=None, *, namespace: str):
        self.db_path, self.namespace = db_path, namespace

    def take(self, keys: list[str], per_minute: int) -> float:
        if per_minute <= 0 or not keys:
            return 0.0
        hashed = list(dict.fromkeys(hashlib.sha256((self.namespace + '\0' + key).encode()).hexdigest()
                                   for key in keys))
        with closing(connect(self.db_path)) as conn, conn:
            begin_write(conn)
            # Use the store's clock, not a worker's wall clock. A full bucket refills in 60s.
            now = float(conn.execute('SELECT EXTRACT(EPOCH FROM clock_timestamp())' if is_postgres(conn)
                                     else "SELECT (julianday('now') - 2440587.5) * 86400").fetchone()[0])
            conn.execute('DELETE FROM rate_limit_buckets WHERE updated_at<=?', (now - 60,))
            levels = {}
            new = 0
            for key in hashed:
                row = conn.execute('SELECT tokens, updated_at, per_minute FROM rate_limit_buckets '
                                   'WHERE key_hash=?', (key,)).fetchone()
                new += row is None
                # Preserve the spent fraction when an operator changes the configured rate.
                levels[key] = (min(per_minute, row['tokens'] * per_minute / row['per_minute'] +
                                   max(0, now - row['updated_at']) * per_minute / 60) if row else per_minute)
            if short := [1 - tokens for tokens in levels.values() if tokens < 1]:
                return max(short) * 60 / per_minute
            if new and conn.execute('SELECT COUNT(*) FROM rate_limit_buckets').fetchone()[0] + new > MAX_KEYS:
                return 60.0  # never evict a spent budget to admit a sprayed identity
            conn.executemany('INSERT INTO rate_limit_buckets(key_hash, tokens, updated_at, per_minute) '
                             'VALUES (?, ?, ?, ?) ON CONFLICT(key_hash) DO UPDATE SET tokens=excluded.tokens, '
                             'updated_at=excluded.updated_at, per_minute=excluded.per_minute',
                             [(key, tokens - 1, now, per_minute) for key, tokens in levels.items()])
            return 0.0
