# Front-desk UI release

The frontend uses a responsive green-and-cream design with appointment shortcuts, text chat, microphone input, and a collapsible conversation summary. Existing backend changes in the working tree are separate from this frontend work.

## Behavior changes

| Before | After |
| --- | --- |
| Plain chat with an open debug panel | A branded front desk with a guidance sidebar, appointment shortcuts, and collapsed conversation details |
| Default browser typography and minimal layout | Shared colors, spacing, rounded surfaces, message avatars, responsive layouts, and explicit button states |
| Automatic scrolling on every reply | Scrolling follows replies only near the bottom. A latest-messages button returns readers to new replies. |
| Immediate conversation reset | A confirmation dialog explains that resetting the screen does not cancel appointments or delete clinic records. |
| Sound on by default | Sound off for new users. An existing saved sound preference still applies. Microphone input always requires a click. |
| Focus forced into the composer after every reply | The composer retains focus after submission without moving keyboard focus away from another control. |
| Generic session failure handling | A synchronous send guard blocks double submissions, failed sends require explicit recovery, and validation errors restore the draft for editing. |
| Session expiry could leave voice connected | Recovery stops the old voice connection before creating a new conversation and restores the undelivered draft. |
| A connection could finish after voice was stopped | Start and stop operations use generation checks and wait for connection cleanup. Late microphone activation is disabled. |
| Voice requests and TTS could wait indefinitely or use the chat timeout | Voice requests and TTS fetches have 20-second timeouts. Chat retains its longer model-response timeout. |
| Server error details and response bodies in console output | The API client shows fixed error messages and does not log session URLs, patient payloads, or server error details. |
| HTTP 503 always described missing voice configuration | Chat failures and missing voice configuration have distinct messages. HTTP 429 displays valid Retry-After guidance. |
| Response parsing trusted type assertions | Parsing validates nonempty session IDs and replies and accepts backend-defined agent names without casts. |
| Patient response caching unspecified in the client | API requests explicitly use no-store. |
| A ticket implied that staff had been notified | The UI says that a request was recorded and that a ticket does not confirm a callback or alert delivery. |
| Default crash and missing-page screens | Branded recovery screens provide a way back to the front desk. |
| No page indexing preference | Robots metadata requests no indexing of the patient-facing app. This is not access control. |
| Minimal keyboard and motion support | Visible focus, a skip link, labeled icon buttons, live status, 40px minimum controls, tabular counters, and reduced-motion styles |
| No frontend regression tests | Nine offline API boundary and recovery tests run in CI before lint and build. |

## Verify locally

From `frontend`, use Node 22.18 or newer and run:

```sh
npm ci
npm test
npm run lint
npm run build
```

From `backend`, run `uv run pytest -q tests evals`. These tests do not call paid services. Live model evaluation remains a separate release gate.

Before release, check the following in a browser:

- At desktop and mobile widths, the conversation and composer remain usable without horizontal scrolling.
- Book and reschedule shortcuts send the matching message. They become unavailable while the assistant responds.
- Sound starts off for a new browser profile. The preference persists when changed.
- Voice input can be stopped during connection and while listening. Resetting a conversation releases microphone capture.
- Reset opens a confirmation dialog. Escape and Keep chatting preserve the conversation.
- Reading earlier messages does not jump to the latest reply.
- Network loss, rate limiting, and expired sessions show the appropriate recovery action.
- Keyboard navigation reaches the composer, microphone, sound, reset, and details controls.

## Validation on 2026-11-05

- `npm test`: 9 passed.
- `npm run lint`: no errors or warnings.
- `npm run build`: production build and TypeScript checks passed.
- `uv run pytest -q tests evals`: 333 passed on the working tree, including concurrent backend changes.
- Inspected the running app at desktop 1440 × 1000 and mobile 390 × 844. Mobile document width matched the viewport at 390px.
- Confirmed the greeting, sound-off default, disabled empty-message send, expandable details, and reset dialog. Cancelling reset preserved the draft and returned focus to the reset control.

Live message, microphone, audio playback, and voice cancellation flows were not exercised against external services. The offline API tests cover failure responses. Browser request interception was unavailable in Aside, so browser error simulations were not performed.

## Release limits

These changes do not establish readiness for real patient use. See [production-readiness.md](production-readiness.md) and [runbook.md](runbook.md) for the existing release gates.

Patient authentication, real staff notification, provider agreements, production LiveKit credentials, edge TLS, backups, retention policy, and live model evaluation remain release requirements. Key rotation and provider quota also need confirmation. The backend still requires one worker.

The frontend does not persist conversation text in local storage. Reset clears the screen only. Backend records follow backend retention settings. Failed requests are never retried automatically. A manual retry after a lost response can still repeat a server action because the API has no request idempotency key.
