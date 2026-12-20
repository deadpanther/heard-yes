# Owner and staff feature roadmap

Prepared November 13, 2026. Primary users: business owners and front-desk staff, selected by the project owner. Caller experience and developer extensibility support that primary workflow.

## Product goal

An owner can connect a business, control what the assistant may do, see the day's work, recover failed handoffs, and verify completed outcomes. Staff can find a request, understand its context, take ownership and finish the next step without moving between disconnected tools.

This is a feature-discovery and delivery plan, not a claim that every candidate has been implemented or requested in interviews. Priorities reflect the repository audit, the owner's selected audience and published competitor capabilities. Validate the larger items with operating businesses before committing to them.

## Implemented owner release

The owner workspace now includes `/overview`, `/staff`, `/workbench`, `/team`, `/booking`, `/diagnostics` and the guided setup at `/admin`. Individual pages keep credentials in memory and clear them before staff navigation.

- Search by caller name, phone, ticket, reason, requested action and acknowledged owner. Search ignores common accent differences and supports formatted phone numbers.
- Priority filters, including urgent/emergency together, and ownership filters for acknowledged or unacknowledged work.
- Matching-result counts, clear controls and a useful empty state. Search and filters stay in page memory and reset on sign-out.
- Full-history private POST search, exact totals, priority-first paging and version-checked handover. A new assignee must accept separately; assignment is not acknowledgement. Substring text matching scans the filtered history rather than using a full-text index.
- A backend ordering fix: select the highest-priority open requests before applying the load limit. Previously, a new emergency after 200 older routine requests could be omitted entirely.

The owner overview shows full supported-work counts and bounded attention previews, with disabled/unavailable sections explicit. It links failures and uncertain outcomes to the authorized workbench, with no automatic resend. Team administration enrolls, revokes and rotates personal access while protecting the last admin. Booking rules change actual local availability and final booking checks. Diagnostics separates configuration from observed model outcomes. Guided setup supports isolated scripted draft previews and immutable revision restoration.

The local source still supports one service/duration per existing provider. An independent multi-service catalog, provider/location enrollment and native external-calendar booking remain future work. Existing authentication, clinic isolation, confirmation and staff approval rules still govern all actions.

## Feature catalog

Status is based on the checked code and current guides. **Partial** means useful foundations exist but the full user workflow below is incomplete. P0 is next release, P1 follows the operational baseline, and P2 needs validated demand or domain-specific design. Priority is a product recommendation, not a numeric market score.

### See the work and get it done

| ID | Feature / priority | Current position | Acceptance outcome |
|---|---|---|---|
| O01 | Callback search and triage / P0 | Implemented with full-history server paging | Staff can combine caller search, priority and ownership filters, clear them, and see exact matching totals |
| O02 | Owner daily overview / P0 | Implemented needs-attention overview; five-item previews with full counts | Show open unowned callbacks, tasks awaiting review, failed/uncertain deliveries and next actions in one authenticated view; show each section's data freshness and availability |
| O03 | Full-history search and paging / P0 | Implemented private server search and paging; status/order indexes, substring scan for text | Authorized search, exact totals and priority-first paging; no search terms in URLs or logs. A dedicated full-text index remains a scaling improvement |
| O04 | Team ownership and handover / P0 | Implemented versioned assignment, separate acceptance, role checks and audit | Assign/reassign callbacks, see who accepted the work, record handover and prevent silent ownership theft or stale updates |
| O05 | Callback due times and escalation / P1 | Partial: urgency and textual callback ETA | Explicit business-time due timestamps, owner-controlled escalation rules, holiday-aware clocks and staff acknowledgement; distinguish an alert sent from a person accepting it |
| O06 | Actionable customer timeline / P1 | Partial: saved sessions, tickets and curated identity-bound memory | Authorized staff can see relevant appointments, requests and contacts with source/time, distinguish verified identity from caller claims, and correct staff notes |
| O07 | Shift briefing and digest / P1 | Missing as an owner feature | An opt-in summary lists unfinished work and accountable owners; links require sign-in and messages exclude unnecessary personal information |

### Schedule the business's real work

