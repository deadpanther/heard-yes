"""Reviewed connectors that post one approved message to an operator-configured webhook.

slack.webhook posts to one Slack incoming webhook. webhook.signed posts a signed JSON event to one
endpoint, for automation tools and your own services. Both import only the public SDK and httpx.

Destinations and secrets come from the server's process environment. Nothing in a message, a
caller's words or a model's output can choose where a request goes. Enable the package by adding
"webhook_connectors" to the host's INTEGRATION_PLUGIN_MODULES.
"""

import base64
import binascii
import hashlib
import hmac
import json
import os
import re
import time
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import Literal
from urllib.parse import urlsplit

import httpx

from voice_connector_sdk import (
    API_VERSION, CommunicationPayload, ConnectorFailure, ConnectorManifest, ConnectorRegistry,
)

__version__ = "1.0.0"

SLACK_ID = "slack.webhook"
SIGNED_ID = "webhook.signed"
RECIPIENT = "configured-webhook"

SLACK_MANIFEST = ConnectorManifest(
    api_version=API_VERSION, id=SLACK_ID, name="Slack channel",
    description="Posts one approved message to the channel of the configured Slack incoming webhook. "
                "Acceptance does not confirm that anyone read it.",
    operations=("message.send",), permissions=("workflow.communication.send",),
    data_categories=("message_content",), destinations=("https://hooks.slack.com",), license="MIT", sandbox=False)

SIGNED_MANIFEST = ConnectorManifest(
    api_version=API_VERSION, id=SIGNED_ID, name="Signed webhook",
    description="Posts one approved message as a signed JSON event to the configured endpoint. "
                "What the receiver does with it is outside this application.",
    operations=("message.send",), permissions=("workflow.communication.send",),
    data_categories=("message_content", "appointment_time", "appointment_reference"),
    destinations=("operator-configured HTTPS endpoint",), license="MIT", sandbox=False)


class SlackMessage(CommunicationPayload):
    connector_id: Literal["slack.webhook"] = SLACK_ID
    recipient: Literal["configured-webhook"] = RECIPIENT


class SignedWebhookEvent(CommunicationPayload):
    connector_id: Literal["webhook.signed"] = SIGNED_ID
    recipient: Literal["configured-webhook"] = RECIPIENT


_SLACK_URL = re.compile(r"https://hooks\.slack\.com/services/[A-Za-z0-9_/-]{10,200}\Z")


def slack_url(environ: Mapping[str, str]) -> str | None:
    """The configured incoming-webhook URL, or None unless it is exactly a hooks.slack.com service URL."""
    url = environ.get("SLACK_WEBHOOK_URL", "")
    return url if _SLACK_URL.fullmatch(url) else None


def signed_endpoint(environ: Mapping[str, str]) -> str | None:
    """The configured endpoint. HTTPS only, unless SIGNED_WEBHOOK_ALLOW_HTTP=true for a private network."""
    url = environ.get("SIGNED_WEBHOOK_URL", "")
    schemes = ("https", "http") if environ.get("SIGNED_WEBHOOK_ALLOW_HTTP", "").lower() == "true" else ("https",)
    try:
        parts = urlsplit(url)
        host = parts.hostname
    except ValueError:
        return None
    if parts.scheme not in schemes or not host or parts.username or parts.password or parts.fragment \
            or not 0 < len(url) <= 2000 or any(ord(c) < 33 or ord(c) > 126 for c in url):
        return None
    return url


def signing_key(environ: Mapping[str, str]) -> bytes | None:
    """The key from SIGNED_WEBHOOK_SECRET: 'whsec_' plus base64 of 24 to 64 random bytes."""
    raw = environ.get("SIGNED_WEBHOOK_SECRET", "")
    if not raw.startswith("whsec_"):
        return None
    try:
        key = base64.b64decode(raw[6:], validate=True)
    except (binascii.Error, ValueError):
        return None
    return key if 24 <= len(key) <= 64 else None


def _timeout(environ: Mapping[str, str]) -> float:
    try:
        value = float(environ.get("INTEGRATION_TIMEOUT_SECONDS", "10"))
    except ValueError:
        return 10.0
    return value if 0 < value <= 120 else 10.0


