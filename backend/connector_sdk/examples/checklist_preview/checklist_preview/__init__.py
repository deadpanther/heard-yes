"""Sample reviewed plugin: a local preview connector. It imports only the public SDK.

Enable it by installing this package and adding "checklist_preview" to the host's
INTEGRATION_PLUGIN_MODULES. It never contacts a network or sends a message.
"""

import hashlib
from typing import Literal

from voice_connector_sdk import API_VERSION, CommunicationPayload, ConnectorManifest, ConnectorRegistry

CONNECTOR_ID = "sandbox.checklist"

MANIFEST = ConnectorManifest(
    api_version=API_VERSION, id=CONNECTOR_ID, name="Checklist preview",
    description="Local connector SDK example; no external delivery.",
    operations=("message.preview",), permissions=("workflow.communication.preview",),
    data_categories=("message_content",), destinations=(), license="MIT", sandbox=True)


class ChecklistPreview(CommunicationPayload):
    connector_id: Literal["sandbox.checklist"] = CONNECTOR_ID


def preview(payload: dict, idempotency_key: str) -> dict:
    return {"provider": CONNECTOR_ID, "external_id": hashlib.sha256(idempotency_key.encode()).hexdigest(),
            "status": "sandboxed", "summary": "Reviewed checklist preview recorded locally. No external message was sent."}


def register_integrations(registry: ConnectorRegistry) -> None:
    registry.register(MANIFEST, preview, ChecklistPreview, configured=True)
