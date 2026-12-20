"""Google OAuth refresh and operator diagnostics with mocked Google endpoints; no live calls."""
import json
import threading
import time
from types import SimpleNamespace
from urllib.parse import parse_qs

import httpx
import pytest
from pydantic import SecretStr

from app.integrations import ConnectorError, IntegrationHub
from app.integrations import google_auth, google_check
from app.integrations.google_auth import GoogleAuthError, GoogleTokenSource

SECRET, REFRESH, STATIC = "sentinel-client-secret", "sentinel-refresh-token", "sentinel-static-token"
CLIENT_ID = "123-sentinel.apps.googleusercontent.com"
CALENDAR_ID = "clinic-sentinel@group.calendar.google.com"
TOKEN_URL = "https://oauth2.googleapis.com/token"


def config(refresh=True, **kw):
    fields = dict(google_oauth_client_id=CLIENT_ID, google_oauth_client_secret=SecretStr(SECRET),
                  google_oauth_refresh_token=SecretStr(REFRESH)) if refresh else {}
    base = dict(google_calendar_id=CALENDAR_ID, google_calendar_access_token=None,
                microsoft_calendar_access_token=None, integration_timeout_seconds=2, integration_plugin_modules=[])
    return SimpleNamespace(**{**base, **fields, **kw})


def calendar():
    return {"connector_id": "google.calendar", "recipient": "configured-calendar", "body": "x", "consent": True,
            "appointment_id": "APT-00001", "start_time": "2027-01-04T09:00:00-05:00",
            "end_time": "2027-01-04T09:30:00-05:00"}


def token_response(token="access-1", expires_in=3599):
    return httpx.Response(200, json={"access_token": token, "expires_in": expires_in, "token_type": "Bearer",
                                     "scope": "https://www.googleapis.com/auth/calendar.events"})


class Google:
    """Fake token endpoint plus Calendar events endpoint, recording every request."""

    def __init__(self, token=None, calendar=None):
        self.requests, self.tokens = [], 0
        self.token = token or (lambda n: token_response(f"access-{n}"))
        self.calendar = calendar or self.create

    def __call__(self, request):
        self.requests.append(request)
        if str(request.url) == TOKEN_URL:
            self.tokens += 1
            return self.token(self.tokens)
        assert request.url.host == "www.googleapis.com"
        return self.calendar(request)

    @staticmethod
    def create(request):
        return httpx.Response(200, json=json.loads(request.content))

    def methods(self):
        return [(r.method, r.url.host) for r in self.requests]


def hub_for(google, cfg=None):
    return IntegrationHub(cfg or config(), httpx.Client(transport=httpx.MockTransport(google)))


def test_construction_catalog_and_configured_checks_make_no_network_calls():
    hub = IntegrationHub(config(), httpx.Client(transport=httpx.MockTransport(lambda r: pytest.fail("network"))))
    row = next(r for r in hub.catalog() if r["id"] == "google.calendar")
    assert row["configured"] is True
    text = json.dumps(hub.catalog()) + repr(hub) + repr(hub._google_tokens)
    assert not any(value in text for value in (SECRET, REFRESH, CLIENT_ID))


def test_refresh_posts_fixed_form_and_uses_bearer_token_for_the_write():
    google = Google()
    receipt = hub_for(google).dispatch("google.calendar", calendar(), "task-1")
    assert receipt["status"] == "accepted"
    refresh, write = google.requests
    assert str(refresh.url) == TOKEN_URL and refresh.method == "POST"
    assert refresh.headers["content-type"] == "application/x-www-form-urlencoded"
    assert {k: v[0] for k, v in parse_qs(refresh.content.decode()).items()} == {
        "client_id": CLIENT_ID, "client_secret": SECRET, "refresh_token": REFRESH, "grant_type": "refresh_token"}
    assert write.headers["authorization"] == "Bearer access-1" and write.url.params["sendUpdates"] == "none"


