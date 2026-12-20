"""Offline tests for the sample plugin. Run with pytest, or directly: python test_checklist_preview.py"""

import hashlib

from voice_connector_sdk import validate_receipt
from voice_connector_sdk.testing import check_plugin

import checklist_preview

SAMPLE_INPUT = {"connector_id": "sandbox.checklist", "recipient": "Front desk", "body": "Confirm the intake checklist."}
SAMPLE_RECEIPT = {"provider": "sandbox.checklist", "external_id": "0" * 64, "status": "sandboxed",
                  "summary": "Reviewed checklist preview recorded locally. No external message was sent."}


def test_registration_conforms_offline():
    connectors = check_plugin(checklist_preview.register_integrations,
                              {"sandbox.checklist": (SAMPLE_INPUT, SAMPLE_RECEIPT)})
    assert connectors["sandbox.checklist"].configured is True


def test_local_preview_handler_returns_a_sandbox_receipt():
    # The handler is pure and local, so the author may call it directly. Never do this for a real provider.
    parsed = checklist_preview.ChecklistPreview.model_validate(SAMPLE_INPUT)
    receipt = validate_receipt(checklist_preview.MANIFEST, checklist_preview.preview(parsed.model_dump(mode="json"), "task-1"))
    assert receipt.status == "sandboxed" and receipt.external_id == hashlib.sha256(b"task-1").hexdigest()


if __name__ == "__main__":
    test_registration_conforms_offline()
    test_local_preview_handler_returns_a_sandbox_receipt()
    print("checklist_preview: conformance and local preview tests passed")