| ID | Feature / priority | Current position | Acceptance outcome |
|---|---|---|---|
| O08 | Native calendar booking / P0 design, P1 delivery | Missing; Google connector is an approved event mirror | Choose a calendar as the authoritative scheduling source; check conflicts, book, verify, cancel and reconcile uncertain writes; start with one provider |
| O09 | Provider service controls / P0; independent catalog / P1 | Implemented local per-provider duration/buffers; independent catalog and eligibility management remain partial | Owners edit current provider duration/buffers and windows. Multiple services per provider and provider/location enrollment need a separate source contract |
| O10 | Working hours, holidays and time off / P0 | Implemented local weekly windows and date exceptions; FHIR remains authoritative | Separate public hours from bookable hours; local closed days, special hours and time off affect actual availability and final booking checks |
| O11 | Staff agenda and manual scheduling / P1 | Missing as a complete staff UI | Authorized staff can inspect day/week availability, create or move bookings with conflict checks, and audit changes through the same authoritative adapter |
| O12 | Self-service appointment management / P1 | Partial: conversational booking/rescheduling/cancellation | Secure, expiring links let the correct customer inspect or change one booking; recheck authorization and availability at execution |
| O13 | Better waitlist and reminders / P1 | Existing automation and consent/approval foundations | Owner setup explains what is enabled, staff can inspect pending offers/reminders and failures, and an accepted offer still requires verified booking |
| O14 | Resource, group and recurring bookings / P2 | Missing | Model rooms/chairs/tables/capacity and series exceptions explicitly; a provider slot cannot stand in for all these resources |

### Handle communication and handoff

| ID | Feature / priority | Current position | Acceptance outcome |
|---|---|---|---|
| O15 | Unified conversation inbox / P1 | Partial: shared text/voice conversation; callbacks separate from workbench | A staff inbox joins authorized conversation context and next actions; distinguish customer messages, staff notes and generated drafts |
| O16 | Staff/department routing / P1 | Partial: configured telephony transfer and callbacks | Choose destination by topic, location and staffed hours; detect transfer failure and create an owned follow-up rather than claim successful handoff |
| O17 | Two-way SMS / P1 | Partial: outbound reviewed SMS and inbound opt-outs | Receive and continue consented conversations, handle identity and threading, preserve shared-number suppression, and escalate ambiguous ownership |
| O18 | WhatsApp and website embed / P2 | Missing as supported product channels | A branded embeddable entry point and one messaging adapter share the same identity, consent, delivery and session boundaries |
| O19 | Supported languages and accessibility / P1 | Partial: responsive pages and browser speech behavior | First prove one additional language end to end, including dates, confirmation and escalation; test keyboard/screen-reader and mobile journeys |
| O20 | Missed-call recovery / P1 | Partial: escalation and outbound connectors | Detect an actual missed/failed call, record why, and offer a consented staff-approved callback or message without uncontrolled retries |

### Control quality, cost and reliability

| ID | Feature / priority | Current position | Acceptance outcome |
|---|---|---|---|
| O21 | Connection and provider diagnostics / P0 | Implemented model observations and configuration-only voice/connector checks | Distinguish missing settings, rejected credentials, exhausted credit and service failure; evidence is worker-local and lost on restart. No live provider probe is implied |
| O22 | Operational analytics / P1 | Partial: logs and bounded queue counts | Define completed booking, human handoff, acknowledged callback and failed delivery; show denominators, time range and missing events before rates or ROI |
| O23 | Spending controls / P1 | Partial: rate limits | Show provider usage and labelled cost estimates, configure budgets and alerts, and explain degraded behavior when providers stop; usage estimates are not billing receipts |
| O24 | Scenario preview and configuration versions / P0 | Implemented scripted draft scenarios, history/diff and restore-as-new-revision | Staff tests candidate settings against synthetic scenarios before publication, sees what changed and creates a new revision when rolling back |
| O25 | Call quality review / P1 | Partial: transcript inspection, verifier and offline tests | Review selected calls/tool outcomes, mark an issue, trace it to agent/configuration version and preserve a redacted regression case |
| O26 | Delivery-failure recovery center / P0 | Implemented overview-to-workbench recovery entry points over existing durable controls | Surface failed and uncertain operations with role-appropriate reconciliation actions; no generic retry button for an uncertain external write |

### Run and grow the business

