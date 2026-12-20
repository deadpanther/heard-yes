"""Bounded diagnostic evidence. Provider payloads never cross this boundary."""
import logging
from contextlib import closing
from collections import deque
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from functools import wraps
from hashlib import sha256
from pathlib import Path
from threading import Lock
from typing import Literal
from uuid import uuid4

import anthropic
import openai

from app.core.config import settings
from app.db.backend import DB_ERRORS, begin_write
from app.db.database import connect

logger = logging.getLogger(__name__)

Provider = Literal['openai', 'anthropic']
Operation = Literal['complete', 'structured']


class Outcome(StrEnum):
    SUCCESS = 'success'
    MISSING = 'missing_settings'
    CREDENTIALS = 'rejected_credentials'
    QUOTA = 'credit_quota_exhausted'
    RATE = 'rate_limited'
    MODEL = 'unavailable_model'
    NETWORK = 'timeout_network'
    UNKNOWN = 'unknown_failure'


def classify(error: Exception) -> Outcome:
    if isinstance(error, (openai.APIConnectionError, anthropic.APIConnectionError, TimeoutError)):
        return Outcome.NETWORK
    status = getattr(error, 'status_code', None)
    if status in (401, 403):
        return Outcome.CREDENTIALS
    # Inspect bounded known fields only, and discard them immediately. Never save the
    # exception, str(exception), response, request, URL, headers or body in an observation.
    body = getattr(error, 'body', None)
    details = body.get('error', body) if isinstance(body, dict) else {}
    details = details if isinstance(details, dict) else {}
    codes = [details.get('code'), details.get('type'), getattr(error, 'code', None)]
    if any(code in ('insufficient_quota', 'billing_hard_limit_reached', 'credit_balance_too_low',
                    'insufficient_credits', 'quota_exceeded') for code in codes):
        return Outcome.QUOTA
    message = body if isinstance(body, str) else details.get('message', '')
    if isinstance(message, str) and any(phrase in message[:4096].lower() for phrase in
            ('credit balance is too low', 'insufficient credits', 'exceeded your current quota', 'no credits remaining')):
        return Outcome.QUOTA
    if status == 429:
        return Outcome.RATE
    if status == 404 or any(code in ('model_not_found', 'model_not_available') for code in codes):
        return Outcome.MODEL
    if isinstance(error, (openai.OpenAIError, TypeError)) and status is None:
        # SDK constructor failures have no response body. Match only known missing-key
        # diagnostics; the text is inspected here and never retained or returned.
        text = str(error)[:4096].lower()
        if 'api_key' in text and any(word in text for word in ('must be set', 'could not resolve', 'expected either')):
            return Outcome.MISSING
    return Outcome.UNKNOWN


def model_fingerprint(model: str) -> str:
    return sha256(model.encode()).hexdigest()


@dataclass(frozen=True)
class Observation:
    provider: Provider
    model_fingerprint: str
    operation: Operation
    outcome: Outcome
    observed_at: str


class ProviderObservations:
    def __init__(self, limit: int = 100):
        self.started_at = datetime.now(UTC).isoformat()
        self._items: deque[Observation] = deque(maxlen=limit)
        self._lock = Lock()
        self.persist = False

    def note(self, provider: Provider, model: str, operation: Operation, outcome: Outcome) -> None:
        # Enforce fixed categories even for programmatic callers.
        if provider not in ('openai', 'anthropic') or operation not in ('complete', 'structured'):
            raise ValueError('Unknown observation source.')
        item = Observation(provider, model_fingerprint(model), operation, Outcome(outcome),
                           datetime.now(UTC).isoformat())
        with self._lock:
            self._items.appendleft(item)
        if self.persist:
            try:
                with closing(connect()) as conn, conn:
                    begin_write(conn)
                    conn.execute(
                        'INSERT INTO model_provider_outcomes VALUES (?, ?, ?, ?, ?, ?, ?)',
                        (uuid4().hex, settings.clinic_id, item.provider, item.model_fingerprint,
                         item.operation, item.outcome, item.observed_at),
                    )
                    conn.execute(
                        'DELETE FROM model_provider_outcomes WHERE clinic_id=? AND id IN '
                        '(SELECT id FROM model_provider_outcomes WHERE clinic_id=? '
                        'ORDER BY observed_at DESC, id DESC LIMIT 2147483647 OFFSET 100)',
                        (settings.clinic_id, settings.clinic_id),
                    )
            except DB_ERRORS:
                logger.warning('Could not persist model diagnostics')

    @staticmethod
    def saved(clinic_id: str, db_path: str | Path | None) -> tuple[Observation, ...]:
        with closing(connect(db_path)) as conn:
            return tuple(Observation(row['provider'], row['model_fingerprint'], row['operation'],
                                     Outcome(row['outcome']), row['observed_at']) for row in conn.execute(
                'SELECT provider, model_fingerprint, operation, outcome, observed_at '
                'FROM model_provider_outcomes WHERE clinic_id=? ORDER BY observed_at DESC, id DESC LIMIT 100',
                (clinic_id,),
            ))

    def recent(self) -> tuple[Observation, ...]:
        with self._lock:
            return tuple(self._items)


provider_observations = ProviderObservations()


def observed(provider: Provider, operation: Operation):
    def decorate(call):
        @wraps(call)
        def run(self, *args, **kwargs):
            try:
                value = call(self, *args, **kwargs)
            except Exception as error:
                provider_observations.note(provider, self.model, operation, classify(error.__cause__ or error))
                raise error from None
            provider_observations.note(provider, self.model, operation, Outcome.SUCCESS)
            return value
        return run
    return decorate
