"""Offline tests with an in-process fake transport. No webhook is contacted and no secret is real."""

import base64
import hashlib
import hmac
import json

import httpx
import pytest
from pydantic import ValidationError

from voice_connector_sdk import ConnectorFailure, validate_receipt
from voice_connector_sdk.testing import RecordingRegistry, check_plugin

import webhook_connectors as wc

SLACK = "https://hooks.slack.com/services/T00000000/B00000000/" + "x" * 24
KEY = bytes(range(32))
SECRET = "whsec_" + base64.b64encode(KEY).decode()
ENV = {"SLACK_WEBHOOK_URL": SLACK, "SIGNED_WEBHOOK_URL": "https://automation.example.test/hooks/front-desk",
       "SIGNED_WEBHOOK_SECRET": SECRET}
MESSAGE = {"recipient": "configured-webhook", "subject": "Callback queue alert",
           "body": "Ticket ESC-0001 (urgent) needs staff attention.", "consent": True}


def plugin(handler=None, environ=ENV, clock=lambda: 1_800_000_000):
    """Register against a recording registry. handler answers every request the connectors make."""
    registry = RecordingRegistry()
    transport = httpx.MockTransport(handler or (lambda request: pytest.fail("No request was expected")))
    wc.register_integrations(registry, environ=environ, transport=transport, clock=clock)
    return registry.connectors


def call(connectors, connector_id, key="clinic:task-1:hash", **fields):
    registration = connectors[connector_id]
    parsed = registration.input_model.model_validate({"connector_id": connector_id, **MESSAGE, **fields})
    return validate_receipt(registration.manifest, registration.handler(parsed.model_dump(mode="json"), key))


def test_registration_conforms_and_is_unavailable_until_configured():
    samples = {wc.SLACK_ID: ({"connector_id": wc.SLACK_ID, **MESSAGE},
                             {"provider": "slack", "external_id": "slack-1", "status": "accepted", "summary": "Accepted"}),
               wc.SIGNED_ID: ({"connector_id": wc.SIGNED_ID, **MESSAGE},
                              {"provider": "webhook", "external_id": "evt_1", "status": "accepted", "summary": "Accepted"})}
    configured = check_plugin(lambda registry: wc.register_integrations(registry, environ=ENV), samples)
    assert all(row.configured is True and row.manifest.sandbox is False for row in configured.values())
    empty = check_plugin(lambda registry: wc.register_integrations(registry, environ={}), samples)
    assert all(row.configured is False for row in empty.values())
    with pytest.raises(ConnectorFailure) as failure:
        empty[wc.SLACK_ID].handler(MESSAGE, "task-1")
    assert failure.value.uncertain is False


@pytest.mark.parametrize("url", [
    "", "http://hooks.slack.com/services/T00000000/B00000000/" + "x" * 24, "https://hooks.slack.com.evil.test/services/T0/B0/" + "x" * 24,
    "https://evil.test/services/T00000000/B00000000/" + "x" * 24, SLACK + "?next=https://evil.test", SLACK + "\n"])
def test_slack_accepts_only_a_slack_service_webhook_url(url):
    assert wc.slack_url({"SLACK_WEBHOOK_URL": url}) is None
    assert plugin(environ={"SLACK_WEBHOOK_URL": url})[wc.SLACK_ID].configured is False


def test_slack_posts_escaped_text_once_to_the_configured_webhook():
    seen = []

    def slack(request):
        seen.append(request)
        return httpx.Response(200, text="ok")

    receipt = call(plugin(slack), wc.SLACK_ID, subject="A&B <!channel>", body="See <https://evil.test|here> & reply")
    assert len(seen) == 1 and str(seen[0].url) == SLACK and seen[0].method == "POST"
    assert json.loads(seen[0].content) == {
        "text": "*A&amp;B &lt;!channel&gt;*\nSee &lt;https://evil.test|here&gt; &amp; reply"}
    assert receipt.status == "accepted" and receipt.provider == "slack"
    assert receipt.external_id == "slack-" + hashlib.sha256(b"clinic:task-1:hash").hexdigest()[:32]
    assert "hooks.slack.com" not in receipt.model_dump_json() and "xxxx" not in receipt.model_dump_json()


@pytest.mark.parametrize("response,uncertain", [
    (httpx.Response(400, text="invalid_payload"), False), (httpx.Response(403, text="action_prohibited"), False),
    (httpx.Response(404, text="no_service"), False), (httpx.Response(410, text="channel_is_archived"), False),
    (httpx.Response(429, text="rate_limited"), False), (httpx.Response(408), True), (httpx.Response(500), True),
    (httpx.Response(302, headers={"location": "https://evil.test"}), True), (httpx.Response(200, text="<html>proxy</html>"), True)])
def test_slack_refusals_are_definite_and_ambiguous_results_are_uncertain(response, uncertain):
    calls = []

    def slack(request):
        calls.append(request)
        return response

    with pytest.raises(ConnectorFailure) as failure:
        call(plugin(slack), wc.SLACK_ID)
    assert failure.value.uncertain is uncertain and len(calls) == 1
    assert "hooks.slack.com" not in str(failure.value) and "invalid_payload" not in str(failure.value)


@pytest.mark.parametrize("error,uncertain", [
    (httpx.ConnectError("refused"), False), (httpx.ConnectTimeout("slow"), False), (httpx.PoolTimeout("busy"), False),
    (httpx.ReadTimeout("slow"), True), (httpx.WriteError("reset"), True), (httpx.RemoteProtocolError("bad"), True)])
