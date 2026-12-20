# Admin configuration design frame

The user asked to start the app and provide an admin view to configure its voice agent,
alongside a client view to use it. The client is running on port 3000, with this backend
on 8100 and local LiveKit on 7880. Port 8000 belongs to another application.

## Scope

Add an authenticated admin page and persistent, revisioned configuration for greeting,
model selection and supported voice behavior. Keep the existing client chat and voice
flow, with an explicit client URL. Credentials, business identity, workflow permissions,
clinical rules and confirmation safety remain server-owned. There is no public signup
or API-key disclosure. Keep the selected OpenAI model unchanged during implementation;
live AI tests remain blocked by exhausted credits.

## Candidate boundaries

1. Store configuration as a pending revision and apply it at startup. The UI reports
   active and pending revisions and states when a restart is required.
2. Resolve an immutable configuration snapshot when a conversation starts. Persist it
   with the session and use it throughout models, text, voice and reloads. Saves apply
   to new conversations without modifying active calls.

## Selection rubric

Score each criterion from 0 to 4 using concrete contracts and source references:

- Admin and clinic authorization, bounded input, audit, concurrency and secret exclusion.
- Consistent settings across text, voice, lazy agents, cache eviction and restart.
- A small ownership boundary with no live mutation of global settings or authority changes.
- A useful admin workflow with truthful save/apply feedback and a working client path.
- Compatibility with existing sessions, default behavior and focused executable tests.

The candidates produce design documents and unimplemented interface sketches only.
Root selects and implements the design after the independent cross-judge.
