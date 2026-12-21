# Connectors

A connector carries one staff-approved message or calendar mirror to an outside service. Staff
approve the exact text first, the application records consent, and each approval is sent at most
once. Nothing a caller or a model says can choose a destination: every address and secret comes
from server configuration.

## What ships

| ID | What it does | Where it comes from | Off until you set |
|---|---|---|---|
| `sandbox.message` | Records a simulated message. Nothing leaves the server. | Built in | Always on |
| `smtp.email` | Sends one email through your STARTTLS server. | Built in | `SMTP_HOST`, `SMTP_FROM` |
| `twilio.sms` | Submits one text message through Twilio. | Built in | `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_FROM` |
| `phone.call` | Places one approved call through your LiveKit outbound trunk. | Built in | The outbound voice settings |
| `google.calendar` | Mirrors an approved appointment into one calendar. | Built in | See [Google Calendar onboarding](google-calendar-onboarding.md) |
| `microsoft.calendar` | Mirrors an approved appointment into one account's calendar. | Built in | `MICROSOFT_CALENDAR_ACCESS_TOKEN` |
| `slack.webhook` | Posts one approved message to a Slack channel. | `webhook_connectors` plugin | `SLACK_WEBHOOK_URL` |
| `webhook.signed` | Posts one approved message as a signed JSON event to your endpoint. | `webhook_connectors` plugin | `SIGNED_WEBHOOK_URL`, `SIGNED_WEBHOOK_SECRET` |

The [integration boundary](../backend/app/integrations/README.md) describes the built-in
connectors in detail. A calendar connector is a mirror. It never decides whether a slot is free.

## Turn on the webhook connectors

The `webhook_connectors` package is installed with the backend and stays off until you name it:

```dotenv
INTEGRATION_PLUGIN_MODULES=["webhook_connectors"]
```

Both connectors then appear in the staff workbench under **Connectors**, marked unavailable until
their own settings are valid. The package reads its settings from the process environment. Docker
Compose passes `backend/.env` that way. For a local run, load the file yourself:

```sh
cd backend
uv run --env-file .env fastapi dev app/main.py
```

A message for either connector uses the recipient `configured-webhook`. Any other recipient is
refused before a request is made.

### Slack

1. In Slack, create an incoming webhook for the channel that should receive messages.
2. Set `SLACK_WEBHOOK_URL` to that address. Only `https://hooks.slack.com/services/...` is accepted.

The message is the approved subject in bold, then the approved text. Characters that Slack reads
as mentions or links are escaped, so approved text cannot ping a channel. Slack's answer confirms
that it took the message. It does not confirm that anyone read it.

Treat the webhook address as a secret: anyone who has it can post to that channel.

### Signed webhook

Use this for your own service or an automation tool that accepts an HTTPS POST with a JSON body.

```dotenv
SIGNED_WEBHOOK_URL=https://automation.example.com/hooks/front-desk
SIGNED_WEBHOOK_SECRET=whsec_...
```

Create the secret once and give the same value to the receiver:

```sh
python3 -c "import base64, os; print('whsec_' + base64.b64encode(os.urandom(32)).decode())"
```

Each request looks like this:

```http
POST /hooks/front-desk
content-type: application/json
webhook-id: evt_441384d93c843197af1a2250f9759147
webhook-timestamp: 1800000000
webhook-signature: v1,<base64 HMAC-SHA256>

{"data":{"body":"Ticket ESC-0001 (urgent) needs staff attention.","subject":"Callback queue alert"},"timestamp":"2027-01-15T08:00:00Z","type":"communication.approved"}
```

`data` holds the approved subject and text, plus the appointment reference, start, end and time
zone when the message has them. The signature follows the
[Standard Webhooks](https://www.standardwebhooks.com/) scheme: HMAC-SHA256 with the decoded secret
over `<webhook-id>.<webhook-timestamp>.<body>`. Verify it with one of that project's libraries:

```python
from standardwebhooks import Webhook

event = Webhook(secret).verify(raw_body, request_headers)  # raises if the signature or age is wrong
```

The receiver should do three things:

- Verify the signature against the raw body, before parsing it.
- Reject old timestamps. The libraries do this.
- Ignore a `webhook-id` it has already handled. The ID is the same for one approved message.

Any 2xx answer counts as accepted. A 4xx answer marks the task failed, and staff can correct and
resend it. A redirect, a 408, a 5xx or a dropped connection marks it uncertain, and staff must check
the receiver before anyone sends again. Requests are never retried automatically.

`SIGNED_WEBHOOK_URL` must be HTTPS without credentials in the address. For a receiver on a private
network that has no certificate, `SIGNED_WEBHOOK_ALLOW_HTTP=true` permits plain HTTP. The
signature still proves who sent the event, but the text travels unencrypted.

### Send staff alerts to Slack

The [callback queue alerts](operations.md#configure-generic-staff-alerts) can use either connector:

```dotenv
STAFF_ALERTS_ENABLED=true
STAFF_ALERT_CONNECTOR=slack.webhook
STAFF_ALERT_RECIPIENT=configured-webhook
```

Startup refuses this pairing when the package is not enabled, the connector's own settings are
missing or the recipient is not one it accepts. Alert text holds only the ticket reference,
urgency and whether the callback is new or overdue.

### What leaves the server

For any other message, staff decide what the text says. Slack, or whoever runs your endpoint, then
holds that text. Keep customer and patient details out of these messages unless your agreements
with that service cover them.

## What connectors do not do yet

- **Customer-facing channels as plugins.** WhatsApp, or another text or email provider, cannot be
  added safely as a plugin today. Opt-out records, inbound STOP handling and the rule for when a
  caller's yes counts as consent are tied to `twilio.sms` and `smtp.email`. A plugin channel would
  have no opt-out record at all, so none ships.
- **Booking.** A connector never decides availability. Using a calendar as the booking source is a
  separate design, tracked in [issue #19](https://github.com/deadpanther/heard-yes/issues/19).
- **Inbound events.** Connectors send. Nothing here receives a webhook and changes a record.
- **Microsoft Teams.** Not included. Its webhook format was not verified.

## Add your own

Follow the [connector SDK guide](../backend/connector_sdk/README.md). A plugin is an installed
Python package that you review as application code. The `webhook_connectors` source under
`backend/connector_sdk/plugins` is a working example of a connector that calls a real service,
with tests that use a fake transport.

## What was checked

The webhook connectors have offline tests against a fake transport and one run through the real
backend against a local receiver. The signature was verified with the `standardwebhooks` Python
library, version 1.4.2, on December 20, 2026. Nothing was sent to a live Slack workspace.