def _post(transport: httpx.BaseTransport | None, url: str, timeout: float, **request) -> httpx.Response:
    """One attempt, no redirects, no proxy from the environment. Never retried here or by the host."""
    try:
        with httpx.Client(transport=transport, follow_redirects=False, trust_env=False) as client:
            response = client.post(url, timeout=timeout, **request)
    except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout):
        raise ConnectorFailure(uncertain=False) from None  # the request never left
    except httpx.HTTPError:
        raise ConnectorFailure() from None  # sent or partly sent; the outcome is unknown
    status = response.status_code
    if status >= 300:
        # A 4xx is the receiver refusing the request. A redirect, 408 or 5xx may hide a processed one.
        raise ConnectorFailure(uncertain=status >= 500 or status == 408 or status < 400)
    return response


def _reference(prefix: str, idempotency_key: str) -> str:
    return prefix + hashlib.sha256(idempotency_key.encode()).hexdigest()[:32]


def _slack_text(value: str) -> str:
    # Slack reads <...> as mentions and links. Escaping keeps approved text literal.
    return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def slack_handler(url: str, timeout: float, transport: httpx.BaseTransport | None = None) -> Callable[[dict, str], dict]:
    def send(payload: dict, idempotency_key: str) -> dict:
        text = f"*{_slack_text(payload['subject'])}*\n{_slack_text(payload['body'])}"
        response = _post(transport, url, timeout, json={"text": text})
        if response.text.strip() != "ok":
            raise ConnectorFailure()
        return {"provider": "slack", "external_id": _reference("slack-", idempotency_key), "status": "accepted",
                "summary": "Slack accepted the message for the configured channel. That does not confirm anyone read it."}
    return send


def signed_handler(url: str, key: bytes, timeout: float, transport: httpx.BaseTransport | None = None,
                   clock: Callable[[], float] = time.time) -> Callable[[dict, str], dict]:
    def send(payload: dict, idempotency_key: str) -> dict:
        event_id, now = _reference("evt_", idempotency_key), int(clock())
        data = {name: payload[name] for name in ("subject", "body", "appointment_id", "start_time", "end_time", "timezone")
                if payload.get(name) is not None}
        body = json.dumps({"type": "communication.approved", "data": data,
                           "timestamp": datetime.fromtimestamp(now, UTC).isoformat().replace("+00:00", "Z")},
                          separators=(",", ":"), sort_keys=True, ensure_ascii=False).encode()
        _post(transport, url, timeout, content=body, headers={
            "content-type": "application/json", "user-agent": f"webhook-connectors/{__version__}",
            "webhook-id": event_id, "webhook-timestamp": str(now),
            "webhook-signature": "v1," + sign(key, event_id, now, body)})
        return {"provider": "webhook", "external_id": event_id, "status": "accepted",
                "summary": "The configured endpoint accepted the event. What it does next is outside this application."}
    return send


def sign(key: bytes, event_id: str, timestamp: int, body: bytes) -> str:
    """Base64 HMAC-SHA256 over '<id>.<timestamp>.<body>', the Standard Webhooks v1 scheme."""
    return base64.b64encode(hmac.new(key, f"{event_id}.{timestamp}.".encode() + body, hashlib.sha256).digest()).decode()


def _unconfigured(payload: dict, idempotency_key: str) -> dict:
    raise ConnectorFailure(uncertain=False)  # the host refuses an unconfigured connector before this runs


def register_integrations(registry: ConnectorRegistry, *, environ: Mapping[str, str] | None = None,
                          transport: httpx.BaseTransport | None = None,
                          clock: Callable[[], float] = time.time) -> None:
    """The host calls register_integrations(registry). The keyword arguments exist for offline tests."""
    env = os.environ if environ is None else environ
    timeout = _timeout(env)
    slack = slack_url(env)
    registry.register(SLACK_MANIFEST, slack_handler(slack, timeout, transport) if slack else _unconfigured,
                      SlackMessage, configured=slack is not None)
    endpoint, key = signed_endpoint(env), signing_key(env)
    ready = endpoint is not None and key is not None
    registry.register(SIGNED_MANIFEST, signed_handler(endpoint, key, timeout, transport, clock) if ready else _unconfigured,
                      SignedWebhookEvent, configured=ready)
