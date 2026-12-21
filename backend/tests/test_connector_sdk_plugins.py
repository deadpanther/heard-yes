"""The hub enforces the public SDK contract and refuses unsafe plugin dispatch before the handler runs."""
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Literal

import pytest

from app.integrations import ConnectorError, IntegrationHub
from app.workflows import models
import voice_connector_sdk
from voice_connector_sdk import API_VERSION, CommunicationPayload, ConnectorFailure, ConnectorManifest

EXAMPLE_PLUGIN = Path(__file__).resolve().parents[1] / "connector_sdk" / "examples" / "checklist_preview"


def config(modules=()):
    return SimpleNamespace(integration_timeout_seconds=2, integration_plugin_modules=list(modules))


class VendorInput(CommunicationPayload):
    connector_id: Literal["vendor.notify"] = "vendor.notify"


def manifest(**kw):
    return ConnectorManifest(**{**dict(api_version=API_VERSION, id="vendor.notify", name="Vendor notify",
                                       description="Reviewed external notification", operations=("message.send",),
                                       permissions=("workflow.communication.send",), data_categories=("message_content",),
                                       destinations=("https://vendor.invalid",), license="MIT", sandbox=False), **kw})


def external(handler):
    hub = IntegrationHub(config())
    hub.register(manifest(), handler, VendorInput, configured=True)
    return hub


def payload(**kw):
    return {"connector_id": "vendor.notify", "recipient": "+12025550101", "body": "Reminder", "consent": True, **kw}


def test_backend_uses_the_public_envelope_without_changing_its_schema():
    assert models.CommunicationPayload is voice_connector_sdk.CommunicationPayload
    assert models.PAYLOAD_MODELS["communication"] is CommunicationPayload
    schema = CommunicationPayload.model_json_schema()
    assert schema["title"] == "CommunicationPayload" and "description" not in schema
    assert schema["additionalProperties"] is False


def test_unsupported_api_version_is_refused_at_registration_and_startup(monkeypatch):
    hub = IntegrationHub(config())
    with pytest.raises(ValueError, match="Unsupported connector SDK API version"):
        hub.register(manifest(api_version="2"), lambda d, k: {}, VendorInput, configured=True)
    future = SimpleNamespace(register_integrations=lambda r: r.register(manifest(api_version="9"), lambda d, k: {},
                                                                         VendorInput, configured=True))
    monkeypatch.setitem(sys.modules, "future_connector", future)
    with pytest.raises(ValueError, match="failed to initialize"):
        IntegrationHub(config(["future_connector"]))


def test_builtin_ids_and_unvalidated_manifests_cannot_register():
    hub = IntegrationHub(config())
    for forged in (manifest().model_copy(update={"id": "sandbox.message"}),
                   manifest().model_copy(update={"id": "twilio.sms"}),
                   manifest().model_copy(update={"id": "mcp.unreviewed"})):
        with pytest.raises(ValueError, match="shadow"):
            hub.register(forged, lambda d, k: {}, VendorInput, configured=True)
    with pytest.raises(ValueError, match="manifest is invalid"):
        hub.register(manifest().model_copy(update={"license": ""}), lambda d, k: {}, VendorInput, configured=True)


def test_missing_consent_and_mismatched_identity_stop_before_the_handler():
    calls = []
    hub = external(lambda data, key: calls.append(key))
    with pytest.raises(ConnectorError, match="consent"):
        hub.dispatch("vendor.notify", payload(consent=False), "task-1")
    with pytest.raises(ConnectorError, match="schema"):
        hub.dispatch("vendor.notify", payload(connector_id="sandbox.message"), "task-1")
    with pytest.raises(ConnectorError, match="schema"):
        hub.dispatch("vendor.notify", payload(unexpected="field"), "task-1")
    loose_identity = IntegrationHub(config())
    loose_identity.register(manifest(id="vendor.preview", sandbox=True), lambda data, key: calls.append(key),
                            CommunicationPayload, configured=True)
    with pytest.raises(ConnectorError, match="does not match"):
        loose_identity.dispatch("vendor.preview", payload(connector_id="sandbox.message"), "task-1")
    truthy = IntegrationHub(config())
    truthy.register(manifest(), lambda data, key: calls.append(key), VendorInput, configured="yes")
    with pytest.raises(ConnectorError, match="not been configured"):
        truthy.dispatch("vendor.notify", payload(), "task-1")
    assert calls == []


def test_external_malformed_receipt_or_crash_is_uncertain_and_sandbox_failure_is_not():
    for handler in (lambda d, k: {"provider": "vendor", "status": "accepted"},
                    lambda d, k: {"provider": "vendor", "external_id": k, "status": "reviewed", "summary": "x"},
                    lambda d, k: 1 / 0):
        with pytest.raises(ConnectorError) as failure:
            external(handler).dispatch("vendor.notify", payload(), "task-1")
        assert failure.value.uncertain is True
    good = external(lambda d, k: {"provider": "vendor", "external_id": k, "status": "accepted", "summary": "Accepted"})
    assert good.dispatch("vendor.notify", payload(), "task-1")["status"] == "accepted"
    claim = {"provider": "vendor", "external_id": "x", "status": "delivered", "summary": "Delivered"}
    sandbox = IntegrationHub(config())
    sandbox.register(manifest(id="vendor.preview", sandbox=True), lambda d, k: claim, CommunicationPayload, configured=True)
    with pytest.raises(ConnectorError, match="invalid receipt") as failure:
        sandbox.dispatch("vendor.preview", payload(connector_id="vendor.preview"), "task-1")
    assert failure.value.uncertain is False


def test_a_plugin_can_report_a_definite_refusal_without_choosing_the_wording():
    def refused(data, key):
        raise ConnectorFailure(uncertain=False)

    def unknown(data, key):
        raise ConnectorFailure()

    with pytest.raises(ConnectorError, match="refused") as failure:
        external(refused).dispatch("vendor.notify", payload(), "task-1")
    assert failure.value.uncertain is False
    with pytest.raises(ConnectorError, match="Review the task") as failure:
        external(unknown).dispatch("vendor.notify", payload(), "task-1")
    assert failure.value.uncertain is True
    for truthy in ("no", 0, None):  # only an explicit False is a definite refusal
        assert ConnectorFailure(uncertain=truthy).uncertain is True
    sandbox = IntegrationHub(config())
    sandbox.register(manifest(id="vendor.preview", sandbox=True), unknown, CommunicationPayload, configured=True)
    with pytest.raises(ConnectorError) as failure:
        sandbox.dispatch("vendor.preview", payload(connector_id="vendor.preview"), "task-1")
    assert failure.value.uncertain is False  # a sandbox connector sends nothing, so nothing is uncertain


def test_sample_plugin_imports_and_conforms_without_the_application(tmp_path):
    # -I drops the working directory, PYTHONPATH and user site; only the installed SDK is importable.
    script = (
        "import importlib.util, sys\n"
        f"sys.path.insert(0, {str(EXAMPLE_PLUGIN)!r})\n"
        "import test_checklist_preview as t\n"
        "t.test_registration_conforms_offline(); t.test_local_preview_handler_returns_a_sandbox_receipt()\n"
        "assert importlib.util.find_spec('app') is None, 'private application is importable'\n"
        "assert not any(m == 'app' or m.startswith('app.') for m in sys.modules)\n"
        "print('isolated-ok')\n")
    result = subprocess.run([sys.executable, "-I", "-c", script], cwd=tmp_path, capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "isolated-ok"
