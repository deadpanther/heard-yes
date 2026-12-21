# Configure callback alerts and appointment reminders

Automatic delivery is off by default. Use synthetic data and `sandbox.message` first. The sandbox produces local receipts without contacting a provider.

## Enable the worker

Set these backend environment values, then restart the backend:

```dotenv
WORKFLOW_ENABLED=true
AUTOMATION_ENABLED=true
AUTOMATION_POLL_SECONDS=30
CLINIC_TIMEZONE=America/New_York
REMINDER_MAX_LATENESS_SECONDS=3600
```

The worker runs inside the single backend process. Do not add replicas to increase throughput. Jobs, claims, and outcomes are stored in the application database. A worker lease that expires becomes uncertain and is never retried automatically. Review the linked workflow and provider before taking further action.

An EHR failure before an execution claim marks the job failed without locking the approved communication. If a restart leaves a job uncertain while its workflow is still approved, verify that no execution was claimed and select **Close verified uncertain job** with an evidence note. If the workflow itself is running or uncertain, first verify the external result and reconcile the workflow. Closing a job records staff verification; it never resends a message. A newer approved workflow revision is not blocked by an older job. Re-scheduling a cancelled or closed revision is refused; review and approve a new revision instead.

## Configure generic staff alerts

Set an explicit staff destination:

```dotenv
STAFF_ALERTS_ENABLED=true
STAFF_ALERT_CONNECTOR=sandbox.message
STAFF_ALERT_RECIPIENT=synthetic-staff-inbox
```

