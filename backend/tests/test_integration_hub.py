"""Real connector request formatting with in-process provider fakes; no live sends."""
import json
import smtplib
import ssl
import sys
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs

import httpx
import pytest
from pydantic import BaseModel, ConfigDict, SecretStr

from app.integrations import ConnectorError, IntegrationHub
from voice_connector_sdk import API_VERSION, ConnectorManifest

EXAMPLE_PLUGIN = Path(__file__).resolve().parents[1] / "connector_sdk" / "examples" / "checklist_preview"


def config(**kw):
    return SimpleNamespace(smtp_host=None, smtp_port=587, smtp_username=None, smtp_password=None,
        smtp_from=None, smtp_starttls=True, twilio_account_sid="AC" + "a" * 32,
        twilio_auth_token=SecretStr("not-live"), twilio_from="+12025550102", google_calendar_id="primary",
        google_calendar_access_token=SecretStr("not-live"), microsoft_calendar_access_token=SecretStr("not-live"),
        integration_timeout_seconds=2, integration_plugin_modules=[], **kw)


def payload(connector="sandbox.message", **kw):
    return {"connector_id": connector, "recipient": "+12025550101", "body": "Appointment reminder", "consent": True, **kw}


def client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def calendar(connector="google.calendar", **kw):
    data = payload(connector, recipient="configured-calendar", appointment_id="APT-00001",
                   start_time="2027-01-04T09:00:00-05:00", end_time="2027-01-04T09:30:00-05:00")
    return {**data, **kw}


def test_catalog_and_sandbox_never_claim_external_delivery_or_expose_credentials():
    hub = IntegrationHub(config(), client(lambda r: pytest.fail("no sandbox network")))
    rows = hub.catalog()
    assert all(not r["configured"] for r in rows if r["id"] in ("clinical.erx", "mcp.unreviewed"))
    assert "not-live" not in json.dumps(rows) and all("license" in r and "destinations" in r for r in rows)
    a = hub.dispatch("sandbox.message", payload(), "task-1:revision-1")
    assert a == hub.dispatch("sandbox.message", payload(), "task-1:revision-1")
    assert a["status"] == "sandboxed" and "No external message" in a["summary"]


@pytest.mark.parametrize("connector", ["unknown", "https://foreign.test", "clinical.erx", "mcp.unreviewed", "smtp.email"])
def test_unsupported_and_unconfigured_connectors_are_not_dispatched(connector):
    with pytest.raises(ConnectorError, match="unavailable or not configured"):
        IntegrationHub(config(), client(lambda r: pytest.fail("no unauthorized network"))).dispatch(connector, payload(), "task-1")


def test_consent_schema_and_connector_mismatch_fail_before_network():
    hub = IntegrationHub(config(), client(lambda r: pytest.fail("no unauthorized network")))
    for data in [payload("twilio.sms", consent=False), payload(), {**payload("twilio.sms"), "prescriber_signature": "forged"}]:
        with pytest.raises(ConnectorError):
            hub.dispatch("twilio.sms", data, "task-1")
    for key in ["", "contains\nnewline", "x" * 201]:
        with pytest.raises(ConnectorError, match="idempotency key"):
            hub.dispatch("sandbox.message", payload(), key)


def test_twilio_wire_format_and_acceptance_are_explicit():
    requests = []
    def respond(request):
        requests.append(request)
        return httpx.Response(201, json={"sid": "SM-test", "status": "queued", "body": "private echo"})
    result = IntegrationHub(config(), client(respond)).dispatch("twilio.sms", payload("twilio.sms"), "task-1")
    r = requests[0]
    assert r.url.host == "api.twilio.com" and r.url.path.endswith("/Messages.json")
    assert r.headers["Authorization"].startswith("Basic ") and parse_qs(r.content.decode())["To"] == ["+12025550101"]
    assert result["status"] == "accepted" and "delivery is not confirmed" in result["summary"]
    assert "private echo" not in json.dumps(result)


@pytest.mark.parametrize("status,uncertain", [(400, False), (401, False), (429, False), (500, True), (302, True)])
def test_errors_are_safe_and_redirects_never_followed(status, uncertain):
    requests = []
    def respond(request):
        requests.append(request)
        return httpx.Response(status, json={"error": "patient Maria 1978-03-14"}, headers={"Location": "https://foreign.test"})
    with pytest.raises(ConnectorError) as failure:
        IntegrationHub(config(), client(respond)).dispatch("twilio.sms", payload("twilio.sms"), "task-1")
    assert failure.value.uncertain is uncertain and len(requests) == 1
    assert "Maria" not in str(failure.value) and "1978" not in str(failure.value)


@pytest.mark.parametrize("error,uncertain", [(httpx.ReadTimeout, True), (httpx.ConnectError, False)])
def test_network_failures_are_not_retried(error, uncertain):
    calls = []
    def respond(request):
        calls.append(request)
        raise error("private provider error", request=request)
    with pytest.raises(ConnectorError) as failure:
        IntegrationHub(config(), client(respond)).dispatch("twilio.sms", payload("twilio.sms"), "task-1")
    assert failure.value.uncertain is uncertain and len(calls) == 1 and "private provider" not in str(failure.value)


