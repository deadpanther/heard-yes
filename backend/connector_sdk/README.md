# Heard Yes connector SDK

`voice-connector-sdk` is the public contract for reviewed connector plugins. It contains:

- the manifest, receipt and communication-envelope types;
- the registration surface; and
- offline conformance checks.

The SDK does not depend on the Heard Yes application. A plugin built on it must never import `app.*`.

This SDK is not published to a package index. Install it from this repository's `backend/connector_sdk` directory.

## Trust model

Read this before you install a plugin.

- An installed plugin is trusted Python code. It runs inside the backend process with the backend's privileges, credentials and network access.
- The manifest records declarations for human review. These include permissions, data categories, destinations, `sandbox` and retry policy. None of them is an operating-system, network or filesystem sandbox.
- `sandbox=True` is a promise that the plugin will not contact anything. The host enforces only that such a connector cannot return a receipt that claims acceptance or delivery.
- Review a plugin's source, provenance, license, credential handling, destinations and retry behavior before an operator adds it to `INTEGRATION_PLUGIN_MODULES`.
- There is no API, chat or model path that installs code, loads a URL or registers a plugin. Plugins load only at startup, from module names the operator configures.

## Write a plugin

A plugin module exports `register_integrations(registry)`. That function calls `registry.register(...)` once for each connector:

```python
from typing import Literal

from voice_connector_sdk import API_VERSION, CommunicationPayload, ConnectorManifest, ConnectorRegistry

MANIFEST = ConnectorManifest(
    api_version=API_VERSION, id="sandbox.checklist", name="Checklist preview",
    description="Local preview; no external delivery.", operations=("message.preview",),
    permissions=("workflow.communication.preview",), data_categories=("message_content",),
    license="MIT", sandbox=True)


class ChecklistPreview(CommunicationPayload):
    connector_id: Literal["sandbox.checklist"] = "sandbox.checklist"


def preview(payload: dict, idempotency_key: str) -> dict:
    return {"provider": "sandbox.checklist", "external_id": idempotency_key,
            "status": "sandboxed", "summary": "Recorded locally. Nothing was sent."}


def register_integrations(registry: ConnectorRegistry) -> None:
    registry.register(MANIFEST, preview, ChecklistPreview, configured=True)
```

[`examples/checklist_preview`](examples/checklist_preview) contains a complete, installable version with tests.
[`plugins/webhook_connectors`](plugins/webhook_connectors) is a first-party plugin that calls real services: Slack and a signed webhook. It shows configuration from the environment, a fake transport in tests and `ConnectorFailure`. The [connectors guide](../../docs/connectors.md) explains how to turn it on.

### Public v1 surface

| Name | Purpose |
|---|---|
| `API_VERSION`, `SUPPORTED_API_VERSIONS` | Contract version. Set `ConnectorManifest.api_version` to `API_VERSION`. |
| `ConnectorManifest` | Frozen, strict declarations for one connector. Every field is required except those with defaults. |
| `CommunicationPayload` | The persisted, approved communication task envelope. Workflow plugins subclass it. |
| `ConnectorReceipt` | The handler's result. Valid statuses are `sandboxed`, `accepted` and `delivered`. |
| `ConnectorHandler` | `handler(validated_input_json: dict, idempotency_key: str) -> receipt mapping`. |
| `ConnectorFailure` | Raised by a handler when the action did not succeed. `uncertain=False` says nothing was sent. Added in SDK 1.1. |
| `ConnectorRegistry` | The `register(manifest, handler, input_model, *, configured=False)` protocol. |
| `Registration` | A validated registration record. |
| `validate_registration`, `validate_receipt`, `ContractError` | The contract checks that both the host and conformance use. |
| `RESERVED_CONNECTOR_IDS`, `RESERVED_ID_PREFIXES`, `RESERVED_CAPABILITY_PREFIXES` | Built-in IDs and namespaces that only the host owns; shared by host and conformance checks. |
| `Short`, `Text` | The length-bounded string types the envelope uses. |
| `voice_connector_sdk.testing` | `RecordingRegistry`, `check_connector` and `check_plugin` for offline conformance. |

### Rules

`register` raises `ContractError`, a `ValueError`, for any of the following:

- `api_version` is not in `SUPPORTED_API_VERSIONS`. Unknown future versions fail closed.
- The manifest is not a `ConnectorManifest`, or fails validation when re-checked. The host re-checks every manifest, so `model_copy` and `model_construct` cannot bypass validation.
- The ID starts with `clinical.` or `mcp.`, or the host already owns it as a builtin or another plugin.
- An operation or permission starts with `clinical.`, `prescription.` or `medication.`.
- The handler is not callable, or the input model is not a Pydantic model with `extra="forbid"`.
- The connector is external (`sandbox=False`) and the input model has no boolean `consent` field.

`configured` must be exactly `True` before the host will dispatch. It is the plugin owner's claim that runtime prerequisites are present.

The host owns these checks, and a plugin cannot change them:

