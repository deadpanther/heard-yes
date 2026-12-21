# Reviewed connector boundary

`IntegrationHub` dispatches one approved communication through an operator-configured connector. The workflow service must authenticate the actor, check the patient/clinic scope, and bind approval to the exact revision before calling it. The hub validates payloads and recorded consent again. It never installs a URL or executable from a conversation.

Built-in IDs:

- `sandbox.message`: simulated receipt; no external message.
- `smtp.email`: one recipient through a configured STARTTLS server. A stable Message-ID supports review but does not guarantee deduplication.
- `twilio.sms`: submits an SMS through the fixed Twilio Messages endpoint. Queued/sent means accepted, not delivered. No automatic write retry is performed.
- `google.calendar`: a private, attendee-free mirror in the configured calendar. Uses a deterministic event ID and checks an existing event after a duplicate response.
- `microsoft.calendar`: a private mirror in the configured account, without attendees. Uses a stable transaction ID and verifies returned fields.
- `clinical.erx` and `mcp.unreviewed`: unavailable. These are not generic execution paths.

Calendar requests use `recipient="configured-calendar"`, an appointment reference, and ordered ISO start/end timestamps with UTC offsets. Google also permits the exact configured calendar ID as the recipient. Message body and patient names are not copied into the event. Calendar mirrors do not establish appointment availability; the EHR remains authoritative.

All real providers are off until their settings are supplied. Configured means credentials/settings are present, not that provider connectivity or enrollment has been certified. Google Calendar supports operator-provisioned OAuth refresh credentials and safe setup diagnostics; see [Google onboarding](../../../docs/google-calendar-onboarding.md). Static Google access tokens and Microsoft access tokens remain operator-managed. This module does not implement browser OAuth enrollment or refresh-token storage.

HTTP mutation requests are not automatically retried. Connection failures known to occur before sending differ from response timeouts or ambiguous provider failures. `ConnectorError.uncertain` tells the workflow to stop for reconciliation. SMTP acceptance and API acceptance do not prove end-recipient delivery.

## Consent

`consent` covers one exact message: its channel, recipient and text. Code sets it, never a model. A caller's confirmed yes counts as consent only for `sandbox.message`, or for `twilio.sms` to the phone on file for the verified patient (last 10 digits). Any other contact, including any email, is recorded with `consent=false`. The read-back tells the caller staff must confirm it. A staff edit to anything but `consent` clears it. Staff then record consent again in a separate revision, which is audited under their own identity. Approval and execution refuse a communication without consent.

## Twilio delivery callbacks

Set `TWILIO_STATUS_CALLBACK_URL` to the public URL of `POST /api/webhooks/twilio/status`. SMS sends then ask Twilio for status callbacks, and the route is switched on (404 while unset). Each callback must carry a valid `X-Twilio-Signature`: HMAC-SHA1 with `TWILIO_AUTH_TOKEN` over the configured URL plus the sorted form parameters. The route checks it against the configured URL, never the Host header, so a proxy cannot change what is verified. Twilio's newer shared-key scheme (`X-Twilio-Webhooks-Signature-Settings`) is refused.

Twilio has no replay protection and may send statuses out of order. Each (message, status) pair is stored once, and a status never moves the receipt backwards (queued < sending < sent < delivered/failed). `undelivered` or `failed` marks a completed task `failed` with the error code, so staff see it in the workbench. Every callback gets 200, including unknown messages, and nothing from its body is logged. The Caddy gateway passes this one path without Basic auth.

## Add a reviewed installed package

Plugins build on the public, separately installable [connector SDK](../../connector_sdk/README.md) (`voice_connector_sdk`). They never import `app.*`. A plugin package exports `register_integrations(registry)` and calls `registry.register(manifest, handler, InputModel, configured=...)`. `IntegrationHub` implements that `ConnectorRegistry` protocol.

The SDK's `validate_registration` and `validate_receipt` are the single source of the public contract. The hub calls both. Unsupported `api_version` values, reserved clinical/MCP namespaces, unvalidated manifests, non-strict input models, external connectors without a `consent` field, and malformed or over-claiming receipts fail closed. The hub additionally refuses builtin and duplicate IDs. It keeps dispatch policy private: `configured is True`, input validation, matching `connector_id`, recorded consent for external connectors, and mapping of handler failures to failed (sandbox) or uncertain (external).

Configure absolute module names in `integration_plugin_modules`. The hub loads them during construction, and invalid configuration fails initialization. New plugins remain unavailable unless their registration explicitly confirms that prerequisites are configured.

Workflow communication plugins should subclass `voice_connector_sdk.CommunicationPayload`, so their schema accepts the fields persisted in the approved task. `app.workflows.models` uses that same envelope. A plugin must not declare delivery from a sandbox receipt.

Installed Python packages are trusted application code, not operating-system-sandboxed plugins. Review package provenance, license, permissions, credential handling, destinations, and retry behavior before installing one. The manifest records these declarations for review; it does not enforce an OS/network sandbox. No untrusted code loader is exposed to the API or model.

`IntegrationHub.close()` releases its owned HTTP client. Injected clients remain owned by their caller. Reuse a hub at app scope and close it after its workflow users stop.

The first-party `webhook_connectors` package adds `slack.webhook` and `webhook.signed`. It is installed with the backend
and stays off until `INTEGRATION_PLUGIN_MODULES` names it; see the [connectors guide](../../../docs/connectors.md).
A plugin handler can raise the SDK's `ConnectorFailure(uncertain=False)` to report that nothing was sent. The hub then
marks the task failed instead of uncertain, with its own fixed wording.

A working local example is in `connector_sdk/examples/checklist_preview`. Install it, then set
`INTEGRATION_PLUGIN_MODULES=["checklist_preview"]`. Its `sandbox.checklist` connector inherits the
communication envelope and returns a validated local preview receipt. It performs no network calls.
The former in-app module `app.integrations.examples` has been removed. A configuration that still
names it fails at startup. See the SDK's migration notes.

## Signed inbound SMS suppression

The optional `/webhooks/twilio/inbound` callback validates a separately configured URL, provider signature, account, and receiving number. STOP blocks SMS execution by recipient rather than trying to match a patient by phone. START requests staff verification without automatically restoring sends. See [inbound setup and recovery](../../../docs/operations.md#configure-inbound-sms-opt-outs). The application returns empty TwiML; it sends no reply.
