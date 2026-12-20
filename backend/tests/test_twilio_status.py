"""Twilio delivery callbacks: signature verified against the configured URL, replays harmless, never
backwards, failures visible to staff, nothing revealed or logged."""

import logging
from urllib.parse import urlencode

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from twilio.request_validator import RequestValidator

from app.core.checks import config_errors
from app.core.config import Settings, settings
from app.integrations.hub import IntegrationHub
from app.integrations.twilio_webhook import compute_signature
from app.main import app
from app.workflows.models import Actor
from app.workflows.service import WorkflowService

TOKEN = "twilio-auth-token-for-tests"
URL = "https://clinic.test/api/webhooks/twilio/status"
SID = "SM" + "a" * 32
PHONE = "+15550100101"
client = TestClient(app)


class TwilioHub:
    def dispatch(self, connector_id, payload, idempotency_key):
        return {"provider": "twilio", "external_id": SID, "status": "accepted",
                "summary": "The SMS provider accepted the request; delivery is not confirmed."}


@pytest.fixture
def sent(db, monkeypatch):
    """A consented, approved SMS that Twilio accepted, and the callback route switched on."""
    monkeypatch.setattr(settings, "database_path", str(db))
    monkeypatch.setattr(settings, "twilio_status_callback_url", URL)
    monkeypatch.setattr(settings, "twilio_auth_token", SecretStr(TOKEN))
    service = WorkflowService(db, clinic_id=settings.clinic_id, hub=TwilioHub())
    operator = Actor(id="op", clinic_id=settings.clinic_id, role="operator")
    task = service.submit(operator, "communication", {"recipient": PHONE, "body": "Visit reminder", "consent": True})
    task = service.decide(operator, task.id, task.revision)
    task = service.execute(operator, task.id, task.revision)
    assert task.status == "completed" and task.receipt["status"] == "accepted"
    return service, operator, task.id


def post(status: str, sid: str = SID, token: str = TOKEN, **extra):
    params = {"MessageSid": sid, "MessageStatus": status, "To": PHONE, "AccountSid": "AC" + "b" * 32, **extra}
    signature = compute_signature(token, URL, params.items())
    return client.post("/webhooks/twilio/status", content=urlencode(params),
                       headers={"Content-Type": "application/x-www-form-urlencoded", "X-Twilio-Signature": signature})


def detail(sent):
    service, operator, task_id = sent
    return service.get(operator, task_id)


def test_signature_matches_twilios_own_validator():
    cases = [{"MessageSid": SID, "MessageStatus": "delivered"},
             {"b": "2", "a": "1", "Body": "Grüße, 9 AM"}, {}]
    for params in cases:
        ours = compute_signature(TOKEN, URL, params.items())
        assert ours == RequestValidator(TOKEN).compute_signature(URL, params)
    class MultiDict(dict):  # the getall() interface the SDK uses for repeated names (Flask's MultiDict)
        def getall(self, name):
            return self[name]

    repeated = [("x", "2"), ("x", "1"), ("a", "z")]
    assert compute_signature(TOKEN, URL, repeated) == RequestValidator(TOKEN).compute_signature(
        URL, MultiDict(x=["2", "1"], a=["z"]))


def test_verified_delivery_updates_the_receipt_once(sent):
    assert post("sent").status_code == 200
    assert post("delivered").status_code == 200
    assert post("delivered").status_code == 200  # Twilio retry or replay
    task = detail(sent)
    assert task.receipt["status"] == "delivered" and task.receipt["delivery_status"] == "delivered"
    actions = [e.action for e in task.events]
    assert actions.count("delivery_delivered") == 1 and actions.count("delivery_sent") == 1


def test_late_older_status_never_moves_it_back(sent):
    post("delivered")
    post("sent")  # out of order: arrived after delivered
    task = detail(sent)
    assert task.receipt["status"] == "delivered" and "delivery_status_ignored" in [e.action for e in task.events]


def test_undelivered_marks_the_task_failed_for_staff(sent):
    assert post("undelivered", ErrorCode="30003").status_code == 200
    task = detail(sent)
    assert task.status == "failed" and task.receipt["status"] == "failed"
    assert any(e.action == "delivery_undelivered" and "30003" in e.note for e in task.events)
    post("delivered")  # a terminal status after another terminal one changes nothing
    assert detail(sent).status == "failed"


def test_bad_signatures_and_foreign_algorithms_are_refused(sent):
    assert post("delivered", token="wrong-token").status_code == 403
    params = {"MessageSid": SID, "MessageStatus": "delivered"}
    signed = compute_signature(TOKEN, "https://attacker.test/hook", params.items())  # signed for another URL
    response = client.post("/webhooks/twilio/status", content=urlencode(params), headers={
        "Content-Type": "application/x-www-form-urlencoded", "X-Twilio-Signature": signed})
    assert response.status_code == 403
    response = client.post("/webhooks/twilio/status", content=urlencode(params), headers={
        "Content-Type": "application/x-www-form-urlencoded",
        "X-Twilio-Signature": compute_signature(TOKEN, URL, params.items()),
        "X-Twilio-Webhooks-Signature-Settings": "key=webhooks_sharedkey_x,algorithm=HMAC_SHA256"})
    assert response.status_code == 403
    assert detail(sent).receipt["status"] == "accepted"


def test_unknown_message_reveals_nothing_and_logs_no_phone(sent, caplog):
    with caplog.at_level(logging.DEBUG):
        assert post("delivered", sid="SM" + "f" * 32).status_code == 200
        post("delivered", token="wrong")
    assert PHONE not in caplog.text and SID not in caplog.text


def test_route_is_off_without_a_configured_callback_url(sent, monkeypatch):
    monkeypatch.setattr(settings, "twilio_status_callback_url", None)
    assert post("delivered").status_code == 404


def test_sms_asks_for_callbacks_only_when_configured():
    sent_requests = []

    def twilio(request):
        sent_requests.append(request)
        return httpx.Response(201, json={"sid": SID, "status": "queued"})

    def send(callback):
        config = Settings(twilio_account_sid="AC" + "c" * 32, twilio_auth_token="t", twilio_from="+15550100100",
                          twilio_status_callback_url=callback)
        hub = IntegrationHub(config, http=httpx.Client(transport=httpx.MockTransport(twilio)))
        hub.dispatch("twilio.sms", {"recipient": PHONE, "body": "Visit reminder", "consent": True,
                                    "connector_id": "twilio.sms"}, "key-1")
        return sent_requests[-1].content.decode()

    assert "StatusCallback=" + urlencode({"": URL})[1:] in send(URL)
    assert "StatusCallback" not in send(None)


def test_callback_url_settings_are_validated():
    assert any("https://" in e for e in config_errors(Settings(twilio_status_callback_url="http://x.test/h",
                                                                twilio_auth_token="t")))
    assert any("TWILIO_AUTH_TOKEN" in e for e in config_errors(Settings(twilio_status_callback_url=URL)))
