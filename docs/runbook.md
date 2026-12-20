> For a public server, use [the production deployment guide](deployment.md). The container commands here are for local development.

# Runbook: Open Front Desk

Three processes:
- **Backend:** FastAPI, `backend/`, port 8000.
- **Frontend:** Next.js, `frontend/`, port 3000. It proxies `/api/*` to the backend.
- **LiveKit:** port 7880, voice only. The browser's mic goes to LiveKit, and a backend "receiver" in the same room transcribes the caller with Deepgram and speaks replies with Cartesia.

Text chat needs only the backend, the frontend and an LLM key.

## 1. Setup

```bash
cd backend
uv sync                       # Python 3.12 + deps from uv.lock
cp .env.example .env          # then fill in keys; never commit .env
cd ../frontend
npm ci
cp .env.example .env.local    # optional: only if the backend isn't on localhost:8000
```

The app database (`backend/data/ehr.db` by default) is created on first start. With `EHR_BACKEND=sqlite` it also contains the seeded mock EHR. With `EHR_BACKEND=fhir`, it holds app data and the appointment number counter; clinical records stay in FHIR. Use a separate database for each EHR source and preserve its backups. See [EHR setup and recovery](ehr-integration.md).

## 2. Environment variables

The backend reads `backend/.env`, overridden by real environment variables. See `backend/.env.example` for every setting.

