"""Public v1 contract for reviewed Heard Yes connector plugins.

A plugin is trusted Python code that an operator installs and names in server configuration.
Its manifest is a declaration for human review, not an operating-system or network sandbox.
The host application still owns actor, business, patient and approval authorization, recorded
consent checks at dispatch, and the handling of failed or uncertain results.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Annotated, Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, ValidationError

__version__ = "1.1.0"
API_VERSION = "1"
SUPPORTED_API_VERSIONS = frozenset({API_VERSION})

# Host-owned namespaces. A plugin can never claim them, whatever its manifest says.
RESERVED_ID_PREFIXES = ("clinical.", "mcp.")
RESERVED_CONNECTOR_IDS = frozenset({
    "sandbox.message", "smtp.email", "twilio.sms", "google.calendar", "microsoft.calendar",
    "phone.call", "clinical.erx", "mcp.unreviewed",
})
RESERVED_CAPABILITY_PREFIXES = ("clinical.", "prescription.", "medication.")

Short = Annotated[str, Field(min_length=1, max_length=200)]
Text = Annotated[str, Field(min_length=1, max_length=4000)]
_Label = Annotated[str, Field(min_length=1, max_length=100)]


class ContractError(ValueError):
    """A plugin registration, input model or receipt breaks the public contract."""


class ConnectorFailure(Exception):
    """Raise from a handler when the action did not succeed. Added in SDK 1.1.

    uncertain=False is the handler's claim that nothing reached the provider, or that the provider
    refused the request outright. The host then marks the task failed, and staff may correct and
    resend it. Anything else is uncertain: staff must reconcile before anyone retries. When in
    doubt, leave uncertain at its default. The host shows its own fixed wording, never this text.
    """

    def __init__(self, *, uncertain: bool = True):
        super().__init__("The connector action did not succeed.")
        self.uncertain = uncertain is not False


class ConnectorManifest(BaseModel):
    """Reviewed declarations for one connector. api_version must be one this SDK supports."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    api_version: str = Field(pattern=r"^[0-9]{1,3}$")
    id: str = Field(min_length=3, max_length=100, pattern=r"^[a-z][a-z0-9_-]*(?:\.[a-z][a-z0-9_-]*)+$")
    name: str = Field(min_length=1, max_length=100)
    description: str = Field(min_length=1, max_length=1000)
    operations: tuple[_Label, ...] = Field(max_length=20)
    permissions: tuple[_Label, ...] = Field(max_length=20)
    data_categories: tuple[_Label, ...] = Field(max_length=20)
    destinations: tuple[_Label, ...] = Field(default=(), max_length=20)
    license: str = Field(min_length=1, max_length=100)
    sandbox: bool = True
    retry_policy: Literal["never", "safe_reads_only", "provider_idempotent"] = "never"
    idempotency: Literal["workflow_only", "provider_key", "none"] = "workflow_only"


class ConnectorReceipt(BaseModel):
    """What a handler returns. accepted is not delivered; a sandbox connector returns sandboxed."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    provider: str = Field(min_length=1, max_length=100)
    external_id: str = Field(min_length=1, max_length=512)
    status: Literal["sandboxed", "accepted", "delivered"]
    summary: str = Field(min_length=1, max_length=4000)


# The approved communication task envelope. Workflow plugins extend it so their input accepts every
# field the host persists. consent is set by host code, never by a model. No docstring: the JSON
# schema (shown to the assistant and in the catalog) must stay byte-identical to the host's.
class CommunicationPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    connector_id: str = Field("sandbox.message", min_length=1, max_length=100, pattern=r"^[a-z][a-z0-9_.-]*$")
    recipient: Short
    body: Text
    subject: Short = "Clinic notification"
    consent: bool = False
    appointment_id: Short | None = None
    start_time: Short | None = None
    end_time: Short | None = None
    timezone: Short | None = None


ConnectorHandler = Callable[[dict[str, Any], str], Mapping[str, Any] | ConnectorReceipt]
"""handler(validated_input_json, workflow_idempotency_key) -> receipt. Called at most once per approval."""


@dataclass(frozen=True)
class Registration:
    """A validated registration. configured is the plugin owner's runtime-prerequisite claim."""

    manifest: ConnectorManifest
    handler: ConnectorHandler
    input_model: type[BaseModel]
    configured: bool


class ConnectorRegistry(Protocol):
    """The object passed to a plugin module's register_integrations(registry)."""

    def register(self, manifest: ConnectorManifest, handler: ConnectorHandler,
                 input_model: type[BaseModel], *, configured: bool = False) -> None: ...


def validate_registration(manifest: ConnectorManifest, handler: ConnectorHandler,
                          input_model: type[BaseModel]) -> ConnectorManifest:
    """Return a freshly validated manifest or raise ContractError. Hosts and conformance share this."""
    if not isinstance(manifest, ConnectorManifest):
        raise ContractError("Connectors must be registered with a ConnectorManifest.")
    try:
        # model_copy/model_construct skip validation; never trust an unvalidated instance.
        manifest = ConnectorManifest.model_validate(manifest.model_dump())
    except ValidationError:
        raise ContractError("The connector manifest is invalid.") from None
    if manifest.api_version not in SUPPORTED_API_VERSIONS:
        raise ContractError(f"Unsupported connector SDK API version {manifest.api_version!r}; "
                            f"this host supports {sorted(SUPPORTED_API_VERSIONS)}.")
    if manifest.id in RESERVED_CONNECTOR_IDS or manifest.id.startswith(RESERVED_ID_PREFIXES):
        raise ContractError("Connector IDs cannot shadow builtins or reserved clinical/MCP capabilities.")
    if any(value.startswith(RESERVED_CAPABILITY_PREFIXES) for value in (*manifest.operations, *manifest.permissions)):
        raise ContractError("Clinical ordering capabilities require a separate enrolled provider workflow.")
    if not callable(handler) or not isinstance(input_model, type) or not issubclass(input_model, BaseModel) \
            or input_model.model_config.get("extra") != "forbid":
        raise ContractError("Connectors require a callable handler and a strict Pydantic input model.")
    consent = input_model.model_fields.get("consent")
    if not manifest.sandbox and (consent is None or consent.annotation is not bool):
        raise ContractError("An external connector input must carry the host's boolean consent field.")
    return manifest


def validate_receipt(manifest: ConnectorManifest, raw: object) -> ConnectorReceipt:
    """Return a validated receipt or raise ContractError. A sandbox connector cannot claim delivery."""
    if isinstance(raw, ConnectorReceipt):
        raw = raw.model_dump()
    try:
        receipt = ConnectorReceipt.model_validate(raw)
    except ValidationError:
        raise ContractError("The connector returned a malformed receipt.") from None
    if manifest.sandbox and receipt.status != "sandboxed":
        raise ContractError("A sandbox connector cannot claim external acceptance or delivery.")
    return receipt


__all__ = [
    "API_VERSION", "SUPPORTED_API_VERSIONS", "RESERVED_CONNECTOR_IDS", "RESERVED_ID_PREFIXES", "RESERVED_CAPABILITY_PREFIXES",
    "CommunicationPayload", "ConnectorFailure", "ConnectorHandler", "ConnectorManifest", "ConnectorReceipt",
    "ConnectorRegistry",
    "ContractError", "Registration", "Short", "Text", "validate_receipt", "validate_registration", "__version__",
]