- Who may act, plus business, patient and clinic scope.
- Exact-revision approval.
- Opt-outs and suppression.

At dispatch, the host refuses the following before it calls the handler:

- Input that does not match the model.
- A `connector_id` that differs from the selected connector.
- An external connector call whose payload has no recorded `consent=True`.

The host calls the handler at most once per approved revision. The `idempotency_key` is stable for that revision. Pass it to the provider when the provider supports idempotency keys.

The host never retries a call. After the handler is called, these outcomes apply:

- The handler raises `ConnectorFailure(uncertain=False)`. This is the plugin's claim that nothing reached the provider, or that the provider refused the request outright. The task becomes `failed`, and staff may correct and resend it. Raise it only when you know: a connection that never opened, or a 4xx answer.
- The handler raises anything else, or returns a malformed receipt, from a `sandbox=False` connector. The task becomes `uncertain`, and staff must reconcile it before anyone retries. `ConnectorFailure()` with no argument is the clear way to say this.
- Staff never see a plugin's exception text. The host shows fixed wording, so a provider's response body cannot reach a transcript or a log through an error.
- A sandbox connector returns anything other than `sandboxed`. The receipt is refused.
- `accepted` means the provider took the request. It does not mean the recipient received it.

## Test a plugin offline

Conformance is static and never calls a handler, so it never contacts a real connector. Supply a sample input and the receipt you expect for each connector ID:

```python
from voice_connector_sdk.testing import check_plugin

check_plugin(register_integrations, {"sandbox.checklist": (sample_input, expected_receipt)})
```

`check_plugin` checks the following:

- It runs your registration against `RecordingRegistry`, which applies the host's contract rules.
- It requires one sample per connector.
- It validates the sample input and requires the model to refuse unknown fields.
- It requires a matching `connector_id`, and recorded consent for external connectors.
- It requires the JSON schema to build, and validates the expected receipt against the sandbox rule.

Test the handler itself in your own unit tests:

- For a purely local preview, you may call the handler directly, as the example does.
- For a real provider, inject a fake transport, such as `httpx.MockTransport`. Do not use credentials or a live endpoint in automated tests.

Run the sample and the SDK tests from `backend/`:

```bash
uv run pytest -q connector_sdk
```

### Prove there is no private dependency

From `backend/`, run:

```bash
uv run python connector_sdk/verify_install.py
```

The script does the following:

1. It builds the SDK and the example into a temporary directory.
2. It installs both wheels into a fresh virtual environment, using only uv's local cache (`--offline`).
3. It runs `python -I` from outside the repository.
4. It confirms that the SDK, the example and the example's tests import and pass.
5. It confirms that `app` cannot be imported, and that the wheels contain `py.typed` and `LICENSE` but no `app/` files.

Nothing is published.

## Enable a plugin in the backend

1. Add the reviewed package to the backend environment, for example as a reviewed path or locked dependency.
2. Add its module name to the operator's `INTEGRATION_PLUGIN_MODULES`, for example `["checklist_preview"]`.

Startup fails if a configured module cannot be imported, has no `register_integrations`, or breaks the contract.

## Version and compatibility policy

- Package versions use semantic versioning. Contract revisions use `API_VERSION`, which is currently `"1"`.
- A host built on SDK 1.x accepts only the API versions in `SUPPORTED_API_VERSIONS`. Any other version is refused at startup.
- Within 1.x, changes are additive or stricter only where the host already refused the input at dispatch. Field removal, renamed types and changed handler semantics require API version 2 and SDK 2.0.
- Plugins should depend on `voice-connector-sdk>=1,<2`. A plugin that raises `ConnectorFailure` needs `>=1.1,<2`.
- SDK 1.1 added `ConnectorFailure`. Plugins written for 1.0 work unchanged.
- The SDK depends only on `pydantic>=2.11,<3`. The backend lock pins the exact versions it is tested with.

## Migrating from `app.integrations.sdk`

The private module `app.integrations.sdk` and the in-app example `app.integrations.examples` have been removed. The backend now uses this package's types.

1. Replace `from app.integrations.sdk import ConnectorManifest, ConnectorReceipt` with `from voice_connector_sdk import ...`.
2. Replace `from app.workflows.models import CommunicationPayload` in plugins with `from voice_connector_sdk import CommunicationPayload`. The host still re-exports this envelope from `app.workflows.models`, and its fields and JSON schema are unchanged.
3. Add `api_version=API_VERSION` to every `ConnectorManifest`. Manifests without it are invalid.
4. Stop returning the `reviewed` receipt status. The host never accepted it for a communication.
5. Make every external connector's input model include `consent: bool`. Subclassing `CommunicationPayload` includes it.
6. The `app.integrations.examples` module is no longer available. Remove it from `INTEGRATION_PLUGIN_MODULES`; otherwise startup fails. Install `examples/checklist_preview` and configure `checklist_preview` instead.

## License

MIT. See [LICENSE](LICENSE).