def test_delivered_is_used_only_for_explicit_provider_delivery():
    hub = IntegrationHub(config(), client(lambda r: httpx.Response(201, json={"sid": "SM-test", "status": "delivered"})))
    assert hub.dispatch("twilio.sms", payload("twilio.sms"), "task-1")["status"] == "delivered"


def test_invalid_phone_numbers_and_timeout_configuration_are_refused():
    hub = IntegrationHub(config(), client(lambda r: pytest.fail("invalid input")))
    with pytest.raises(ConnectorError, match="E.164"):
        hub.dispatch("twilio.sms", payload("twilio.sms", recipient="12345"), "task-1")
    hub.config.integration_timeout_seconds = 0
    with pytest.raises(ConnectorError, match="timeout"):
        hub.dispatch("twilio.sms", payload("twilio.sms"), "task-1")


class FakeSMTP:
    calls = []
    fail_send = False
    def __init__(self, host, port, timeout):
        self.calls.append((host, port, timeout))
    def ehlo(self):
        self.calls.append("ehlo")
    def starttls(self, *, context):
        assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname
        self.calls.append("starttls")
    def login(self, username, password):
        self.calls.append("login")
    def send_message(self, message, *, from_addr, to_addrs):
        assert from_addr == "office@clinic.test" and to_addrs == ["patient@example.test"]
        assert message["Message-ID"].endswith("@voice-agent.invalid>")
        self.calls.append("send")
        if self.fail_send:
            raise TimeoutError("lost response")
        return {}
    def quit(self):
        raise smtplib.SMTPServerDisconnected("quit response lost after accepted send")
    def close(self):
        self.calls.append("close")


def smtp_hub(monkeypatch):
    cfg = config()
    cfg.smtp_host, cfg.smtp_from = "smtp.clinic.test", "office@clinic.test"
    cfg.smtp_username, cfg.smtp_password = "office", SecretStr("not-live")
    monkeypatch.setattr("app.integrations.hub.smtplib.SMTP", FakeSMTP)
    FakeSMTP.calls, FakeSMTP.fail_send = [], False
    return IntegrationHub(cfg)


def test_smtp_tls_acceptance_and_safe_teardown(monkeypatch):
    hub = smtp_hub(monkeypatch)
    result = hub.dispatch("smtp.email", payload("smtp.email", recipient="patient@example.test"), "task-1")
    assert result["status"] == "accepted" and FakeSMTP.calls[1:5] == ["ehlo", "starttls", "ehlo", "login"]
    assert FakeSMTP.calls[-1] == "close"
    FakeSMTP.fail_send = True
    with pytest.raises(ConnectorError) as failure:
        hub.dispatch("smtp.email", payload("smtp.email", recipient="patient@example.test"), "task-2")
    assert failure.value.uncertain is True


def test_smtp_plaintext_and_header_injection_are_refused(monkeypatch):
    hub = smtp_hub(monkeypatch)
    hub.config.smtp_starttls = False
    with pytest.raises(ConnectorError, match="not configured"):
        hub.dispatch("smtp.email", payload("smtp.email", recipient="patient@example.test"), "task-1")
    hub.config.smtp_starttls = True
    with pytest.raises(ConnectorError, match="valid sender and recipient"):
        hub.dispatch("smtp.email", payload("smtp.email", recipient="patient@example.test\r\nBcc: other@example.test"), "task-1")
    assert "send" not in FakeSMTP.calls


def test_google_private_mirror_and_duplicate_reconciliation():
    calls, event = [], []
    def respond(request):
        calls.append(request)
        if request.method == "POST":
            if event:
                return httpx.Response(409)
            event.append(json.loads(request.content))
            return httpx.Response(201, json=event[0])
        return httpx.Response(200, json=event[0])
    hub = IntegrationHub(config(), client(respond))
    data = calendar(body="private details must stay out of the mirror")
    first = hub.dispatch("google.calendar", data, "task-1")
    assert first == hub.dispatch("google.calendar", data, "task-1")
    assert [r.method for r in calls] == ["POST", "POST", "GET"]
    assert calls[0].url.params["sendUpdates"] == "none"
    assert event[0]["visibility"] == "private" and "attendees" not in event[0] and "private details" not in json.dumps(event)


def test_calendar_invalid_dates_destinations_and_conflicting_duplicates_are_refused():
    hub = IntegrationHub(config(), client(lambda r: pytest.fail("invalid calendar payload")))
    for data in [calendar(start_time=None), calendar(start_time="2027-01-04T09:00"), calendar(recipient="patient@example.test"), calendar(appointment_id=None)]:
        with pytest.raises(ConnectorError):
            hub.dispatch("google.calendar", data, "task-1")
    hub = IntegrationHub(config(), client(lambda r: httpx.Response(409) if r.method == "POST" else httpx.Response(200, json={"id": "wrong"})))
    with pytest.raises(ConnectorError) as failure:
        hub.dispatch("google.calendar", calendar(), "task-1")
    assert failure.value.uncertain is True


