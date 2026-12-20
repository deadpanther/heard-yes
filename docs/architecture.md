# How a front-desk request becomes a verified change

The frontend presents conversations and staff controls. The backend owns identity,
confirmation, scheduling writes and durable workflow state. A model can request tools;
it cannot authorize a booking or grant a staff role by changing its wording.

```mermaid
flowchart LR
    Browser[Browser chat] --> Proxy[Next API proxy]
    Proxy --> Session[FastAPI and ChatSession]
    Session --> Agents[Routing and agent tools]
    Agents --> Consent[Identity and later confirmation]
    Consent --> Source[SQLite or FHIR scheduling source]
    Source --> Verify[Source read-back and reply verification]
    Verify --> Session
    Staff[Authenticated staff] --> Workflows[Revisioned workflow and callback services]
    Workflows --> Connectors[Approved connector call and durable receipt]
```

## Follow one caller turn

1. The browser sends a request through [the frontend API proxy](../frontend/src/app/api/[...path]/route.ts).
   It forwards only supported routes and methods. Session identifiers are bearer credentials.
2. [The chat router](../backend/app/api/routes/chat.py) obtains the conversation from
   [SessionStore](../backend/app/agent/session_store.py). It restores persisted sessions when needed.
3. [ChatSession.send](../backend/app/agent/runtime.py) updates the conversation, checks identity and
   triage state, routes work and invokes [agents](../backend/app/agent/agents.py) through provider-neutral models.
4. Agent tools call [the scheduling orchestrator](../backend/app/agent/orchestrator.py).
   A selected opening becomes a pending action and a read-back. The actual emitted read-back
   must be heard in the current conversation before a later confirmation can authorize the change.
5. The orchestrator rechecks identity, the pending action and current availability, then calls
   [EhrPort](../backend/app/ehr/port.py). The SQLite and FHIR adapters own source-specific operations.
6. [Verification](../backend/app/agent/verifier.py) rereads completed operations and checks the reply
   against evidence. An uncertain write is not a successful receipt and must not be blindly repeated.
7. [Persistence](../backend/app/agent/persistence.py) stores conversation and relevant state.
   A new session captures an immutable [configuration profile](../backend/app/agent/configuration.py).

The scripted Demo model exercises these same tools. It does not replace consent or source checks.
The disposable [quickstart](quickstart.md) uses that path without live providers.

## Keep authority at the correct boundary

| Boundary | Owning source | Constraint |
|---|---|---|
| Caller verification and confirmation | Agent runtime and orchestrator | Caller claims and model text cannot grant authorization |
| Personal staff identity and business scope | [Staff auth](../backend/app/workflows/auth.py) | Recheck current membership and role for protected operations |
| Approvals, execution and recovery | [WorkflowService](../backend/app/workflows/service.py) | Approve the exact revision; verify uncertain outcomes before reconciliation |
| Callback assignment and acceptance | [Escalation queue](../backend/app/agent/escalation.py) | Handover clears acceptance and stale revisions fail |
| Availability and booking | [SQLite adapter](../backend/app/ehr/sqlite.py), [FHIR adapter](../backend/app/ehr/fhir/adapter.py) | The configured source stays authoritative |
| Local duration, buffers and exceptions | [Booking policy](../backend/app/booking_policy/service.py) | Settings affect actual local availability and final writes; FHIR does not accept local overrides |
| Connector installation and dispatch | [Integration hub](../backend/app/integrations/hub.py) | Operators install trusted code; staff approval, consent and receipts govern each dispatch |

## Separate application storage from scheduling

[Application storage](../backend/app/db/database.py) holds sessions, staff identities, callbacks,
workflows and configuration. It can use SQLite or PostgreSQL. The local scheduling source always
uses its explicit SQLite path, even when application storage uses PostgreSQL. FHIR remains an
external scheduling source with its own conflict, authorization and recovery behavior.

Public opening-hours text describes the business. It does not authorize a booking. Likewise,
the Google Calendar connector mirrors an approved event; it is not a native availability source.

## Share conversations across text and voice

The [voice receiver](../backend/app/voice/receiver.py) feeds recognized turns into the same
session used by chat. LiveKit transports audio. Speech providers handle transcription and
optional synthesis. Interruption and shutdown matter because an unheard or interrupted
read-back cannot be treated as caller approval. Voice-provider changes need real transport
and interruption evidence beyond text tests.

## Extend without loading arbitrary code

The [connector SDK](../backend/connector_sdk/README.md) has an independent contract and example.
Installed plugins are trusted Python code with backend privileges. Their manifests are declarations,
not an operating-system sandbox. The model cannot install a plugin or load a module from a URL.

[Business profiles](business-profiles.md) select supported language, source fixtures and workflow
capabilities. [Offline business packs](offline-business-packs.md) export non-executable plans.
They do not create a runtime marketplace or grant new tools.

## Understand the deployment limits

One active backend worker is supported per business. Persisted sessions do not make live voice
receivers and in-memory conversations safe for unrestricted multi-worker routing. The runtime
ownership claim rejects a second active runtime. Multi-business hosting uses isolated processes
and storage, not a shared multi-tenant runtime. Automatic same-business failover remains future work.

Source publication, a successful synthetic test and real-patient acceptance are separate claims.
See [production readiness](production-readiness.md), [operations](operations.md) and the
[owner workspace](owner-workspace.md) for the supported operational controls.