| ID | Feature / priority | Current position | Acceptance outcome |
|---|---|---|---|
| O27 | Guided connection enrollment / P1 | Partial: guided business setup; secrets and Google refresh credentials remain operator-managed | Complete one provider's consent/revocation flow with encrypted per-business credentials and a test that says exactly what was validated |
| O28 | Knowledge import and review / P1 | Partial: editable bounded public facts and website reference | Import approved public pages/documents, preview facts, attach provenance and review changes before the assistant uses them; retrieved instructions cannot grant tools |
| O29 | Personal staff access management / P0 | Implemented admin enrollment/revocation/local token rotation; no email invitations | Individual staff, current business and revisions are checked transactionally. Existing OIDC enrollment/recovery remains operator-managed |
| O30 | CRM sync and lead follow-up / P2 | Partial: request intake, contacts in source systems and reviewed communication connectors | Sync defined fields to one CRM, deduplicate safely, expose conflicts and follow consent/approval rules for follow-up |
| O31 | Deposits and payments / P2 | Billing requests exist; no payment product | Hosted payment links and signed status callbacks; distinguish request, payment and refund authority; never collect card details through model chat |
| O32 | Multi-location owner console / P2 | Partial: isolated processes/storage and hostname routing per business | An owner can access authorized locations, local hours and diagnostics without changing global settings per request or sharing clinic credentials |
| O33 | Backup, retention and audit controls / P1 | Partial: deployment procedures and access/event records | Operators can inspect backup/restore evidence, apply retention policy and export authorized audit records with a clear data scope |

## First release scope

The first owner release delivers O02, O03, O04, O10, O21, O24, O26, O29 and the existing-provider portion of O09. It does not deliver an independent multi-service catalog, native calendar sourcing, additional messaging channels or payments. The reported duplicate-read-back consent edge case also has a regression and fix.

Run the isolated owner acceptance journey from the repository root:

```sh
uv run --locked --project backend python scripts/rehearse_pilot.py --suite owner
```

This runs against disposable synthetic records without inherited credentials. It is backend/HTTP evidence, not live provider, vendor, browser-layout or clinical validation.

Suggested sequence:

1. Finish the callback workflow: full-history paging/search, deliberate reassignment, structured due times and the previously reported confirmation/read-back regression.
2. Add an authenticated daily overview that aggregates existing state. A missing/unavailable section must stay visibly unavailable; do not convert failed fetches into a zero count.
3. Provide editable services, bookable hours and exceptions, with schema and adapter contract coverage. Public hours text cannot silently change scheduling authority.
4. Add safe connection diagnostics and a scenario preview that makes model/provider failures understandable. Build on existing configuration revisions and the synthetic pilot instead of inventing another runtime.
5. Implement native calendar scheduling with one design partner and one provider. Browser OAuth enrollment depends on the token-storage and business-isolation design.
6. Expand channels, reporting and payments only after the core workflow has evidence and an owner who will maintain the integration.

This sequence is dependency-driven rather than a delivery-date promise. Native calendar support, strong customer authentication and multi-location access need explicit designs; they are not small connector or UI changes.

## Business-specific additions

Enable the relevant domain module rather than showing every business every setting:

- **Clinic:** visit-type/provider/payer rules, authorized intake and referral follow-through, EHR evidence, strong patient/caregiver authentication and staff-reviewed clinical requests. Do not introduce autonomous diagnosis, prescribing or pharmacy transmission as generic front-desk features.
- **Salon/wellness:** service duration, staff skills, turnaround buffers, packages, deposits and cancellation policies.
- **Restaurant/bar:** party size, seating capacity, table allocation, booking windows and event exceptions. The current host-appointment starter is not a table-inventory engine.
- **School/university:** visitor check-in and administrative scheduling first. Guardian authorization, student records and SIS/LMS changes need institution-specific permissions and integrations; the starter is not an enrollment or safeguarding system.

## Evidence for the priorities

[Retell's quality-assurance offering](https://www.retellai.com/features/ai-qa) emphasizes inspecting call outcomes, tool behavior and operational failures. [Goodcall's handoff description](https://www.goodcall.com/how-it-works) covers routing to people/departments and callbacks. [Cal.com's buffer documentation](https://cal.com/blog/what-is-buffer-time-learn-how-to-use-buffer-times-in-scheduling) illustrates how availability rules affect the real bookable schedule. These support researching owner operations and scheduling depth; they do not prove our users want every feature or establish our performance against those products.

Local implementation boundaries are documented in [business profiles](business-profiles.md), [operations](operations.md), [Google Calendar onboarding](google-calendar-onboarding.md) and [production readiness](production-readiness.md).

## Validate before expanding

Ask owners to complete five tasks: configure a real service and closed day, find an unowned request, accept a handoff, inspect a failed operation, and verify what the assistant completed. Observe where they need developer help. Have staff use the first release over repeated shifts before prioritizing another channel.

Measure successful task completion, unresolved requests, time to acknowledge, verified booking outcomes and repeat staff use. Collect only consented, necessary operational data. Do not turn bounded lists into full-business metrics, synthetic tests into live success rates, or activity counts into revenue claims.