def test_cached_token_is_reused_until_expiry_minus_leeway():
    now = [1000.0]
    google = Google(token=lambda n: token_response(f"access-{n}", expires_in=600))
    source = GoogleTokenSource.from_config(config(), httpx.Client(transport=httpx.MockTransport(google)),
                                           clock=lambda: now[0])
    assert source.access_token(2) == "access-1"
    now[0] += 600 - google_auth.EXPIRY_LEEWAY_SECONDS - 1
    assert source.access_token(2) == "access-1" and google.tokens == 1
    now[0] += 1
    assert source.access_token(2) == "access-2" and google.tokens == 2


def test_lifetime_is_bounded_even_if_provider_reports_longer():
    now = [0.0]
    google = Google(token=lambda n: token_response(f"access-{n}", expires_in=86400))
    source = GoogleTokenSource.from_config(config(), httpx.Client(transport=httpx.MockTransport(google)),
                                           clock=lambda: now[0])
    source.access_token(2)
    now[0] = google_auth.MAX_TOKEN_SECONDS - google_auth.EXPIRY_LEEWAY_SECONDS
    assert source.access_token(2) == "access-2"


def test_concurrent_callers_share_one_refresh():
    started, release = threading.Event(), threading.Event()
    def slow_token(n):
        started.set()
        assert release.wait(5)
        return token_response(f"access-{n}")
    google = Google(token=slow_token)
    source = GoogleTokenSource.from_config(config(), httpx.Client(transport=httpx.MockTransport(google)))
    barrier, results = threading.Barrier(8), []
    def call():
        barrier.wait()
        results.append(source.access_token(2))
    threads = [threading.Thread(target=call) for _ in range(8)]
    for thread in threads:
        thread.start()
    assert started.wait(5)
    time.sleep(0.05)  # the other seven callers are now blocked behind the in-flight refresh
    release.set()
    for thread in threads:
        thread.join(5)
    assert results == ["access-1"] * 8 and google.tokens == 1


def test_concurrent_callers_share_a_failed_refresh_without_hammering_google():
    google = Google(token=lambda n: httpx.Response(400, json={"error": "invalid_grant"}))
    source = GoogleTokenSource.from_config(config(), httpx.Client(transport=httpx.MockTransport(google)))
    for _ in range(3):
        with pytest.raises(GoogleAuthError, match="revoked or expired"):
            source.access_token(2)
    assert google.tokens == 1


@pytest.mark.parametrize("response, message", [
    (httpx.Response(400, json={"error": "invalid_grant", "error_description": "sentinel-provider-body"}),
     "revoked or expired"),
    (httpx.Response(401, json={"error": "invalid_client", "error_description": "sentinel-provider-body"}),
     "client credentials"),
    (httpx.Response(400, text="sentinel-provider-body"), "HTTP 400"),
    (httpx.Response(503, text="sentinel-provider-body"), "HTTP 503"),
    (httpx.Response(200, text="sentinel-provider-body"), "unusable token"),
    (httpx.Response(200, json={"access_token": "a b", "expires_in": 3600, "token_type": "Bearer"}), "unusable"),
    (httpx.Response(200, json={"access_token": "ok", "expires_in": True, "token_type": "Bearer"}), "unusable"),
    (httpx.Response(200, json={"access_token": "ok", "expires_in": 3600, "token_type": "mac"}), "unusable"),
    (httpx.Response(302, headers={"location": "https://attacker.example/token"}), "HTTP 302"),
])
def test_failed_or_malformed_refresh_stops_before_any_calendar_write(response, message):
    google = Google(token=lambda n: response, calendar=lambda r: pytest.fail("calendar write after failed refresh"))
    with pytest.raises(ConnectorError) as failure:
        hub_for(google).dispatch("google.calendar", calendar(), "task-1")
    assert message in str(failure.value) and "No calendar change was attempted" in str(failure.value)
    assert failure.value.uncertain is False and failure.value.__cause__ is None
    assert not any(value in str(failure.value) for value in ("sentinel", SECRET, REFRESH))
    assert google.methods() == [("POST", "oauth2.googleapis.com")]


