import type { NextConfig } from "next";

// Read when `next dev` starts and baked into the build by `next build`. (BACKEND_URL is read at run
// time by the /api proxy, src/app/api/[...path]/route.ts.)
const isDev = process.env.NODE_ENV === "development";

// LiveKit servers the browser may connect to (space-separated ws:// or wss:// URLs, the same URL the
// backend hands out as LIVEKIT_PUBLIC_URL / LIVEKIT_URL). Each allows its websocket and its http(s)
// twin, which livekit-client calls to diagnose a failed connection.
const LIVEKIT_ORIGINS = (
  process.env.LIVEKIT_PUBLIC_URL || "ws://localhost:7880"
)
  .split(/\s+/)
  .filter(Boolean)
  .flatMap((url) => {
    const m = url.match(/^(wss?):\/\/([^/]+)/);
    if (!m)
      throw new Error(
        `LIVEKIT_PUBLIC_URL must be ws:// or wss:// URLs, got "${url}"`,
      );
    return [
      `${m[1]}://${m[2]}`,
      `${m[1] === "wss" ? "https" : "http"}://${m[2]}`,
    ];
  });

// Static CSP: nonces need every page dynamically rendered and don't work with partial prerendering,
// so Next's inline bootstrap scripts need 'unsafe-inline'. 'unsafe-eval' only for dev (React's
// error overlay). No upgrade-insecure-requests: it would rewrite ws://localhost LiveKit to wss://.
const CSP = [
  "default-src 'self'",
  `script-src 'self' 'unsafe-inline'${isDev ? " 'unsafe-eval'" : ""}`,
  "style-src 'self' 'unsafe-inline'",
  "img-src 'self' blob: data:",
  "font-src 'self'",
  "media-src 'self' blob:", // Cartesia replies play from blob: URLs (useSpeaker)
  `connect-src 'self' ${LIVEKIT_ORIGINS.join(" ")}`,
  "object-src 'none'",
  "base-uri 'self'",
  "form-action 'self'",
  "frame-ancestors 'none'",
].join("; ");

const nextConfig: NextConfig = {
  // The Dockerfile sets NEXT_OUTPUT=standalone; locally `npm run start` keeps working as before.
  output: process.env.NEXT_OUTPUT === "standalone" ? "standalone" : undefined,
  poweredByHeader: false,
  logging: { incomingRequests: false },
  cacheComponents: true,
  partialPrefetching: true,
  experimental: {
    turbopackAdditionalRoots:
      isDev && process.env.OFD_DEMO_DEPENDENCIES
        ? { sharedDependencies: { path: process.env.OFD_DEMO_DEPENDENCIES } }
        : undefined,
  },
  turbopack: {
    root: __dirname,
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
  // Pages only: /api/* responses (src/app/api/[...path]/route.ts) carry the backend's own security headers.
  async headers() {
    return [
      {
        source: "/((?!api/).*)",
        headers: [
          { key: "Content-Security-Policy", value: CSP },
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "X-Frame-Options", value: "DENY" },
          { key: "Referrer-Policy", value: "no-referrer" },
          {
            key: "Permissions-Policy",
            value: "microphone=(self), camera=(), geolocation=()",
          },
        ],
      },
    ];
  },
};

export default nextConfig;
