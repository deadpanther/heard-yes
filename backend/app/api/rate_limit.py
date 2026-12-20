"""Token-bucket rate limits for the routes that cost money or rooms.

Each request takes one token from its client-IP bucket and, on session routes, from that
session's bucket too; both must have one. A bucket holds N tokens (the burst) and refills at
N per minute, where N is the route's RATE_LIMIT_<NAME>_PER_MINUTE (0 turns the limit off).

Production and Postgres use atomic application-store budgets, surviving process restarts.
Local development with SQLite keeps the lightweight in-memory implementation.
The client IP is uvicorn's request.client: behind a proxy, set FORWARDED_ALLOW_IPS to the proxy's
address so X-Forwarded-For is honoured, or every caller shares the proxy's bucket.
"""

import math
import time
from collections.abc import Callable
from threading import Lock

from fastapi import Depends, HTTPException, Request

from app.core.config import settings
from app.db.backend import DB_ERRORS

MAX_KEYS = 10_000  # bounds memory against sprayed session ids / IPs

Bucket = tuple[float, float, int]  # tokens, as of (monotonic s), per-minute rate


class TokenBuckets:
    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._buckets: dict[str, Bucket] = {}
        self._lock = Lock()

    def take(self, keys: list[str], per_minute: int) -> float:
        """Take one token from every key's bucket if all have one and return 0. Otherwise take
        none and return the seconds until all of them will have one."""
        now = self._clock()
        with self._lock:
            levels = {k: _level(self._buckets.get(k, (per_minute, now, per_minute)), now) for k in keys}
            if short := [1 - tokens for tokens in levels.values() if tokens < 1]:
                return max(short) / (per_minute / 60)
            buckets = {**self._buckets, **{k: (t - 1, now, per_minute) for k, t in levels.items()}}
            self._buckets = buckets if len(buckets) <= MAX_KEYS else _pruned(buckets, now)
            return 0.0

    def clear(self) -> None:
        with self._lock:
            self._buckets = {}


def _level(bucket: Bucket, now: float) -> float:
    tokens, at, per_minute = bucket
    return min(per_minute, tokens + (now - at) * per_minute / 60)


def _pruned(buckets: dict[str, Bucket], now: float) -> dict[str, Bucket]:
    """Drop refilled buckets (same as absent); if still too many, keep the newest half."""
    kept = [(k, b) for k, b in buckets.items() if _level(b, now) < b[2]]
    return dict(kept[-(MAX_KEYS // 2):])


class RateLimits:
    def __init__(self):
        self.memory = TokenBuckets()

    def take(self, keys: list[str], per_minute: int) -> float:
        if settings.database_url or settings.deployment_mode == 'production':
            from app.api.shared_limits import SharedTokenBuckets
            try:
                return SharedTokenBuckets(namespace=settings.clinic_id).take(keys, per_minute)
            except DB_ERRORS:
                # Includes failed staff authentication: never fall back to a fresh local budget.
                raise HTTPException(503, 'Request budget storage is unavailable. Please try again.') from None
        return self.memory.take(keys, per_minute)

    def clear(self) -> None:
        """Reset development memory only. Durable production budgets have no reset endpoint."""
        self.memory.clear()


buckets = RateLimits()


def rate_limit(name: str):
    """Route dependency: 429 with Retry-After once the client or session is over the
    RATE_LIMIT_<NAME>_PER_MINUTE budget."""

    def check(request: Request) -> None:
        per_minute = getattr(settings, f"rate_limit_{name}_per_minute")
        if per_minute <= 0:
            return
        keys = [f"{name}:ip:{request.client.host if request.client else 'unknown'}"]
        if session_id := request.path_params.get("session_id"):
            keys.append(f"{name}:session:{session_id}")
        if wait := buckets.take(keys, per_minute):
            seconds = max(1, math.ceil(wait))
            raise HTTPException(status_code=429, headers={"Retry-After": str(seconds)},
                                detail=f"Too many requests. Please wait {seconds} seconds and try again.")

    return Depends(check)
