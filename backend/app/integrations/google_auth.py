"""Operator-provisioned Google OAuth refresh credentials for the Calendar mirror.

Only the fixed Google endpoints below are contacted; nothing here accepts a URL from a caller or
model. A refresh exchanges credentials for a short-lived access token and is never a calendar
write, so a failed refresh stops the connector before any event request. Errors carry fixed safe
messages only: never a provider body, access token, refresh token or client secret.
"""

import threading
import time
from collections.abc import Callable

import httpx

TOKEN_URL = "https://oauth2.googleapis.com/token"
CALENDAR_API = "https://www.googleapis.com/calendar/v3"
REFRESH_FIELDS = ("google_oauth_client_id", "google_oauth_client_secret", "google_oauth_refresh_token")
MAX_TOKEN_SECONDS = 3600  # cache bound, even if Google reports a longer lifetime
EXPIRY_LEEWAY_SECONDS = 60  # refresh this long before the reported expiry
FAILURE_HOLD_SECONDS = 15  # callers waiting on a failed refresh share its failure instead of re-POSTing
_NOT_ATTEMPTED = " No calendar change was attempted."


class GoogleAuthError(Exception):
    """A safe, fixed message. Raised before any calendar request is sent."""


def text(value) -> str:
    """A setting's plain value; SecretStr is unwrapped and blank values count as unset."""
    if hasattr(value, "get_secret_value"):
        value = value.get_secret_value()
    return value.strip() if isinstance(value, str) else ""


def auth_mode(config) -> str:
    """'refresh' (all refresh fields), 'incomplete' (some), 'static' (access token only) or 'missing'.

    Refresh credentials take precedence over a static token. A partial refresh configuration
    is not configured: it never silently falls back to the static token.
    """
    present = [bool(text(getattr(config, name, None))) for name in REFRESH_FIELDS]
    if all(present):
        return "refresh"
    if any(present):
        return "incomplete"
    return "static" if text(getattr(config, "google_calendar_access_token", None)) else "missing"


def _header_safe(token) -> bool:
    return isinstance(token, str) and 0 < len(token) <= 4096 and token.isascii() and token.isprintable() \
        and " " not in token


class GoogleTokenSource:
    """One process-local cached access token, refreshed by one caller at a time.

    The HTTP client is borrowed (the hub owns and closes it). Construction makes no network call.
    """

    def __init__(self, client_id: str, client_secret: str, refresh_token: str, http: httpx.Client,
                 clock: Callable[[], float] = time.monotonic):
        self._form = {"client_id": client_id, "client_secret": client_secret,
                      "refresh_token": refresh_token, "grant_type": "refresh_token"}
        self._http, self._clock = http, clock
        self._lock = threading.Lock()
        self._token: str | None = None
        self._expires_at = 0.0
        self._failed_until = 0.0
        self._failure = ""

    def __repr__(self) -> str:
        return "GoogleTokenSource(<redacted>)"

    @classmethod
    def from_config(cls, config, http: httpx.Client, clock: Callable[[], float] = time.monotonic):
        if auth_mode(config) != "refresh":
            return None
        return cls(*(text(getattr(config, name)) for name in REFRESH_FIELDS), http, clock)

    def access_token(self, timeout: float) -> str:
        with self._lock:
            now = self._clock()
            if self._token is not None and now < self._expires_at - EXPIRY_LEEWAY_SECONDS:
                return self._token
            if now < self._failed_until:
                raise GoogleAuthError(self._failure)
            self._token = None
            try:
                token, lifetime = self._refresh(timeout)
            except GoogleAuthError as error:
                self._failed_until, self._failure = self._clock() + FAILURE_HOLD_SECONDS, str(error)
                raise
            # Expiry counts from before the request was sent, so it is never later than Google's.
            self._token, self._expires_at = token, now + lifetime
            return token

    def invalidate(self, token: str) -> None:
        """Forget a token the provider rejected; a newer token from another caller is kept."""
        with self._lock:
            if self._token == token:
                self._token = None

    def _refresh(self, timeout: float) -> tuple[str, float]:
        try:
            response = self._http.post(TOKEN_URL, data=self._form, headers={"Accept": "application/json"},
                                       timeout=timeout, follow_redirects=False)
        except httpx.RequestError:
            raise GoogleAuthError("The Google token service could not be reached." + _NOT_ATTEMPTED) from None
        except (ValueError, TypeError):
            raise GoogleAuthError("The Google token request configuration is invalid." + _NOT_ATTEMPTED) from None
        body = _json_dict(response)
        if response.status_code in (400, 401):
            code = body.get("error")
            if code == "invalid_grant":
                raise GoogleAuthError("Google rejected the refresh token (revoked or expired). An operator must "
                                      "provision a new one." + _NOT_ATTEMPTED)
            if code in ("invalid_client", "unauthorized_client"):
                raise GoogleAuthError("Google rejected the OAuth client credentials. An operator must review "
                                      "them." + _NOT_ATTEMPTED)
            raise GoogleAuthError(f"Google refused the token refresh (HTTP {response.status_code})." + _NOT_ATTEMPTED)
        if response.status_code != 200:
            raise GoogleAuthError(f"The Google token service returned HTTP {response.status_code}." + _NOT_ATTEMPTED)
        token, kind, lifetime = body.get("access_token"), body.get("token_type"), body.get("expires_in")
        if not _header_safe(token) or not isinstance(kind, str) or kind.lower() != "bearer" \
                or not isinstance(lifetime, int) or isinstance(lifetime, bool) or lifetime <= 0:
            raise GoogleAuthError("The Google token service returned an unusable token." + _NOT_ATTEMPTED)
        return token, float(min(lifetime, MAX_TOKEN_SECONDS))


def _json_dict(response: httpx.Response) -> dict:
    try:
        body = response.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}