def test_token_service_timeout_is_safe_and_not_uncertain():
    def timeout(request):
        if request.url.host == "oauth2.googleapis.com":
            raise httpx.ReadTimeout("sentinel-timeout", request=request)
        pytest.fail("calendar write after failed refresh")
    hub = IntegrationHub(config(), httpx.Client(transport=httpx.MockTransport(timeout)))
    with pytest.raises(ConnectorError, match="could not be reached") as failure:
        hub.dispatch("google.calendar", calendar(), "task-1")
    assert failure.value.uncertain is False and "sentinel" not in str(failure.value)


def test_calendar_401_is_not_replayed_and_next_attempt_refreshes():
    responses = [httpx.Response(401, text="sentinel-provider-body")]
    google = Google(calendar=lambda r: responses.pop(0) if responses else Google.create(r))
    hub = hub_for(google)
    with pytest.raises(ConnectorError, match="HTTP 401") as failure:
        hub.dispatch("google.calendar", calendar(), "task-1")
    assert failure.value.uncertain is False and "sentinel" not in str(failure.value)
    assert google.methods() == [("POST", "oauth2.googleapis.com"), ("POST", "www.googleapis.com")]
    hub.dispatch("google.calendar", calendar(), "task-1")  # a later, separately approved attempt
    assert google.requests[-1].headers["authorization"] == "Bearer access-2" and google.tokens == 2


def test_calendar_write_timeout_is_uncertain_and_never_retried():
    def calendar_timeout(request):
        raise httpx.ReadTimeout("timeout", request=request)
    google = Google(calendar=calendar_timeout)
    with pytest.raises(ConnectorError) as failure:
        hub_for(google).dispatch("google.calendar", calendar(), "task-1")
    assert failure.value.uncertain is True
    assert google.methods() == [("POST", "oauth2.googleapis.com"), ("POST", "www.googleapis.com")]


def test_static_token_mode_is_unchanged_and_partial_refresh_disables_connector():
    google = Google()
    hub_for(google, config(refresh=False, google_calendar_access_token=SecretStr(STATIC))).dispatch(
        "google.calendar", calendar(), "task-1")
    assert google.methods() == [("POST", "www.googleapis.com")]
    assert google.requests[0].headers["authorization"] == "Bearer " + STATIC
    partial = config(refresh=False, google_calendar_access_token=SecretStr(STATIC),
                     google_oauth_refresh_token=SecretStr(REFRESH))
    hub = IntegrationHub(partial, httpx.Client(transport=httpx.MockTransport(lambda r: pytest.fail("network"))))
    assert next(r for r in hub.catalog() if r["id"] == "google.calendar")["configured"] is False
    with pytest.raises(ConnectorError, match="not configured"):
        hub.dispatch("google.calendar", calendar(), "task-1")


def test_hub_closes_only_its_own_client():
    injected = httpx.Client(transport=httpx.MockTransport(Google()))
    IntegrationHub(config(), injected).close()
    assert not injected.is_closed
    owned = IntegrationHub(config())
    owned.close()
    assert owned.http.is_closed


def test_catalog_declares_the_oauth_credential_destination_without_refreshing():
    no_network = httpx.Client(transport=httpx.MockTransport(lambda r: pytest.fail("network")))
    row = next(item for item in IntegrationHub(config(), no_network).catalog() if item["id"] == "google.calendar")
    assert "https://oauth2.googleapis.com" in row["destinations"]
    assert not any(secret in json.dumps(row) for secret in (SECRET, REFRESH, CLIENT_ID))


