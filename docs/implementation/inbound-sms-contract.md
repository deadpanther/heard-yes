# Inbound SMS suppression

The configured Twilio inbound callback authenticates form parameters against the exact operator-configured URL. Account and receiving number must match the configured clinic account and sender. The route is disabled until configured. It returns empty TwiML and sends no message.

STOP events create a durable recipient-level SMS suppression without attempting to identify a patient by phone number. This blocks patient and staff SMS sends inside the same transaction that claims workflow execution, even when a number is shared by patients or a request has no patient reference. Waiting reminders for the exact number are cancelled. In-flight messages cannot be recalled.

Provider message IDs deduplicate replay. Advanced Opt-Out `OptOutType=STOP` is supported along with exact default STOP-family body keywords when that field is absent. START records a resumption request but never lifts a suppression automatically: signed Twilio callbacks have no trustworthy event ordering. A personal staff member must verify the request and reference the latest STOP event and exact workflow revision before lifting the recipient block. A newer STOP invalidates a pending resume confirmation. Patient-specific channel opt-outs and exact-message approval remain separate controls.

Only recipient digests and event metadata are stored for inbound handling. Message bodies, raw phone numbers, and session credentials are not logged or stored by this feature. Digests support matching and are not a claim of anonymization. Suppression survives restart and credential rotation. Unknown senders are suppressed without disclosure or EHR lookups.

The production proxy exposes only the two signed Twilio callback paths without browser Basic authentication. Verification uses synthetic signatures and the existing SDK cross-check, plus local workflow dispatch and production-gateway tests. Real Twilio configuration and delivery remain operator validation tasks.
