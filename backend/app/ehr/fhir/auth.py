"""SMART Backend Services (SMART App Launch v2.2): system-to-system OAuth for a FHIR server.

https://hl7.org/fhir/smart-app-launch/backend-services.html and client-confidential-asymmetric.html:
- Discovery: [base]/.well-known/smart-configuration -> token_endpoint.
- Token request (form POST): grant_type=client_credentials, scope, client_assertion_type=
  urn:ietf:params:oauth:client-assertion-type:jwt-bearer, client_assertion.
- client_assertion: a JWT signed RS384 (RSA key) or ES384 (P-384 key). Header alg, kid, typ=JWT;
  claims iss = sub = client_id, aud = token URL, exp at most five minutes ahead, unique jti.
The public key is registered with the EHR (usually as a JWKS); the private key never leaves here.
Never logged: the key, the assertion, the access token.
"""

import time
from collections.abc import Callable
from threading import Lock
from uuid import uuid4

import httpx
import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa

from app.ehr.port import EhrError

ASSERTION_TYPE = "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"
ASSERTION_LIFETIME = 240  # seconds; the spec's ceiling is 300, this leaves room for clock skew
REFRESH_EARLY = 30  # renew a token this many seconds before it expires


def signing_algorithm(key) -> str:
    if isinstance(key, rsa.RSAPrivateKey):
        return "RS384"
    if isinstance(key, ec.EllipticCurvePrivateKey) and key.curve.name == "secp384r1":
        return "ES384"
    raise ValueError("SMART Backend Services needs an RSA key (RS384) or a P-384 EC key (ES384).")


class SmartBackendAuth:
    def __init__(self, base_url: str, client_id: str, private_key_pem: bytes, key_id: str, scopes: str,
                 http: httpx.Client | None = None, clock: Callable[[], float] = time.time, timeout: float = 10.0):
        self.base = base_url.rstrip("/")
        self.client_id, self.key_id, self.scopes = client_id, key_id, scopes
        self._key = serialization.load_pem_private_key(private_key_pem, password=None)
        self.algorithm = signing_algorithm(self._key)
        self.http = http or httpx.Client(timeout=timeout)
        self.clock = clock
        self._lock = Lock()
        self._token_url: str | None = None
        self._token: tuple[str, float] | None = None  # (access token, expires at)

    def token_endpoint(self) -> str:
        if self._token_url is None:
            try:
                response = self.http.get(f"{self.base}/.well-known/smart-configuration",
                                         headers={"Accept": "application/json"})
                response.raise_for_status()
                url = response.json().get("token_endpoint", "")
            except (httpx.HTTPError, ValueError) as e:
                raise EhrError(f"Couldn't read the EHR's SMART configuration ({type(e).__name__}).") from None
            if not url.startswith(("https://", "http://")):
                raise EhrError("The EHR's SMART configuration has no absolute token_endpoint.")
            self._token_url = url
        return self._token_url

    def assertion(self, token_url: str) -> str:
        now = int(self.clock())
        claims = {"iss": self.client_id, "sub": self.client_id, "aud": token_url,
                  "exp": now + ASSERTION_LIFETIME, "jti": uuid4().hex}
        return jwt.encode(claims, self._key, algorithm=self.algorithm, headers={"kid": self.key_id, "typ": "JWT"})

    def token(self) -> str:
        with self._lock:  # one refresh at a time; other threads reuse its token
            if self._token and self.clock() < self._token[1] - REFRESH_EARLY:
                return self._token[0]
            token_url = self.token_endpoint()
            try:
                response = self.http.post(token_url, headers={"Accept": "application/json"}, data={
                    "grant_type": "client_credentials", "scope": self.scopes,
                    "client_assertion_type": ASSERTION_TYPE, "client_assertion": self.assertion(token_url)})
            except httpx.HTTPError as e:
                raise EhrError(f"The EHR's token endpoint is unreachable ({type(e).__name__}).") from None
            body = response.json() if response.content else {}
            if response.status_code != 200 or "access_token" not in body:
                code = body.get("error", "no access_token") if isinstance(body, dict) else "bad response"
                raise EhrError(f"The EHR refused the token request: HTTP {response.status_code} ({code}).")
            self._token = (body["access_token"], self.clock() + float(body.get("expires_in", 300)))
            return self._token[0]

    def invalidate(self) -> None:
        with self._lock:
            self._token = None

    def close(self) -> None:
        self.http.close()