def test_offline_diagnostics_report_names_and_status_only(capsys):
    cfg = config(google_calendar_access_token=SecretStr(STATIC))
    no_network = httpx.Client(transport=httpx.MockTransport(lambda r: pytest.fail("network")))
    assert google_check.main([], config=cfg, http=no_network) == 0
    out = capsys.readouterr().out
    report = json.loads(out)
    assert report["auth_mode"] == "refresh" and report["ready"] is True and report["check"] == "offline"
    assert report["fields"]["GOOGLE_OAUTH_REFRESH_TOKEN"] == "present"
    assert any("ignored" in note for note in report["notes"])
    assert not any(value in out for value in (SECRET, REFRESH, STATIC, CLIENT_ID, CALENDAR_ID))


@pytest.mark.parametrize("cfg, mode, field, status", [
    (config(google_oauth_client_id="not-a-google-client"), "refresh", "GOOGLE_OAUTH_CLIENT_ID", "malformed"),
    (config(google_oauth_client_secret=SecretStr("")), "incomplete", "GOOGLE_OAUTH_CLIENT_SECRET", "missing"),
    (config(refresh=False), "missing", "GOOGLE_CALENDAR_ACCESS_TOKEN", "missing"),
    (config(google_calendar_id=None), "refresh", "GOOGLE_CALENDAR_ID", "missing"),
    (config(google_oauth_refresh_token=SecretStr("bad\nvalue")), "refresh", "GOOGLE_OAUTH_REFRESH_TOKEN", "malformed"),
])
def test_offline_diagnostics_flag_missing_and_malformed_fields(cfg, mode, field, status, capsys):
    assert google_check.main([], config=cfg) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["auth_mode"] == mode and report["ready"] is False and report["fields"][field] == status


def test_read_verification_uses_fixed_read_only_endpoint_and_discards_events(capsys):
    def events(request):
        assert request.method == "GET"
        return httpx.Response(200, json={"kind": "calendar#events", "items": [{"summary": "sentinel-event"}]})
    google = Google(calendar=events)
    assert google_check.main(["--verify-read"], config=config(), http=httpx.Client(
        transport=httpx.MockTransport(google))) == 0
    out = capsys.readouterr().out
    report = json.loads(out)
    assert report["read_check"] == "read_ok" and report["write_verified"] is False
    assert any("does not prove event write permission" in note for note in report["notes"])
    assert google.methods() == [("POST", "oauth2.googleapis.com"), ("GET", "www.googleapis.com")]
    read = google.requests[1]
    assert read.url.raw_path.split(b"?")[0].decode() == f"/calendar/v3/calendars/{CALENDAR_ID.replace('@', '%40')}/events"
    assert read.url.params["maxResults"] == "1"
    assert not any(value in out for value in ("sentinel", SECRET, REFRESH, "access-1"))


@pytest.mark.parametrize("token, status, expected", [
    (None, 403, "forbidden"), (None, 404, "calendar_not_found"), (None, 500, "provider_error"),
    (lambda n: httpx.Response(400, json={"error": "invalid_grant"}), None, "token_refresh_failed"),
])
def test_read_verification_failures_are_reported_safely(token, status, expected, capsys):
    google = Google(token=token, calendar=lambda r: httpx.Response(status, text="sentinel-provider-body"))
    assert google_check.main(["--verify-read"], config=config(), http=httpx.Client(
        transport=httpx.MockTransport(google))) == 1
    out = capsys.readouterr().out
    assert json.loads(out)["read_check"] == expected and "sentinel" not in out
    assert all(r.method == "GET" for r in google.requests if r.url.host == "www.googleapis.com")


def test_read_verification_is_skipped_when_configuration_is_not_ready(capsys):
    no_network = httpx.Client(transport=httpx.MockTransport(lambda r: pytest.fail("network")))
    assert google_check.main(["--verify-read"], config=config(refresh=False), http=no_network) == 1
    assert json.loads(capsys.readouterr().out)["read_check"] == "skipped"
