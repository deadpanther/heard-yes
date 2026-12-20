"""Public contract tests. They import only the SDK and never call a provider."""

from typing import Literal

import pytest
from pydantic import BaseModel, ConfigDict

from voice_connector_sdk import (
    API_VERSION, CommunicationPayload, ConnectorManifest, ConnectorReceipt, ContractError,
    validate_receipt, validate_registration,
)
from voice_connector_sdk.testing import RecordingRegistry, check_plugin


def manifest(**kw):
    values = dict(api_version=API_VERSION, id="vendor.preview", name="Preview", description="Local preview",
                  operations=("message.preview",), permissions=(), data_categories=("message_content",), license="MIT")
    return ConnectorManifest(**{**values, **kw})


class Envelope(CommunicationPayload):
    connector_id: Literal["vendor.preview"] = "vendor.preview"


class Loose(BaseModel):
    body: str


class NoConsent(BaseModel):
    model_config = ConfigDict(extra="forbid")
    body: str


def never_called(payload, key):
    raise AssertionError("Conformance must never call a connector handler")


RECEIPT = {"provider": "vendor", "external_id": "x-1", "status": "sandboxed", "summary": "Local only"}
SAMPLE = {"connector_id": "vendor.preview", "recipient": "Front desk", "body": "Hello"}


def test_unsupported_api_version_fails_closed():
    with pytest.raises(ContractError, match="Unsupported connector SDK API version '2'"):
        validate_registration(manifest(api_version="2"), never_called, Envelope)
    with pytest.raises(ValueError):
        ConnectorManifest(**{**manifest().model_dump(), "api_version": "v1"})
    with pytest.raises(ValueError, match="api_version"):
        ConnectorManifest(**{k: v for k, v in manifest().model_dump().items() if k != "api_version"})


def test_unvalidated_manifest_copies_are_rechecked():
    with pytest.raises(ContractError, match="manifest is invalid"):
        validate_registration(manifest().model_copy(update={"id": "NOT VALID"}), never_called, Envelope)
    with pytest.raises(ContractError, match="ConnectorManifest"):
        validate_registration(manifest().model_dump(), never_called, Envelope)


@pytest.mark.parametrize("update, message", [
    ({"id": "clinical.erx"}, "shadow"), ({"id": "mcp.tools"}, "shadow"),
    ({"operations": ("clinical.order",)}, "enrolled provider"), ({"permissions": ("medication.change",)}, "enrolled provider"),
    ({"permissions": ("prescription.send",)}, "enrolled provider"),
])
def test_reserved_namespaces(update, message):
    with pytest.raises(ContractError, match=message):
        validate_registration(manifest(**update), never_called, Envelope)


@pytest.mark.parametrize('connector_id', [
    'sandbox.message', 'smtp.email', 'twilio.sms', 'google.calendar', 'microsoft.calendar',
    'phone.call', 'clinical.erx', 'mcp.unreviewed',
])
def test_static_conformance_refuses_host_builtin_ids(connector_id):
    plugin = lambda registry: registry.register(manifest(id=connector_id), never_called, CommunicationPayload)
    with pytest.raises(ContractError, match='shadow'):
        check_plugin(plugin, {connector_id: ({**SAMPLE, 'connector_id': connector_id}, RECEIPT)})


def test_strict_input_and_external_consent_field():
    with pytest.raises(ContractError, match="strict Pydantic"):
        validate_registration(manifest(), never_called, Loose)
    with pytest.raises(ContractError, match="strict Pydantic"):
        validate_registration(manifest(), "not callable", Envelope)
    validate_registration(manifest(), never_called, NoConsent)
    with pytest.raises(ContractError, match="consent"):
        validate_registration(manifest(sandbox=False), never_called, NoConsent)
    assert validate_registration(manifest(sandbox=False), never_called, Envelope).sandbox is False


def test_receipts_fail_closed():
    assert validate_receipt(manifest(), RECEIPT).status == "sandboxed"
    assert validate_receipt(manifest(sandbox=False), {**RECEIPT, "status": "accepted"}).status == "accepted"
    for bad in [None, {}, {**RECEIPT, "status": "reviewed"}, {**RECEIPT, "extra": 1}, {**RECEIPT, "external_id": ""},
                {**RECEIPT, "summary": 7}, {**RECEIPT, "summary": "x" * 4001}]:
        with pytest.raises(ContractError, match="malformed"):
            validate_receipt(manifest(sandbox=False), bad)
    with pytest.raises(ContractError, match="sandbox connector"):
        validate_receipt(manifest(), {**RECEIPT, "status": "delivered"})
    forged = ConnectorReceipt.model_construct(**{**RECEIPT, "status": "anything"})
    with pytest.raises(ContractError, match="malformed"):
        validate_receipt(manifest(), forged)


def test_conformance_is_static_and_checks_samples():
    plugin = lambda registry: registry.register(manifest(), never_called, Envelope, configured=True)
    assert check_plugin(plugin, {"vendor.preview": (SAMPLE, RECEIPT)})["vendor.preview"].configured is True
    with pytest.raises(ContractError, match="one .input, receipt. sample"):
        check_plugin(plugin, {})
    with pytest.raises(ContractError, match="does not match the input model"):
        check_plugin(plugin, {"vendor.preview": ({**SAMPLE, "body": ""}, RECEIPT)})
    with pytest.raises(ContractError, match="sandbox connector"):
        check_plugin(plugin, {"vendor.preview": (SAMPLE, {**RECEIPT, "status": "accepted"})})
    with pytest.raises(ContractError, match="registered no connectors"):
        check_plugin(lambda registry: None, {})


def test_conformance_identity_consent_and_duplicates():
    class Other(CommunicationPayload):
        pass

    mismatched = lambda registry: registry.register(manifest(), never_called, Other)
    with pytest.raises(ContractError, match="connector_id does not match"):
        check_plugin(mismatched, {"vendor.preview": ({**SAMPLE, "connector_id": "sandbox.message"}, RECEIPT)})
    external = lambda registry: registry.register(manifest(sandbox=False), never_called, Envelope)
    with pytest.raises(ContractError, match="recorded consent"):
        check_plugin(external, {"vendor.preview": (SAMPLE, {**RECEIPT, "status": "accepted"})})
    check_plugin(external, {"vendor.preview": ({**SAMPLE, "consent": True}, {**RECEIPT, "status": "accepted"})})
    registry = RecordingRegistry()
    registry.register(manifest(), never_called, Envelope)
    with pytest.raises(ContractError, match="registered twice"):
        registry.register(manifest(), never_called, Envelope)
