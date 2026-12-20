"""Offline conformance checks for a plugin's registration. They never call a connector handler.

Test your handler separately with a fake transport; a passing check here is not a provider test.
"""

from collections.abc import Callable, Mapping
from typing import Any

from pydantic import BaseModel, ValidationError

from voice_connector_sdk import (
    ConnectorHandler, ConnectorManifest, ContractError, Registration, validate_receipt, validate_registration,
)


class RecordingRegistry:
    """A ConnectorRegistry that records registrations with the host's contract checks."""

    def __init__(self) -> None:
        self.connectors: dict[str, Registration] = {}

    def register(self, manifest: ConnectorManifest, handler: ConnectorHandler,
                 input_model: type[BaseModel], *, configured: bool = False) -> None:
        manifest = validate_registration(manifest, handler, input_model)
        if manifest.id in self.connectors:
            raise ContractError(f"Connector {manifest.id!r} is registered twice.")
        self.connectors[manifest.id] = Registration(manifest, handler, input_model, configured)


def check_connector(registration: Registration, sample_input: Mapping[str, Any],
                    sample_receipt: Mapping[str, Any]) -> None:
    """Check one registration against an author-supplied sample input and expected receipt."""
    manifest, model = registration.manifest, registration.input_model
    try:
        parsed = model.model_validate(sample_input)
    except ValidationError as error:
        raise ContractError(f"{manifest.id}: the sample input does not match the input model.") from error
    try:
        model.model_validate({**sample_input, "_conformance_unexpected_field": True})
    except ValidationError:
        pass
    else:
        raise ContractError(f"{manifest.id}: the input model accepts unexpected fields.")
    if "connector_id" in model.model_fields and getattr(parsed, "connector_id") != manifest.id:
        raise ContractError(f"{manifest.id}: the sample connector_id does not match the manifest id.")
    if not manifest.sandbox and getattr(parsed, "consent") is not True:
        raise ContractError(f"{manifest.id}: an external connector sample must carry recorded consent.")
    model.model_json_schema()  # The host publishes this schema in its catalog.
    validate_receipt(manifest, sample_receipt)


def check_plugin(register_integrations: Callable[[RecordingRegistry], None],
                 samples: Mapping[str, tuple[Mapping[str, Any], Mapping[str, Any]]]) -> dict[str, Registration]:
    """Run register_integrations offline, then check each connector with samples[id] = (input, receipt)."""
    registry = RecordingRegistry()
    register_integrations(registry)
    if not registry.connectors:
        raise ContractError("The plugin registered no connectors.")
    if set(samples) != set(registry.connectors):
        raise ContractError("Provide exactly one (input, receipt) sample per registered connector.")
    for connector_id, (sample_input, sample_receipt) in samples.items():
        check_connector(registry.connectors[connector_id], sample_input, sample_receipt)
    return registry.connectors


__all__ = ["RecordingRegistry", "check_connector", "check_plugin"]