Enabling this policy authorizes the fixed staff-alert template for that reviewed destination. For real delivery, choose `smtp.email` or `twilio.sms` and configure the provider separately, or send alerts to Slack or your own endpoint with the [webhook connectors](connectors.md#send-staff-alerts-to-slack). Confirm that the receiving staff agreed to operational alerts. The `automation:staff-alert` service principal records the configured policy hash in its approval event. It does not impersonate an individual staff reviewer.

Alerts contain only the ticket reference, urgency, and whether the callback is new or overdue. They omit patient details, the call reason, transcript, and session credential. Staff open the authenticated callback queue to see the case.

An open, unacknowledged ticket can generate one initial alert and one overdue alert. The overdue thresholds are 60 seconds for emergency tickets, one hour for urgent tickets, and 24 elapsed hours for routine tickets. These are operational escalation thresholds, not response guarantees or business-hour calculations. A ticket first discovered after its threshold generates only the overdue alert. Acknowledgement or resolution stops further waiting alerts. Messages already dispatched cannot be recalled.

An ambiguous or malformed legacy ticket timestamp produces a single **time-review** alert instead of stopping the worker. Staff must verify the ticket time in the queue. Other reminders and lease recovery continue normally.

Inspect the alert's communication task and receipt in `/workbench`. Accepted means the provider accepted the request; it does not establish staff acknowledgement. Twilio delivery callbacks remain optional. Failed or uncertain sends need staff review. In-memory fallback tickets created during a database failure cannot be discovered by this durable worker; operators still need a separate failure-monitoring process.

## Acknowledge a callback

The callback queue at `/staff` supports search by caller name, phone, ticket, reason,
requested action and acknowledged owner. Combine search with priority and ownership
filters to find urgent or unacknowledged work. Clear search and filters to return to
the selected Open/Resolved/All status, starting at page one.

Search uses a private POST body across saved history and this worker's unsaved fallback
requests. The backend selects open requests before resolved ones, then emergency/urgent/routine
and oldest first, before paging. The matching total covers the full search; ownership/priority
counts labelled "on this page" describe that page only. Search text stays in page memory and
clears on sign-out. Arbitrary text substrings scan the filtered history; this is not a full-text index.

Personal staff can hand over an accepted callback with a reason; personal admins can
assign/reassign open work. The recipient must accept it separately. Every HTTP mutation
uses the displayed revision; a conflict requires a refresh, not an automatic replay.
The [owner workspace guide](owner-workspace.md) covers team access, booking rules and diagnostics.

Open `/staff` with an enrolled personal token or OIDC credential. Select **Acknowledge ownership** to record who is handling the ticket. Mark it resolved after the callback work is complete. Read, acknowledgement, and resolution events are audited. The shared legacy operator token remains supported, but it identifies only `legacy-operator`.

Acknowledgement and resolution events record actual state changes. Repeating the same action does not create another change event or replace the first owner. In-memory fallback tickets can be acknowledged and resolved if durable auditing is available; those changes remain process-local because the ticket was not saved. If auditing is still unavailable, the action fails rather than claiming a recorded change.

Operational staff roles are operator, nurse, clinician, and admin. Auditors cannot read this patient-facing callback queue. Cross-clinic credentials are refused. Revoke personal credentials with `python -m app.workflows.cli revoke-user` when access ends.

## Schedule an approved reminder

1. Create a communication request in `/workbench` with a patient reference, appointment reference, supported message connector, and exact message text.
2. Enter the current appointment start and end as ISO timestamps with UTC offsets. These approved fields must match the EHR appointment before a schedule can be created.
3. Record consent to the exact message and destination, then approve the revision. Changing protected communication fields clears consent and approval.
4. Under **Delivery timing and preferences**, choose a send time in your device's local time zone. Select **Schedule approved reminder** using an active personal staff identity.
5. Inspect the job and its linked workflow receipt. Use **Cancel waiting delivery** to stop a job that has not started. Create a new approved revision to schedule different delivery details.

The worker rechecks staff access, approval revision, channel opt-out, appointment patient, appointment status, and the captured appointment details. A changed appointment or expired delivery window stops the job instead of rewriting the message. Reminders expire at the earlier of appointment start or `REMINDER_MAX_LATENESS_SECONDS` after their scheduled time. The source read is a point-in-time check, not a lock on a remote EHR.

Only `sandbox.message`, `twilio.sms`, and `smtp.email` support scheduled reminders in this increment. Calendar mirrors and installed plugins remain manual. An active schedule blocks manual execution of the same workflow. An uncertain job is not a retry button; inspect and reconcile its linked workflow first.

## Work the waitlist

Callers can join a waitlist when no time suits them. Scheduling hands them to the waitlist role. It reads back the provider and the date window from what the caller already said, and records the entry after a later yes. Code builds the entry:

- It resolves the provider from the directory.
- It limits the window to 60 days.
- It notes the patient's current appointment with that provider, if any. Only earlier openings are offered.
- It records consent to texts only when a 10-digit number is on file.

With `AUTOMATION_ENABLED=true`, the worker checks open entries every `WAITLIST_SWEEP_SECONDS` (default 300). It handles the oldest entries first, up to `WAITLIST_OFFERS_PER_SWEEP` (default 50) per pass; the workflow list it reads stops at 200 entries. For each entry it looks for the first free slot that the patient can really book: no clash with their own appointments, the age and new-patient rules met, and not held by another caller. Then it does one of two things:

- **Texting allowed:** it drafts a "Waitlist opening offer" communication and leaves it for staff approval. Nothing is sent without approval. A clinic's text never names the doctor, specialty or reason, because texts show on lock screens. It says the time isn't held and that STOP opts out.
- **Texting not allowed:** this covers no textable number, no consent, or an opt-out. The opening is recorded on the waitlist entry as a `waitlist_opening` event, so staff can phone the patient. The read-back only promises that staff *may* call. Look for these events on open entries.

Lifecycle:

- Each entry has one opening in play at a time: either a drafted offer or one opening noted for a call.
- An unapproved offer whose slot is gone is cancelled, and the next opening is used. A slot withdrawn because another caller briefly held it is not offered to that entry again.
- An entry closes once its latest date passes, or once the patient holds an earlier appointment with that provider. If they held none, any appointment in the window closes it. A drafted offer left over from a closed entry is cancelled.
- In the workbench, approving an entry keeps matching running. Executing, rejecting or cancelling it stops matching.
- Several patients waiting on the same provider can be offered the same slot. The first to call gets it.
- Approving an offer only sends the text. The patient still books by calling, through the usual read-back and yes.

Sending offers automatically, without staff approving each one, would be a policy change and is not built.

## Record channel opt-outs

Use the communication task's **Patient channel preference** form and provide an evidence note. An opt-out blocks both manual and scheduled messages for that patient and connector, regardless of destination. Renewed channel consent requires a personal staff identity and its own evidence note. Each message still needs exact-message consent and approval.

Staff-recorded preferences remain patient-specific. Optional signed inbound SMS handling adds a number-level suppression, including for shared numbers and messages without a patient reference. A preference change cannot undo a send whose execution claim has already committed.

## Configure inbound SMS opt-outs

Set `TWILIO_INBOUND_CALLBACK_URL=https://<your host>/api/webhooks/twilio/inbound` and configure that exact incoming-message URL in Twilio. `TWILIO_AUTH_TOKEN`, `TWILIO_ACCOUNT_SID`, and the receiving `TWILIO_FROM` number must match the clinic configuration. The endpoint stays off until its URL and token are present. It continues recording suppression when the workflow UI is disabled.

The callback verifies the signature over the configured URL and all form parameters. It also checks the account, receiving number, message identifier, and unambiguous fields. It supports [Twilio Advanced Opt-Out's `OptOutType`](https://www.twilio.com/docs/messaging/tutorials/advanced-opt-out) and exact default STOP-family keywords when that parameter is absent. Configure localized or custom keywords with Advanced Opt-Out. The application returns empty TwiML and sends no additional confirmation message.

A STOP suppresses the exact SMS number across this clinic's Twilio sends, cancels waiting reminders to that number, and blocks subsequent execution claims. It requires no patient lookup and does not expose whether the sender has a chart. Inbound processing stores recipient digests and event metadata, not phone numbers or message bodies. A digest is an index, not anonymization. Include these records in the clinic's private retention and backup policies.

A START records a pending resumption request but does not clear the local block automatically. Signed callbacks do not establish event order. In the SMS communication task, personal staff verify the provider history and caller intent, then select **Verify SMS resumption for this number** with an evidence note. The confirmation is tied to the exact workflow revision and latest STOP event. A newer STOP invalidates stale confirmation. Replays of previously recorded events have no additional effect.

Resumption does not clear patient-specific channel opt-outs, approve a message, resend anything, or restart cancelled jobs. Real Twilio suppression behavior, inbound delivery, sender configuration, and consent handling still need provider and clinic validation. Only the configured receiving number is supported; sender pools and other messaging channels need separate adapters.

The API exposes `GET /staff/automation/jobs`, `POST /staff/automation/jobs/{id}/cancel`, `POST /staff/automation/jobs/{id}/close`, and `POST /staff/workflows/{id}/schedule`. Closing requires a personal staff identity and an evidence note. Job lists return at most 200 entries. Jobs and communication preference events need the same encrypted backup, retention, monitoring, and access review as other application data.
