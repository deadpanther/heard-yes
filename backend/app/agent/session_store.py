"""Session registry and short-term memory cache: session_id -> the one ChatSession for it,
shared by the text and voice routes."""

import time
import weakref
from collections.abc import Callable, Iterator, MutableMapping
from datetime import datetime, timedelta
from pathlib import Path
from threading import RLock

from app.agent.memory import prune_expired
from app.agent.persistence import load_session
from app.agent.runtime import ChatSession
from app.agent.state import SessionState
from app.agent.configuration import AgentConfigStore
from app.core.config import settings
from app.ehr import EhrPort, ehr_from_settings


class SessionStore(MutableMapping[str, ChatSession]):
    """A dict-like registry backed by SQLite.

    In memory it keeps up to settings.session_cache_size sessions, each dropped after
    settings.session_idle_ttl_seconds without a lookup. Dropping loses nothing: ChatSession
    (persist=True) writes every turn through to SQLite, and a miss restores the session from
    there, so sessions also survive restarts. A dropped session that is still referenced
    elsewhere (a live voice receiver calls ChatSession.send directly) is found again through a
    weak map rather than restored a second time: never two ChatSessions for one id.
    Iteration and len() cover only the in-memory sessions.
    """

    def __init__(
        self,
        db_path: str | Path | None = None,
        make_session: Callable[[SessionState | None], ChatSession] | None = None,
        max_sessions: int | None = None,
        idle_ttl_seconds: float | None = None,
        monotonic: Callable[[], float] = time.monotonic,
        ehr: EhrPort | None = None,
    ):
        """make_session(state) builds a ChatSession: state is None for a new one, else restored."""
        self.db_path = db_path
        self._ehr = ehr
        self._make = make_session or self._new_session
        self._max = max_sessions or settings.session_cache_size
        self._ttl = settings.session_idle_ttl_seconds if idle_ttl_seconds is None else idle_ttl_seconds
        self._now = monotonic
        self._cache: dict[str, tuple[ChatSession, float]] = {}  # id -> (session, last lookup)
        self._live: weakref.WeakValueDictionary[str, ChatSession] = weakref.WeakValueDictionary()
        self._lock = RLock()

    def _new_session(self, state: SessionState | None) -> ChatSession:
        profile = AgentConfigStore(self.db_path).capture() if state is None else None
        with self._lock:
            if self._ehr is None:
                self._ehr = ehr_from_settings(db_path=self.db_path)
            return ChatSession(db_path=self.db_path, state=state, persist=True, ehr=self._ehr, profile=profile)

    def create(self) -> ChatSession:
        """Start a new persistent session. Also prunes memory past retention."""
        # ponytail: prunes on every new call (a few DELETEs); move to a periodic job at high volume.
        prune_expired(self.db_path, datetime.now())
        session = self._make(None)
        self[session.session_id] = session
        return session

    def __getitem__(self, session_id: str) -> ChatSession:
        with self._lock:  # held while restoring, so two requests can't build two sessions
            self._evict()
            cached = self._cache.get(session_id)
            session = cached[0] if cached else self._live.get(session_id)
            if session is None:
                # Verification lapses after the configured idle time (not this cache's, which tests shrink).
                state = load_session(self.db_path, session_id,
                                     timedelta(seconds=settings.session_idle_ttl_seconds))
                if state is None:
                    raise KeyError(session_id)
                session = self._make(state)
            self[session_id] = session
            return session

    def __setitem__(self, session_id: str, session: ChatSession) -> None:
        with self._lock:
            self._cache[session_id] = (session, self._now())
            self._live[session_id] = session
            self._evict()

    def __delitem__(self, session_id: str) -> None:
        """Drop from memory only; the saved session stays restorable."""
        with self._lock:
            del self._cache[session_id]
            self._live.pop(session_id, None)

    def __iter__(self) -> Iterator[str]:
        return iter(list(self._cache))

    def __len__(self) -> int:
        return len(self._cache)

    def _evict(self) -> None:
        now = self._now()
        for session_id in [k for k, (_, seen) in self._cache.items() if now - seen > self._ttl]:
            del self._cache[session_id]
        while len(self._cache) > self._max:  # least recently looked up first
            del self._cache[min(self._cache, key=lambda k: self._cache[k][1])]