| Variable | Needed for | Notes |
|---|---|---|
| `AGENT_MODEL` | always | `provider:model`, e.g. `openai:gpt-5` or `anthropic:claude-opus-5-5`. `SUPERVISOR_MODEL`, `SCHEDULING_MODEL` and `TRIAGE_MODEL` override it per agent. |
| `ANTHROPIC_API_KEY` / `OPENAI_API_KEY` | always | Each provider used by any of the model settings needs its key. `/ready` returns 503 naming the missing one. |
| `DATABASE_PATH` | always | Default `data/ehr.db`, relative to `backend/`. Startup fails if it can't be written. |
| `CLINIC_TIMEZONE` | servers not on clinic time | IANA zone, e.g. `America/New_York`. Doctor hours and appointment times are clinic wall-clock times, so every scheduling "now" is taken in this zone. Unset: the server's local time, with a startup warning. An unknown zone stops startup. |
| `LIVEKIT_URL`, `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET` | voice | Local: `ws://localhost:7880`, `devkey`, `secret`. |
| `LIVEKIT_PUBLIC_URL` | voice, containers | The URL handed to the browser, when it differs from `LIVEKIT_URL`. |
| `DEEPGRAM_API_KEY` | voice | Speech to text, with the default `VOICE_STT_PROVIDER=deepgram`. |
| `CARTESIA_API_KEY` | voice output | With the default `VOICE_TTS_PROVIDER=cartesia`. Without it the browser speaks replies itself. |
| `VOICE_STT_PROVIDER`, `VOICE_TTS_PROVIDER` | other speech providers | A built-in name or `package.module:factory`. See [Choose or add a voice provider](voice-providers.md). |
| `LOG_LEVEL` | | Level for `app.*` loggers. Default `INFO`. |
| `RATE_LIMIT_MESSAGES_PER_MINUTE` | | 30 per IP and per session; 0 disables. |
| `RATE_LIMIT_TTS_PER_MINUTE` | | 60. |
| `RATE_LIMIT_VOICE_PER_MINUTE` | | 10. |
| `RATE_LIMIT_SESSIONS_PER_MINUTE` | | 20 per IP. |
| `MAX_REQUEST_BODY_BYTES` | | 65536. Larger request bodies get 413. |
| `STAFF_API_TOKEN` | staff queue | Turns on `/staff`. At least 32 characters (`openssl rand -hex 32`). Unset: `/staff/*` returns 404. See [Escalation tickets](#8-escalation-tickets). |
| `RATE_LIMIT_STAFF_PER_MINUTE` | | 20 failed staff-token attempts per IP. A valid token is never limited, so guessing can't lock staff out. |
| `FORWARDED_ALLOW_IPS` | behind a proxy | A uvicorn setting. See [Rate limits](#5-rate-limits-and-request-limits). |

**Voice progress acknowledgement (`VOICE_FILLER`, default `true`).** When a voice reply needs a tool round (another model call), the agent says a short neutral phrase such as "One moment." or "Let me check." while it works, so the caller hears something sooner. The phrase is not a reply: it is never added to the transcript or shown in the chat. The reply waits for it to finish (at most 3 s, in case its audio stream stalls), and talking over it stops it like any agent speech. Text chat never gets one. Set `VOICE_FILLER=false` to turn it off. Each `voice_turn` log line has `filler` (true when one played). Its `to_first_audio_ms` counts the phrase, and `reply_first_audio_ms` times the reply itself.

The frontend reads these when `npm run dev` starts, and bakes them in at `npm run build`; rebuild after changing them:
- **`BACKEND_URL`:** where the `/api/*` proxy (`src/app/api/[...path]/route.ts`) forwards. Default `http://localhost:8000`. Unlike the others, it is read **at run time**.
- **`LIVEKIT_PUBLIC_URL`:** LiveKit origins allowed by the page's CSP `connect-src`. Default `ws://localhost:7880`. It's a space-separated list, and each `ws(s)://` URL also allows its `http(s)://` twin.

## 3. Start and stop

| What | Start | Stop |
|---|---|---|
| LiveKit (voice only) | from `backend/`: `livekit-server --dev --config livekit.dev.yaml` | Ctrl-C |
| Backend, dev | from `backend/`: `uv run fastapi dev app/main.py` (auto-reload, port 8000) | Ctrl-C |
| Backend, prod-like | from `backend/`: `uv run uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1 --no-access-log` | Ctrl-C / SIGTERM |
| Frontend, dev | from `frontend/`: `npm run dev` (port 3000) | Ctrl-C |
| Frontend, prod-like | from `frontend/`: `npm run build && npm run start` | Ctrl-C |
| Everything in containers | from the project root: `docker compose up --build` (frontend on :3100, backend on 127.0.0.1:8100) | `docker compose down` (the DB volume survives; `down -v` deletes it) |

`livekit.dev.yaml` keeps media on loopback. Plain `livekit-server --dev` advertises the LAN IP, which a Mac firewall can block, and voice start then fails with 502. Don't edit that file for local work.

On shutdown the backend leaves and deletes any open voice rooms.

## 4. Health and readiness

- **`GET /health`:** liveness. 200 `{"status":"ok"}` whenever the process serves requests. The container healthchecks use it.
- **`GET /ready`:** readiness. It returns 200 when the DB takes a real write (a table created and rolled back) and every configured model provider has a key. Otherwise it returns 503 and names what's missing, never values:

  ```json
  {"status":"unavailable","missing":["DATABASE_PATH (not writable)","OPENAI_API_KEY"],
   "optional_missing":{"voice":["DEEPGRAM_API_KEY"],"tts":[]}}
  ```

  `optional_missing` is informational. Voice and TTS are optional because text chat works without them.

**Startup refuses to run, with every problem listed, when:**
- more than one worker is configured;
- a model spec is bad;
- `VOICE_STT_PROVIDER` or `VOICE_TTS_PROVIDER` names a provider that can't be loaded;
- a numeric setting is out of range (e.g. `SESSION_CACHE_SIZE=0`, `DEEPGRAM_EOT_THRESHOLD=2`);
- `DATABASE_PATH` can't be created or written.

A missing LLM key only logs a warning at startup, because `/ready` reports it.

## 5. Rate limits and request limits

**Rate limits:**
- They are token buckets, in process.
- Each request takes one token from its client-IP bucket and, on session routes, one from the session's bucket. Both must have a token.
- A limit of N per minute allows a burst of N and refills N per minute.
- Over the limit, the response is 429 with `Retry-After: <seconds>` and `{"detail": "Too many requests. Please wait N seconds and try again."}`, which the chat UI shows.

| Route | Setting | Keys |
|---|---|---|
| `POST /chat/sessions` | `RATE_LIMIT_SESSIONS_PER_MINUTE` | IP |
| `POST /chat/sessions/{id}/messages` | `RATE_LIMIT_MESSAGES_PER_MINUTE` | IP + session |
| `POST /chat/sessions/{id}/tts` | `RATE_LIMIT_TTS_PER_MINUTE` | IP + session |
| `POST /chat/sessions/{id}/voice` | `RATE_LIMIT_VOICE_PER_MINUTE` | IP + session |

Not limited: `/health`, `/ready` and `DELETE .../voice`.

**Voice turns are not limited per turn.** They go from LiveKit straight to the session, not through `/messages`. Only room creation is limited.

**The client IP is what uvicorn reports.** Behind a proxy, that is the proxy's address unless uvicorn trusts the proxy's `X-Forwarded-For` (`FORWARDED_ALLOW_IPS`, default `127.0.0.1`). The Next `/api` proxy forwards only the routes the UI uses, and only these headers: `Accept`, `Authorization`, `Content-Type` and `X-Request-ID`. It never forwards `X-Forwarded-For`, so a client can't spoof its IP. That gives three cases:

- **Local dev** (Next and the backend both on localhost): every browser shares one IP bucket.
- **Compose:** the backend doesn't trust the frontend container, so every caller shares the frontend's IP bucket. That is a global cap, and it can't be spoofed.
- **Production:** put an edge proxy or load balancer in front of the frontend that *overwrites or appends* `X-Forwarded-For` (nginx: `proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for`). Then set the backend's `FORWARDED_ALLOW_IPS` to the frontend's address, and pass the edge's `X-Forwarded-For` through in `frontend/src/app/api/[...path]/route.ts`, which drops it today. Without that, per-IP limits are either shared or spoofable, and only the per-session buckets hold.

The limits are per process. With replicas, move them to the edge or to a shared store.

**Request bodies over `MAX_REQUEST_BODY_BYTES` get 413.** The check uses Content-Length, and also counts the bytes of chunked bodies. A maximum-length message (2000 characters) is about 24 KB of JSON at worst.

**Security headers:**
- **API:** `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `X-Request-ID`, plus `Cache-Control: no-store` on `/chat/*` and `/staff/*`. Unhandled errors return a plain 500 that still carries these headers and the request id. `/docs` and `/openapi.json` exist only with `DEBUG=true`.
- **Frontend pages:** the same headers plus a CSP and `Permissions-Policy: microphone=(self)`.

The CSP's `connect-src` allows `'self'` and the LiveKit origins from `LIVEKIT_PUBLIC_URL`. `media-src` allows `blob:` for TTS audio. It is static, so `'unsafe-inline'` is needed for Next's bootstrap scripts, because nonces don't work with partial prerendering; `'unsafe-eval'` is added in dev only. If voice fails with a console error like "violates the following Content Security Policy directive: connect-src", the LiveKit URL the backend hands out isn't in the frontend's `LIVEKIT_PUBLIC_URL`. Fix that and rebuild the frontend.

## 6. Logs

The backend logs one JSON object per line to stderr:

```json
{"ts":"2026-11-05T21:06:27.311+00:00","level":"INFO","logger":"app.request","msg":"POST /chat/sessions/{session_id}/messages 200",
 "request_id":"smoke-msg-1","method":"POST","route":"/chat/sessions/{session_id}/messages","status":200,"duration_ms":5081.7}
```

- **Request ids:** every request gets one. An inbound `X-Request-ID` is kept if it is well formed (1-64 chars of `A-Za-z0-9._-`); otherwise one is generated. It is echoed in the response header and attached to every log line written while the request runs.
  - To follow one request, filter by `request_id`, e.g. `grep '"request_id":"<id>"'` or `jq 'select(.request_id=="<id>")'`.
  - A voice receiver's lines carry the id of the `/voice` request that started it.
- **Levels:** `app.*` logs at `LOG_LEVEL`, and libraries at WARNING and above.
- **Session ids:** the request log uses the route template, so it prints no raw session ids (the session id is effectively a bearer token) and no client IPs. The API and escalation lines don't print session ids either. Voice and persistence lines print only an 8-character prefix. LiveKit room names are a hash of the session id, so LiveKit's own logs never see it.
- **uvicorn:** its access log is off (`--no-access-log`) because it prints raw paths. Its first two startup lines are plain text, written before the app configures logging.
- **PHI rule:** nothing a caller said, and no names or dates of birth, at INFO or above. Some existing lines in the agent code still break this rule and are being fixed by their owners.

## 7. Single-worker constraint

The session cache and voice receivers live in the process. A second worker would build a second `ChatSession` for the same session id (diverging state), and calls would land in a process that doesn't hold their voice receiver. Startup therefore **refuses** `WEB_CONCURRENCY > 1` or `--workers N > 1`. Production rate budgets use the app database; production and Postgres runtimes also hold a durable ownership claim.

Scale vertically or across [isolated businesses](multi-business.md). Same-business multi-worker session/voice routing and automatic failover require further coordination. Stop the old runtime before upgrades; crashes can require explicit claim recovery.

## 8. Escalation tickets

Tickets are stored in the `escalation_tickets` table of the app DB. `ESC-0001` is row id 1, and IDs are not reused, so numbering survives restarts. They contain caller details (PHI). Optional generic staff alerts use a reviewed configured destination; see [operations](operations.md). Provider acceptance does not establish staff acknowledgement.

```bash
sqlite3 backend/data/ehr.db "SELECT printf('ESC-%04d', id), urgency, callback_eta, created_at FROM escalation_tickets ORDER BY id DESC LIMIT 20"
```

### Staff callback queue

Staff can work the queue at `http://localhost:3000/staff`. The page lists open tickets with emergencies first, then urgent ones, then the oldest. For each ticket it shows the caller's details and what they were in the middle of. It also shows the call transcript, and staff can mark a ticket resolved. The page refreshes every 30 seconds.

1. Generate a token: `openssl rand -hex 32`.
2. Set `STAFF_API_TOKEN` to it in `backend/.env` and restart the backend. A token shorter than 32 characters stops startup.
3. Open `/staff` and paste the token. It stays in that browser tab only and is gone on reload.

Without `STAFF_API_TOKEN`, every `/staff/*` route returns 404. The API takes the token only from the `Authorization: Bearer <token>` header:

- `GET /staff/tickets?status=open|resolved|all`
- `GET /staff/tickets/{id}`: includes the transcript.
- `POST /staff/tickets/{id}/resolve`

Responses are `no-store` and never include the caller's session id. Only failed token attempts are rate-limited, by `RATE_LIMIT_STAFF_PER_MINUTE` per IP, so a guesser can't lock real staff out.

Limits:

- Tickets the DB couldn't save (`ESC-M…`) are listed too, but only until the backend restarts.
- Tickets, and their transcripts, are deleted `MEMORY_RETENTION_DAYS` after the ticket was created, even if it is still open.
- The queue shows at most 200 tickets per view. If more are open, the newest routine ones are cut off.

### Phone calls

Callers can phone the assistant through LiveKit telephony. The same receiver, consent rules and verifier handle the call. It is off by default, because a public number lets anyone start a call that spends speech-to-text, model and text-to-speech credits.

1. Get a phone number into LiveKit. Either buy one in LiveKit Cloud telephony, or point a SIP trunk (for example a Twilio Elastic SIP Trunk) at your LiveKit SIP endpoint and create an inbound trunk for it.
2. Create a dispatch rule that puts each call in its own room, with the room prefix `call-` (`PHONE_ROOM_PREFIX`).
3. In the LiveKit project settings, add the webhook URL `https://<your host>/api/webhooks/livekit`. LiveKit signs each webhook with the project's API key, so `LIVEKIT_API_KEY` and `LIVEKIT_API_SECRET` must belong to that project. The Caddy gateway passes this path without Basic auth.
4. Set `PHONE_CALLS_ENABLED=true` in `backend/.env` and restart. Startup refuses it while any voice setting is missing (`LIVEKIT_URL`, `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET`, `DEEPGRAM_API_KEY`).

How a call runs:

- A signed `participant_joined` event for a SIP participant in a `call-` room starts a chat session and a receiver.
- The caller hears the greeting once their audio arrives.
- Hanging up ends the call, and so does closing the room.
- A call also ends after `VOICE_IDLE_TIMEOUT_SECONDS` of silence, or after `PHONE_MAX_CALL_SECONDS` (default 900).
- At most `PHONE_MAX_CONCURRENT_CALLS` calls (default 3) run at once. Further calls are hung up.
- Unsigned, altered or expired webhooks get 403. With phone calls off, the route returns 404.

Caller ID can be spoofed, so it is never treated as identity. Callers still verify by name and date of birth, or by name and the phone number they say for the salon profile. Caller ID appears only as `callback_number` on staff tickets, and is never logged. LiveKit's room names can contain it, so logs name a call by its session prefix only.

**Live handoff to staff.** Set `PHONE_TRANSFER_TO` to the staff line (`tel:+15550100000`, or `sip:frontdesk@pbx.example.com`) to turn it on.

- After a non-emergency escalation creates a ticket, the caller first hears the reply with the ticket reference. Then they hear "Connecting you to our staff now. Please hold." Then the call is transferred with a SIP REFER.
- A call is transferred at most once.
- Emergencies are never transferred: the caller keeps the 911/988 advice.
- If the transfer fails, or nobody answers within `PHONE_TRANSFER_RINGING_SECONDS` (default 30), the caller hears their ticket reference and that staff will call back, and the call continues.
- The staff queue audit records `phone_transferred` or `phone_transfer_failed`.
- Your SIP trunk must allow call transfer (REFER). Check the provider's trunk settings; with Twilio Elastic SIP Trunking it is a trunk option.
- Transfers ignore opening hours: out of hours the caller reaches whatever the staff line does.

**Outbound calls.** Set `PHONE_OUTBOUND_TRUNK_ID` to a LiveKit outbound trunk (`ST_...`) to enable the "Phone call (AI voice)" connector (`phone.call`) in the workbench.

- **Every call is a communication task.** It needs a patient record, an E.164 number, recorded consent and staff approval, just like a text.
- **Opt-outs are honored.** Record a patient's call opt-out with the channel preference for `phone.call`.
- **What the person who answers hears:** only "Hello, this is <business> calling for <first name>. Is this <first name>?"
- **The purpose stays hidden until verification.** The agent learns the staff-approved purpose (the message body) only after it has verified that person as the patient. With date-of-birth verification (the clinic), it can't tell a family member or voicemail why we called. With phone-number verification (the salon), the check proves little on a call we placed: whoever answers holds that phone and has just heard the first name. Keep those businesses' call purposes to what you would leave on a voicemail.
- **Not handled yet:** a spoken "don't call me again" isn't recorded; add the opt-out in the workbench. Nothing blocks calls at unreasonable hours, so staff choose the time when they approve.
- **Unanswered calls:** if nobody answers within `PHONE_OUTBOUND_RINGING_SECONDS` (default 30), we hang up without a message.
- **Limits:** calls share the inbound cap and the time limit, and use live handoff if configured.
- **Outcomes:** the task's receipt says only that the call was placed. The task history records `call_answered`, `call_unanswered`, `call_not_placed` or `call_failed`.
- **Voicemail:** it isn't detected. If a voicemail answers, it records the greeting line, and then the call ends after the idle timeout.

Calls with a synthetic voice are regulated; in the US, the TCPA consent rules apply. Whether, when and to whom to place them is a clinic policy decision. Keep the connector unset until that decision is made.

No real phone call has been tested here. Place a test call through your own number before relying on it.

## 9. Containers

- **Backend image:** uv, non-root uid 10001, `HEALTHCHECK` on `/health`, one worker. The DB is on the `backend-data` volume (`/app/data`).
- **Frontend image:** Next standalone server, user `node`. `LIVEKIT_PUBLIC_URL` is a **build arg**, baked in at build time. `BACKEND_URL` is a build arg that is also set at run time, and compose sets it for the container.
- **What's left out of images:** the `.dockerignore` files exclude `.env`, `data/`, `.venv` and `node_modules`. Keys reach the backend at run time from `backend/.env` through compose's `env_file`.
- **Host ports:** `FRONTEND_PORT` (default 3100) and `BACKEND_PORT` (default 8100, bound to 127.0.0.1).
- **Clinic time zone:** containers run in UTC, so compose sets `CLINIC_TIMEZONE` (default `America/New_York`). Change it from your shell or a root `.env`; compose's value wins over `backend/.env`. The zone data comes from the image's tzdata; startup fails if the zone can't be loaded.

**LiveKit runs on the host, not in compose,** because its WebRTC UDP is fragile in Docker Desktop on macOS. The backend container reaches it at `LIVEKIT_URL=ws://host.docker.internal:7880` (set by compose; override with `LIVEKIT_URL_FROM_CONTAINER`), and the browser gets `LIVEKIT_PUBLIC_URL=ws://localhost:7880`.

**Caveat:** `livekit.dev.yaml` binds and advertises loopback only (`bind_addresses: [127.0.0.1]`, `node_ip: 127.0.0.1`). A containerized receiver can't reach that, so its signalling fails, and even with a reachable bind its ICE candidate is the container's own loopback. Typed chat works fully in containers, but voice from containers needs a LiveKit config that is reachable from both the browser and the container. Options:
- a separate config that binds `0.0.0.0` and sets `node_ip` to the host's LAN IP, with the firewall allowing 7880-7882;
- LiveKit Cloud;
- running the backend on the host for voice work.

Keep `livekit.dev.yaml` itself unchanged.

## 10. CI

`.github/workflows/ci.yml` runs:
- **backend:** `uv sync --locked`, `uv run pytest -q`, and `uv run pytest -q evals` (the offline schema test only);
- **frontend:** `npm ci`, `npm run lint`, `npm run build`.

No secrets are passed, so nothing can call a model, Deepgram, Cartesia or LiveKit. The live golden eval (`python -m evals.run_golden`) is manual only.

GitHub only reads workflows from the repository root. If this project lives inside a larger repo, move the file to that root and add `working-directory` prefixes.

## 11. Troubleshooting

| Symptom | Likely cause / fix |
|---|---|
| Mic button: "Couldn't connect to the voice service" (`POST .../voice` → **502**) | The backend couldn't create the room or join it. The log has `Voice start failed: <error type>: <error>` (session id cut to 8 characters). Check that LiveKit is running (`lsof -iTCP:7880`), that `LIVEKIT_URL`/keys match the server's `keys:`, and that LiveKit was started **with `--config livekit.dev.yaml`**. Without it, plain `--dev` advertises the LAN IP and ICE fails behind the macOS firewall. |
| `POST .../voice` → **503** "Voice input is not configured" | `LIVEKIT_*` or `DEEPGRAM_API_KEY` is unset; the detail names which. `/ready` lists them under `optional_missing.voice`. |
| Voice "connected" but no audio either way | Work through the path in order. (1) Browser: mic permission, the right input device, a CSP `connect-src` error in the console, and the speaker toggle (it mutes the agent's track). Autoplay is unlocked by the mic click; reload and click again. (2) Media: signalling can connect while UDP/ICE media doesn't, e.g. LiveKit not on the loopback config, a remote browser against `livekit.dev.yaml`, or a container receiver (§9). (3) Caller → agent: `Voice receiver joined voice-…` should appear, then Deepgram transcripts; `Deepgram …` / `Deepgram socket closed` warnings mean a bad key or quota. (4) Agent → caller: `Agent voice unavailable` / `couldn't publish the agent voice` means Cartesia (key, quota) failed. Text replies still arrive. |
| **429** in the chat | The rate limit was hit; wait `Retry-After` seconds. If every user hits it together, see the proxy note in §5. Raising a limit means restarting the backend. |
| **413** | The request body is over `MAX_REQUEST_BODY_BYTES`. |
| `/ready` **503** | Read `missing`. A missing `DATABASE_PATH (not writable)` entry often means a full disk, a read-only mount, or a volume owned by another uid (the container runs as uid 10001); there is a `Not ready: database not writable` warning with the SQLite error. |
| Backend exits at startup with `RuntimeError` | The message lists every bad setting, a worker count above 1, or the DB path problem. Fix and restart. |
| Frontend shows "We couldn't reach the assistant" | The backend is down, or `BACKEND_URL` was wrong at build time. Rebuild the frontend after changing it. |
| No `app.*` INFO lines | Check `LOG_LEVEL`. The app configures logging at startup (lifespan), so code that imports the app without starting it, such as tests and scripts, logs as before. |

## 12. Before real patients

These are the blockers from `docs/production-readiness.md` that need a human decision. Code can't close them:

1. **Rotate the leaked OpenAI key.** It was printed in a session log on 2026-11-04, and rotation isn't confirmed.
2. **BAAs (HIPAA)** with OpenAI, Deepgram and Cartesia, which all receive patient speech or text.
3. **Real LiveKit.** `devkey`/`secret` are public dev credentials; use LiveKit Cloud or a real deployment with its own keys and TURN.
4. **Client authentication.** The chat session id is effectively a bearer token. Real use needs phone/SMS verification, SSO or similar, which is a product decision. It is deliberately not built.

Also required for production, outside this repo:
- TLS and HSTS at the edge, plus an edge proxy that sets `X-Forwarded-For` (§5);
- a decision on how long to keep `escalation_tickets`: they hold caller details and are deleted with the other memory after `MEMORY_RETENTION_DAYS`, even if still open (§8);
- real delivery of escalation tickets to staff: today staff must check the `/staff` queue themselves (§8);
- backups of the SQLite volume.
