"""SMART Backend Services (SMART App Launch v2.2): discovery, the signed client assertion, the token
request, caching and refresh. The assertion is verified with the public key, as the EHR would."""

from urllib.parse import parse_qsl

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa

from app.core.checks import config_errors, ehr_errors
from app.core.config import Settings
from app.ehr import EhrError
from app.ehr.fhir.auth import ASSERTION_TYPE, SmartBackendAuth

BASE = "https://ehr.test/fhir/R4"
TOKEN_URL = "https://ehr.test/oauth2/token"


def pem(key) -> bytes:
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption())


class Server:
    def __init__(self, token_status=200):
        self.token_requests: list[dict] = []
        self.token_status = token_status

    def handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/fhir/R4/.well-known/smart-configuration":
            return httpx.Response(200, json={"token_endpoint": TOKEN_URL, "grant_types_supported": ["client_credentials"],
                                             "token_endpoint_auth_methods_supported": ["private_key_jwt"]})
        assert str(request.url) == TOKEN_URL and request.method == "POST"
        self.token_requests.append(dict(parse_qsl(request.content.decode())))
        if self.token_status != 200:
            return httpx.Response(self.token_status, json={"error": "invalid_client"})
        return httpx.Response(200, json={"access_token": f"at-{len(self.token_requests)}", "token_type": "bearer",
                                         "expires_in": 300, "scope": "system/Slot.rs"})


class Clock:
    def __init__(self):
        self.now = 1_800_000_000.0

    def __call__(self):
        return self.now


def make(key, server=None, clock=None):
    server = server or Server()
    auth = SmartBackendAuth(BASE, "voice-agent", pem(key), "key-2026", "system/Slot.rs system/Appointment.crus",
                            http=httpx.Client(transport=httpx.MockTransport(server.handle)), clock=clock or Clock())
    return auth, server


@pytest.fixture(scope="module")
def rsa_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def test_token_request_and_assertion_follow_the_spec(rsa_key):
    auth, server = make(rsa_key)
    assert auth.token() == "at-1"
    sent = server.token_requests[0]
    assert sent["grant_type"] == "client_credentials" and sent["client_assertion_type"] == ASSERTION_TYPE
    assert sent["scope"] == "system/Slot.rs system/Appointment.crus"
    header = jwt.get_unverified_header(sent["client_assertion"])
    assert header == {"alg": "RS384", "kid": "key-2026", "typ": "JWT"}
    claims = jwt.decode(sent["client_assertion"], rsa_key.public_key(), algorithms=["RS384"], audience=TOKEN_URL,
                        options={"verify_exp": False})  # the fake clock is in the future
    assert claims["iss"] == claims["sub"] == "voice-agent" and claims["aud"] == TOKEN_URL
    assert 0 < claims["exp"] - 1_800_000_000 <= 300  # spec: no more than five minutes ahead


def test_each_assertion_has_a_fresh_jti(rsa_key):
    auth, _ = make(rsa_key)
    first, second = (jwt.decode(auth.assertion(TOKEN_URL), options={"verify_signature": False}) for _ in range(2))
    assert first["jti"] != second["jti"]


def test_token_is_cached_until_shortly_before_expiry_and_after_invalidate(rsa_key):
    clock = Clock()
    auth, server = make(rsa_key, clock=clock)
    assert auth.token() == auth.token() == "at-1"
    clock.now += 280  # inside the refresh margin of a 300 s token
    assert auth.token() == "at-2"
    auth.invalidate()
    assert auth.token() == "at-3" and len(server.token_requests) == 3


def test_p384_keys_sign_es384_and_other_curves_are_refused():
    auth, server = make(ec.generate_private_key(ec.SECP384R1()))
    auth.token()
    assert jwt.get_unverified_header(server.token_requests[0]["client_assertion"])["alg"] == "ES384"
    with pytest.raises(ValueError, match="P-384"):
        make(ec.generate_private_key(ec.SECP256R1()))


def test_refused_token_request_names_the_oauth_error_only(rsa_key):
    auth, _ = make(rsa_key, Server(token_status=401))
    with pytest.raises(EhrError, match=r"HTTP 401 \(invalid_client\)"):
        auth.token()


def test_fhir_settings_are_validated(tmp_path):
    key = tmp_path / "key.pem"
    key.write_bytes(b"-")
    assert ehr_errors(Settings(ehr_backend="sqlite")) == []
    assert ehr_errors(Settings(ehr_backend="epic"))
    assert any("FHIR_BASE_URL" in e for e in ehr_errors(Settings(ehr_backend="fhir")))
    assert any("all of" in e for e in ehr_errors(Settings(ehr_backend="fhir", fhir_base_url=BASE,
                                                          fhir_client_id="x")))
    assert ehr_errors(Settings(ehr_backend="fhir", fhir_base_url=BASE, fhir_client_id="x",
                               fhir_private_key_path=str(key), fhir_key_id="k")) == []
    assert ehr_errors(Settings(ehr_backend="fhir", fhir_base_url=BASE)) == []  # open test server: no auth


def test_startup_accepts_configured_fhir():
    fhir = Settings(ehr_backend="fhir", fhir_base_url=BASE)
    assert ehr_errors(fhir) == []
    assert config_errors(fhir) == []


def test_plain_http_only_to_localhost_with_credentials(tmp_path):
    key = tmp_path / "key.pem"
    key.write_bytes(b"-")
    creds = dict(ehr_backend="fhir", fhir_client_id="x", fhir_private_key_path=str(key), fhir_key_id="k")
    assert any("https://" in e for e in ehr_errors(Settings(fhir_base_url="http://ehr.test/fhir", **creds)))
    assert ehr_errors(Settings(fhir_base_url="http://localhost:8080/fhir", **creds)) == []