def test_microsoft_mirror_uses_utc_no_invites_and_stable_transaction_id():
    calls = []
    def respond(request):
        calls.append(request)
        body = json.loads(request.content)
        for field in ("start", "end"):
            body[field]["dateTime"] += ".0000000"
        return httpx.Response(201, json={"id": "graph-event", **body})
    hub = IntegrationHub(config(), client(respond))
    result = hub.dispatch("microsoft.calendar", calendar("microsoft.calendar"), "task-1")
    hub.dispatch("microsoft.calendar", calendar("microsoft.calendar"), "task-1")
    a, b = [json.loads(r.content) for r in calls]
    assert a["transactionId"] == b["transactionId"]
    assert a["start"] == {"dateTime": "2027-01-04T14:00:00", "timeZone": "UTC"}
    assert "attendees" not in a and "body" not in a and calls[0].url == "https://graph.microsoft.com/v1.0/me/events"
    assert result["status"] == "accepted"


class PluginInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    body: str


def manifest(**kw):
    return ConnectorManifest(api_version=API_VERSION, id="sandbox.custom", name="Custom preview", description="Reviewed local preview",
                             operations=("preview",), permissions=(), data_categories=("message_content",), license="MIT", **kw)


def test_reviewed_extension_schema_receipt_and_shadowing():
    hub = IntegrationHub(config())
    handler = lambda data, key: {"provider": "custom", "external_id": key, "status": "sandboxed", "summary": "Preview only"}
    hub.register(manifest(), handler, PluginInput, configured=True)
    assert hub.dispatch("sandbox.custom", {"body": "hello"}, "task-1")["status"] == "sandboxed"
    assert next(r for r in hub.catalog() if r["id"] == "sandbox.custom")["input_schema"]
    with pytest.raises(ConnectorError, match="schema"):
        hub.dispatch("sandbox.custom", {"body": "hello", "extra": "not allowed"}, "task-1")
    with pytest.raises(ValueError, match="shadow"):
        hub.register(manifest(), handler, PluginInput, configured=True)
    with pytest.raises(ValueError, match="shadow"):
        hub.register(manifest().model_copy(update={"id": "clinical.erx"}), handler, PluginInput, configured=True)
    unavailable = IntegrationHub(config())
    unavailable.register(manifest(), handler, PluginInput)
    with pytest.raises(ConnectorError, match="not been configured"):
        unavailable.dispatch("sandbox.custom", {"body": "hello"}, "task-1")


def test_sandbox_plugin_cannot_claim_delivery_and_provider_failures_are_safe():
    hub = IntegrationHub(config())
    hub.register(manifest(), lambda data, key: {"provider": "custom", "external_id": key, "status": "delivered", "summary": "unsafe claim"}, PluginInput, configured=True)
    with pytest.raises(ConnectorError, match="invalid receipt"):
        hub.dispatch("sandbox.custom", {"body": "hello"}, "task-1")


def test_only_operator_configured_installed_plugin_modules_load(monkeypatch):
    def register(hub):
        hub.register(manifest(), lambda data, key: {"provider": "custom", "external_id": key, "status": "sandboxed", "summary": "Preview"}, PluginInput, configured=True)
    monkeypatch.setitem(sys.modules, "reviewed_connector", SimpleNamespace(register_integrations=register))
    cfg = config()
    cfg.integration_plugin_modules = ["reviewed_connector"]
    assert IntegrationHub(cfg).dispatch("sandbox.custom", {"body": "hello"}, "task-1")["status"] == "sandboxed"
    for modules in [["https://foreign.test"], ["../file.py"], ["definitely_missing_reviewed_connector"]]:
        cfg.integration_plugin_modules = modules
        with pytest.raises(ValueError):
            IntegrationHub(cfg)


def test_microsoft_mismatched_receipt_is_not_accepted():
    hub = IntegrationHub(config(), client(lambda r: httpx.Response(201, json={"id": "different-event"})))
    with pytest.raises(ConnectorError) as failure:
        hub.dispatch("microsoft.calendar", calendar("microsoft.calendar"), "task-1")
    assert failure.value.uncertain is True


def test_packaged_example_connector_loads_without_a_core_dispatch_change(monkeypatch):
    monkeypatch.syspath_prepend(str(EXAMPLE_PLUGIN))
    cfg = config()
    cfg.integration_plugin_modules = ["checklist_preview"]
    hub = IntegrationHub(cfg, client(lambda r: pytest.fail("Example preview cannot make a network request")))
    result = hub.dispatch("sandbox.checklist", payload("sandbox.checklist"), "task-1")
    assert result["status"] == "sandboxed" and result["provider"] == "sandbox.checklist"


def test_communication_plugin_registration_cannot_enable_clinical_ordering():
    hub = IntegrationHub(config())
    clinical = manifest().model_copy(update={"operations": ("clinical.prescription.transmit",)})
    with pytest.raises(ValueError, match="separate enrolled provider"):
        hub.register(clinical, lambda data, key: {}, PluginInput, configured=True)
