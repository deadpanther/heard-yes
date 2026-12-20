"""Twilio webhook signatures (https://www.twilio.com/docs/usage/webhooks/webhooks-security).

X-Twilio-Signature = Base64(HMAC-SHA1(Auth Token, URL + every POST parameter sorted by name, each
as name + value; repeated names contribute their sorted distinct values)). This mirrors the
official SDK's RequestValidator.compute_signature; tests cross-check against the SDK itself.

The URL is the callback URL we configured and sent as StatusCallback, never one rebuilt from the
request (Host or X-Forwarded-* headers can be forged, and the gateway rewrites them). Signatures
carry no timestamp, so replays are made harmless by the receiver (idempotent, forward-only status).
The newer shared-key HMAC-SHA256 scheme (X-Twilio-Webhooks-Signature-Settings) is not supported.
"""

import base64
import hashlib
import hmac
from collections.abc import Iterable

SIGNATURE_HEADER = "X-Twilio-Signature"
SETTINGS_HEADER = "X-Twilio-Webhooks-Signature-Settings"


def compute_signature(auth_token: str, url: str, params: Iterable[tuple[str, str]]) -> str:
    values: dict[str, set[str]] = {}
    for name, value in params:
        values.setdefault(name, set()).add(value)
    data = url + "".join(name + value for name in sorted(values) for value in sorted(values[name]))
    return base64.b64encode(hmac.new(auth_token.encode(), data.encode(), hashlib.sha1).digest()).decode()


def valid_signature(auth_token: str, url: str, params: Iterable[tuple[str, str]], signature: str) -> bool:
    return bool(signature) and hmac.compare_digest(compute_signature(auth_token, url, params), signature)
