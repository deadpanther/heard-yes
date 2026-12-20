// Same-origin proxy from /api/* to the FastAPI backend, which has no CORS. It replaces a blanket
// rewrite for three reasons:
// - Only the routes the UI calls are forwarded. FastAPI's /docs, /openapi.json and /ready stay
//   off the internet.
// - Errors are logged by route pattern. A session id in a path is a bearer token, so it never
//   reaches the logs.
// - A client's own X-Forwarded-For is never passed on, so it can't dodge the per-IP rate limits.
// BACKEND_URL is read at run time.
import { isIP } from "node:net";

const BACKEND_URL = (
  process.env.BACKEND_URL || "http://localhost:8000"
).replace(/\/+$/, "");
const TIMEOUT_MS = 120_000; // an LLM tool loop can take a while
const MAX_BODY_BYTES = 1_000_000; // the backend enforces its own, smaller limit
const OWNER_ROUTES = [
  { pattern: /^staff\/(roster|overview|diagnostics|team)$/, methods: ["GET"] },
  { pattern: /^staff\/team\/(members|revoke|rotate-token)$/, methods: ["POST"] },
  { pattern: /^staff\/booking-settings$/, methods: ["GET"] },
  { pattern: /^staff\/booking-settings\/[^/]+$/, methods: ["GET", "POST"] },
  { pattern: /^staff\/tickets\/search$/, methods: ["POST"] },
  { pattern: /^staff\/tickets\/[^/]+\/handover$/, methods: ["POST"] },
  { pattern: /^staff\/agent-config\/(preview|restore)$/, methods: ["POST"] },
  { pattern: /^staff\/agent-config\/(history|revisions\/[1-9]\d*)$/, methods: ["GET"] },
];
const ROUTES = [
  /^chat\/sessions$/,
  /^chat\/sessions\/[^/]+\/(messages|voice|tts|requests)$/,
  /^staff\/tickets(\/[^/]+(\/(resolve|acknowledge|handover))?)?$/,
  /^staff\/platform$/,
  /^staff\/agent-config(\/deployment)?$/,
  /^staff\/workflows(\/[^/]+(\/(revise|assign|decision|execute|cancel|reconcile|agent-draft|medication-snapshot|schedule|sms-resume|sms-preference))?)?$/,
  /^staff\/automation\/jobs(\/[^/]+\/(cancel|close))?$/,
  /^staff\/communication-preferences\/[^/]+$/,
  /^staff\/clinical\/[^/]+$/,
  /^webhooks\/twilio\/(status|inbound)$/, // provider callbacks: backend checks signatures
  /^webhooks\/livekit$/, // phone-call room events: backend checks LiveKit's signed token and body hash
];
const FORWARD_REQUEST = [
  "accept",
  "authorization",
  "content-type",
  "x-request-id",
  "x-twilio-signature", // only meaningful on the webhook route, where the backend verifies it
  "x-twilio-webhooks-signature-settings",
];
// fetch already decoded the body; the rest are hop-by-hop.
const DROP_RESPONSE = [
  "connection",
  "content-encoding",
  "content-length",
  "keep-alive",
  "transfer-encoding",
];

const json = (status: number, detail: string) =>
  Response.json(
    { detail },
    { status, headers: { "Cache-Control": "no-store" } },
  );

const pattern = (route: string) =>
  route
    .replace(/^chat\/sessions\/[^/]+/, "chat/sessions/{id}")
    .replace(/^staff\/clinical\/[^/]+/, "staff/clinical/{patient}")
    .replace(/^staff\/workflows\/[^/]+/, "staff/workflows/{task}")
    .replace(/^staff\/communication-preferences\/[^/]+/, "staff/communication-preferences/{patient}");

async function boundedBody(request: Request): Promise<ArrayBuffer | null> {
  if (!request.body) return new ArrayBuffer(0);
  const reader = request.body.getReader();
  const chunks: Uint8Array[] = [];
  let size = 0;
  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      size += value.byteLength;
      if (size > MAX_BODY_BYTES) {
        await reader.cancel();
        return null;
      }
      chunks.push(value);
    }
  } finally {
    reader.releaseLock();
  }
  const bytes = new Uint8Array(size);
  let offset = 0;
  for (const chunk of chunks) {
    bytes.set(chunk, offset);
    offset += chunk.byteLength;
  }
  return bytes.buffer;
}

async function proxy(
  request: Request,
  ctx: { params: Promise<{ path: string[] }> },
): Promise<Response> {
  const route = (await ctx.params).path.map(encodeURIComponent).join("/");
  const owner = OWNER_ROUTES.find((candidate) => candidate.pattern.test(route));
  if (owner ? !owner.methods.includes(request.method) : !ROUTES.some((r) => r.test(route))) return json(404, "Not Found");

  const declared = Number(request.headers.get("content-length") ?? 0);
  if (declared > MAX_BODY_BYTES) return json(413, "Request too large.");
  const body =
    request.method === "GET" ? undefined : await boundedBody(request);
  if (body === null) {
    return json(413, "Request too large.");
  }
  const headers = new Headers();
  for (const name of FORWARD_REQUEST) {
    const value = request.headers.get(name);
    if (value) headers.set(name, value);
  }
  // Enable only behind an isolated edge proxy that overwrites this header. Reject lists and
  // malformed values; direct deployments keep the default (untrusted headers are discarded).
  const clientIP = request.headers.get("x-forwarded-for") ?? "";
  if (process.env.TRUST_PROXY_HEADERS === "true" && isIP(clientIP)) {
    headers.set("x-forwarded-for", clientIP);
    headers.set("x-forwarded-proto", "https");
  }

  let res: Response;
  try {
    res = await fetch(`${BACKEND_URL}/${route}${new URL(request.url).search}`, {
      method: request.method,
      headers,
      body,
      cache: "no-store",
      redirect: "manual",
      signal: AbortSignal.any([
        request.signal,
        AbortSignal.timeout(TIMEOUT_MS),
      ]),
    });
  } catch (err) {
    const reason = err instanceof Error ? err.name : "Error";
    console.error(
      `[api] ${request.method} /${pattern(route)} failed: ${reason}`,
    );
    return json(502, "The backend is unreachable.");
  }
  const out = new Headers(res.headers);
  for (const name of DROP_RESPONSE) out.delete(name);
  const empty = [204, 205, 304].includes(res.status); // these may not carry a body
  return new Response(empty ? null : res.body, {
    status: res.status,
    headers: out,
  });
}

export { proxy as DELETE, proxy as GET, proxy as POST };
