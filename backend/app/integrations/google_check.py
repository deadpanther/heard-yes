"""Operator diagnostics for the Google Calendar mirror.

    python -m app.integrations.google_check                # offline: setting names and status only
    python -m app.integrations.google_check --verify-read  # plus one read-only provider check

Output never contains setting values (not even the calendar ID or client ID).
--verify-read may POST once to Google's fixed token endpoint (refresh mode) and then GETs one
fixed events.list URL with maxResults=1, discarding the response body. It never creates or changes
an event. A successful read does not prove write permission or booking availability.
"""

import argparse
import json
import sys
from urllib.parse import quote

import httpx

from app.integrations.google_auth import CALENDAR_API, GoogleAuthError, GoogleTokenSource, auth_mode, text

FIELDS = {"GOOGLE_CALENDAR_ID": "google_calendar_id",
          "GOOGLE_OAUTH_CLIENT_ID": "google_oauth_client_id",
          "GOOGLE_OAUTH_CLIENT_SECRET": "google_oauth_client_secret",
          "GOOGLE_OAUTH_REFRESH_TOKEN": "google_oauth_refresh_token",
          "GOOGLE_CALENDAR_ACCESS_TOKEN": "google_calendar_access_token"}
_USED = {"refresh": ("GOOGLE_CALENDAR_ID", "GOOGLE_OAUTH_CLIENT_ID", "GOOGLE_OAUTH_CLIENT_SECRET",
                     "GOOGLE_OAUTH_REFRESH_TOKEN"),
         "static": ("GOOGLE_CALENDAR_ID", "GOOGLE_CALENDAR_ACCESS_TOKEN")}
_READ_STATUS = {200: "read_ok", 401: "unauthorized", 403: "forbidden", 404: "calendar_not_found"}
_NO_WRITE_CLAIM = "A read check does not prove event write permission or booking availability."


def _shape(env: str, value: str) -> str:
    if not value:
        return "missing"
    if len(value) > 4096 or not value.isascii() or not value.isprintable() or " " in value:
        return "malformed"
    if env == "GOOGLE_OAUTH_CLIENT_ID" and not value.endswith(".apps.googleusercontent.com"):
        return "malformed"
    return "present"


def diagnose(config) -> dict:
    """Offline presence/shape checks. No network; reports names and status words only."""
    fields = {env: _shape(env, text(getattr(config, attr, None))) for env, attr in FIELDS.items()}
    mode = auth_mode(config)
    used = _USED.get(mode, ())
    notes = []
    if mode == "refresh" and fields["GOOGLE_CALENDAR_ACCESS_TOKEN"] != "missing":
        notes.append("GOOGLE_CALENDAR_ACCESS_TOKEN is ignored while refresh credentials are set.")
    if mode == "incomplete":
        notes.append("Set all three GOOGLE_OAUTH_* fields or none; a partial set disables the connector.")
    ready = bool(used) and all(fields[env] == "present" for env in used)
    return {"connector": "google.calendar", "check": "offline", "auth_mode": mode, "fields": fields,
            "ready": ready, "notes": notes}


def _timeout(config) -> float:
    value = getattr(config, "integration_timeout_seconds", 10)
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 < value <= 120 else 10.0


def verify_read(config, http: httpx.Client) -> dict:
    """Offline checks, then one fixed read. Never parses or returns event content."""
    report = {**diagnose(config), "check": "read", "write_verified": False}
    report["notes"] = [*report["notes"], _NO_WRITE_CLAIM]
    if not report["ready"]:
        return {**report, "read_check": "skipped"}
    timeout = _timeout(config)
    try:
        source = GoogleTokenSource.from_config(config, http)
        token = source.access_token(timeout) if source else text(config.google_calendar_access_token)
    except GoogleAuthError as error:
        return {**report, "read_check": "token_refresh_failed", "detail": str(error)}
    url = f"{CALENDAR_API}/calendars/{quote(text(config.google_calendar_id), safe='')}/events"
    try:
        with http.stream("GET", url, params={"maxResults": "1", "fields": "kind"}, timeout=timeout,
                         headers={"Authorization": "Bearer " + token}, follow_redirects=False) as response:
            status = response.status_code  # the body is never read
    except httpx.RequestError:
        return {**report, "read_check": "connection_failed"}
    return {**report, "read_check": _READ_STATUS.get(status, "provider_error"), "http_status": status}


def main(argv: list[str] | None = None, config=None, http: httpx.Client | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check Google Calendar mirror configuration.")
    parser.add_argument("--verify-read", action="store_true",
                        help="also refresh a token if configured and perform one read-only events.list GET")
    args = parser.parse_args(argv)
    if config is None:
        from app.core.config import settings as config
    if not args.verify_read:
        report = diagnose(config)
    elif http is not None:
        report = verify_read(config, http)
    else:
        with httpx.Client(follow_redirects=False, trust_env=False) as client:
            report = verify_read(config, client)
    print(json.dumps(report, indent=2))
    return 0 if report["ready"] and report.get("read_check", "read_ok") == "read_ok" else 1


if __name__ == "__main__":
    sys.exit(main())