@pytest.mark.parametrize("connector_id", [wc.SLACK_ID, wc.SIGNED_ID])
def test_network_failures_are_never_retried(connector_id, error, uncertain):
    calls = []

    def broken(request):
        calls.append(request)
        raise error

    with pytest.raises(ConnectorFailure) as failure:
        call(plugin(broken), connector_id)
    assert failure.value.uncertain is uncertain and len(calls) == 1


def test_signed_webhook_sends_a_verifiable_event_with_a_stable_id():
    seen = []

    def receiver(request):
        seen.append(request)
        return httpx.Response(204)

    connectors = plugin(receiver)
    receipt = call(connectors, wc.SIGNED_ID, appointment_id="APT-00001", start_time="2027-01-04T09:00:00-05:00",
                   end_time="2027-01-04T09:30:00-05:00", timezone="America/New_York")
    request = seen[0]
    assert str(request.url) == ENV["SIGNED_WEBHOOK_URL"] and request.headers["content-type"] == "application/json"
    event_id = "evt_" + hashlib.sha256(b"clinic:task-1:hash").hexdigest()[:32]
    assert request.headers["webhook-id"] == event_id == receipt.external_id
    assert request.headers["webhook-timestamp"] == "1800000000"
    expected = base64.b64encode(hmac.new(KEY, f"{event_id}.1800000000.".encode() + request.content, hashlib.sha256).digest())
    assert request.headers["webhook-signature"] == "v1," + expected.decode()
    assert json.loads(request.content) == {"type": "communication.approved", "timestamp": "2027-01-15T08:00:00Z", "data": {
        "subject": MESSAGE["subject"], "body": MESSAGE["body"], "appointment_id": "APT-00001",
        "start_time": "2027-01-04T09:00:00-05:00", "end_time": "2027-01-04T09:30:00-05:00", "timezone": "America/New_York"}}
    assert b"consent" not in request.content and b"recipient" not in request.content
    again = call(connectors, wc.SIGNED_ID)
    assert again.external_id == event_id and seen[1].headers["webhook-id"] == event_id  # receivers can deduplicate
    assert call(connectors, wc.SIGNED_ID, key="clinic:task-2:hash").external_id != event_id
    assert SECRET not in receipt.model_dump_json() and "automation.example.test" not in receipt.model_dump_json()


@pytest.mark.parametrize("status,uncertain", [(400, False), (401, False), (404, False), (422, False), (408, True),
                                              (500, True), (503, True), (301, True)])
def test_signed_webhook_refusals_and_ambiguous_results(status, uncertain):
    with pytest.raises(ConnectorFailure) as failure:
        call(plugin(lambda request: httpx.Response(status, text="private receiver detail")), wc.SIGNED_ID)
    assert failure.value.uncertain is uncertain and "private" not in str(failure.value)


@pytest.mark.parametrize("environ", [
    {}, {"SIGNED_WEBHOOK_URL": ENV["SIGNED_WEBHOOK_URL"]}, {"SIGNED_WEBHOOK_SECRET": SECRET},
    {**ENV, "SIGNED_WEBHOOK_SECRET": "short"}, {**ENV, "SIGNED_WEBHOOK_SECRET": "whsec_" + base64.b64encode(b"x" * 23).decode()},
    {**ENV, "SIGNED_WEBHOOK_SECRET": "whsec_not base64!"}, {**ENV, "SIGNED_WEBHOOK_SECRET": base64.b64encode(KEY).decode()},
    {**ENV, "SIGNED_WEBHOOK_URL": "http://automation.example.test/hook"},
    {**ENV, "SIGNED_WEBHOOK_URL": "https://user:pass@automation.example.test/hook"},
    {**ENV, "SIGNED_WEBHOOK_URL": "https://automation.example.test/hook#fragment"},
    {**ENV, "SIGNED_WEBHOOK_URL": "ftp://automation.example.test/hook"}, {**ENV, "SIGNED_WEBHOOK_URL": "https:///hook"},
    {**ENV, "SIGNED_WEBHOOK_URL": "https://automation.example.test/a b"}])
def test_signed_webhook_stays_off_without_a_safe_url_and_a_strong_secret(environ):
    assert plugin(environ=environ)[wc.SIGNED_ID].configured is False


def test_plain_http_needs_an_explicit_opt_in():
    internal = {**ENV, "SIGNED_WEBHOOK_URL": "http://n8n:5678/webhook/front-desk"}
    assert plugin(environ=internal)[wc.SIGNED_ID].configured is False
    assert plugin(environ={**internal, "SIGNED_WEBHOOK_ALLOW_HTTP": "true"})[wc.SIGNED_ID].configured is True


@pytest.mark.parametrize("connector_id", [wc.SLACK_ID, wc.SIGNED_ID])
def test_a_message_cannot_choose_its_destination(connector_id):
    model = plugin()[connector_id].input_model
    for recipient in ("https://evil.test/hook", "#general", "+12025550101"):
        with pytest.raises(ValidationError):
            model.model_validate({"connector_id": connector_id, **MESSAGE, "recipient": recipient})
    with pytest.raises(ValidationError):
        model.model_validate({"connector_id": connector_id, **MESSAGE, "url": "https://evil.test/hook"})
