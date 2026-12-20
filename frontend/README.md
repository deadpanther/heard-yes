# Open Front Desk – chat frontend

Next.js (App Router) text chat for the virtual front-desk assistant. It talks to the
FastAPI app in `../backend`, which must be running on port 8000.

## Run

```bash
npm ci
cp .env.example .env.local   # optional; only needed if the backend isn't on :8000
npm run dev                  # http://localhost:3000
```

Production: `npm run build && npm run start` (also port 3000).

## Backend URL

The browser calls `/api/*`. A route handler (`src/app/api/[...path]/route.ts`) forwards only the
routes the UI uses to `${BACKEND_URL}`, so the backend needs no CORS and its `/docs` stay private.
`BACKEND_URL` defaults to `http://localhost:8000` and is read at run time. `LIVEKIT_PUBLIC_URL`
(the LiveKit origins the page's CSP allows) is baked in at `npm run build`. See `.env.example`.

## Layout

- `src/lib/api.ts` – typed API client and response checks
- `src/lib/staffApi.ts`, `src/components/StaffQueue.tsx` – staff callback queue at `/staff`
- `src/lib/useVoice.ts` – mic toggle over LiveKit (needs the backend's LiveKit + Deepgram settings)
- `src/components/ChatWindow.tsx` – session and message state
- `src/components/MessageBubble.tsx`, `Composer.tsx`, `DetailsPanel.tsx` – UI pieces

## Verify changes

Use Node 22.18 or newer. Run `npm test`, `npm run lint`, and `npm run build` before release.
The API tests run offline without provider keys. CI runs the same checks.

See [frontend release notes](../docs/frontend-release.md) for UI behavior and browser checks,
and [production readiness](../docs/production-readiness.md) for the remaining launch requirements.
