import assert from "node:assert/strict";
import { afterEach, mock, test } from "node:test";
import { DELETE, GET, POST } from "../src/app/api/[...path]/route.ts";

afterEach(() => mock.restoreAll());
const ctx = (...path) => ({ params: Promise.resolve({ path }) });
const req = (path, init = {}) =>
  new Request(`http://app.test/api/${path}`, init);

test("owner routes forward only declared methods and fixed paths", async () => {
  const called = mock.method(globalThis, "fetch", async () => Response.json({ ok: true }));
  for (const [method, path] of [["GET", "staff/overview"], ["GET", "staff/team"], ["GET", "staff/diagnostics"],
    ["GET", "staff/booking-settings/DOC-001"], ["POST", "staff/tickets/search"], ["POST", "staff/team/members"],
    ["POST", "staff/agent-config/preview"], ["POST", "staff/agent-config/restore"], ["GET", "staff/agent-config/revisions/3"]]) {
    const response = await (method === "GET" ? GET : POST)(req(path, { method, headers: { Authorization: "Bearer synthetic-owner" } }), ctx(...path.split("/")));
    assert.equal(response.status, 200);
    assert.equal(called.mock.calls.at(-1).arguments[1].headers.get("authorization"), "Bearer synthetic-owner");
  }
  const count = called.mock.callCount();
  for (const [method, path] of [["POST", "staff/overview"], ["GET", "staff/team/revoke"], ["GET", "staff/tickets/search"],
    ["POST", "staff/agent-config/history"], ["GET", "staff/agent-config/revisions/0"], ["POST", "staff/team/unknown"]]) {
    assert.equal((await (method === "GET" ? GET : POST)(req(path, { method }), ctx(...path.split("/")))).status, 404);
  }
  assert.equal(called.mock.callCount(), count);
});

test("medication source capture reaches only the staff workflow route", async () => {
  const fetch = mock.method(globalThis, "fetch", async () => Response.json({ id: "snapshot" }));
  const response = await POST(req("staff/workflows/task-a/medication-snapshot", { method: "POST", body: '{"revision":4}' }),
    ctx("staff", "workflows", "task-a", "medication-snapshot"));
  assert.equal(response.status, 200);
  assert.equal(fetch.mock.calls[0].arguments[0], "http://localhost:8000/staff/workflows/task-a/medication-snapshot");
  assert.equal((await POST(req("staff/workflows/task-a/prescribe", { method: "POST" }), ctx("staff", "workflows", "task-a", "prescribe"))).status, 404);
  assert.equal(fetch.mock.callCount(), 1);
});

test("forwards allowed routes with only safe headers", async () => {
  const fetch = mock.method(globalThis, "fetch", async () =>
    Response.json({ ok: true }, { headers: { "Cache-Control": "no-store" } }),
  );
  const res = await POST(
    req("chat/sessions/abc123/messages", {
      method: "POST",
      body: JSON.stringify({ message: "hi" }),
      headers: {
        "Content-Type": "application/json",
        "X-Forwarded-For": "6.6.6.6",
        Cookie: "x=1",
      },
    }),
    ctx("chat", "sessions", "abc123", "messages"),
  );
  assert.equal(res.status, 200);
  assert.equal(res.headers.get("cache-control"), "no-store");
  const [url, init] = fetch.mock.calls[0].arguments;
  assert.equal(url, "http://localhost:8000/chat/sessions/abc123/messages");
  assert.equal(init.method, "POST");
  assert.equal(init.headers.get("content-type"), "application/json");
  assert.equal(init.headers.get("x-forwarded-for"), null); // can't spoof the rate-limit IP
  assert.equal(init.headers.get("cookie"), null);
  assert.equal(new TextDecoder().decode(init.body), '{"message":"hi"}');
});

test("keeps the query string and the staff token", async () => {
  const fetch = mock.method(globalThis, "fetch", async () =>
    Response.json({ tickets: [] }),
  );
  await GET(
    req("staff/tickets?status=open", {
      headers: { Authorization: "Bearer t" },
    }),
    ctx("staff", "tickets"),
  );
  const [url, init] = fetch.mock.calls[0].arguments;
  assert.equal(url, "http://localhost:8000/staff/tickets?status=open");
  assert.equal(init.headers.get("authorization"), "Bearer t");
});

test("refuses backend routes the UI doesn't use", async () => {
  const fetch = mock.method(globalThis, "fetch", async () => Response.json({}));
  for (const path of [
    ["docs"],
    ["openapi.json"],
    ["ready"],
    ["chat", "sessions", "x", "y", "z"],
  ]) {
    const res = await GET(req(path.join("/")), ctx(...path));
    assert.equal(res.status, 404);
  }
  assert.equal(fetch.mock.callCount(), 0);
});

test("an unreachable backend is a 502, logged without the session id", async () => {
  mock.method(globalThis, "fetch", async () => {
    throw new TypeError("fetch failed");
  });
  const logged = mock.method(console, "error", () => {});
  const res = await POST(
    req("chat/sessions/secret-session-id/messages", {
      method: "POST",
      body: "{}",
    }),
    ctx("chat", "sessions", "secret-session-id", "messages"),
  );
  assert.equal(res.status, 502);
  const line = logged.mock.calls[0].arguments.join(" ");
  assert.match(line, /chat\/sessions\/\{id\}\/messages/);
  assert.ok(!line.includes("secret-session-id"));
});

test("oversized bodies are refused before reaching the backend", async () => {
  const fetch = mock.method(globalThis, "fetch", async () => Response.json({}));
  const res = await POST(
    req("chat/sessions", { method: "POST", body: "x".repeat(1_000_001) }),
    ctx("chat", "sessions"),
  );
  assert.equal(res.status, 413);
  assert.equal(fetch.mock.callCount(), 0);
});

test("stopping voice passes the backend's 204 through", async () => {
  mock.method(
    globalThis,
    "fetch",
    async () => new Response(null, { status: 204 }),
  );
  const res = await DELETE(
    req("chat/sessions/abc/voice", { method: "DELETE" }),
    ctx("chat", "sessions", "abc", "voice"),
  );
  assert.equal(res.status, 204);
  assert.equal(await res.text(), "");
});

test("a declared oversized body is rejected without reading it", async () => {
  const request = req("chat/sessions", {
    method: "POST",
    body: "small",
    headers: { "Content-Length": "2000000" },
  });
  mock.method(request.body, "getReader", () => {
    throw new Error("must not read an oversized body");
  });
  assert.equal((await POST(request, ctx("chat", "sessions"))).status, 413);
});

test("a chunked oversized body is cancelled before the remainder is buffered", async () => {
  let cancelled = false;
  const stream = new ReadableStream({
    pull(controller) {
      controller.enqueue(new Uint8Array(600_000));
    },
    cancel() {
      cancelled = true;
    },
  });
  const request = req("chat/sessions", {
    method: "POST",
    body: stream,
    duplex: "half",
  });
  const fetch = mock.method(globalThis, "fetch", async () => Response.json({}));
  assert.equal((await POST(request, ctx("chat", "sessions"))).status, 413);
  assert.equal(cancelled, true);
  assert.equal(fetch.mock.callCount(), 0);
});

test("only a trusted single client IP is forwarded in gateway mode", async () => {
  const old = process.env.TRUST_PROXY_HEADERS;
  process.env.TRUST_PROXY_HEADERS = "true";
  try {
    const fetch = mock.method(globalThis, "fetch", async () =>
      Response.json({}),
    );
    for (const ip of [
      "192.0.2.10",
      "2001:db8::1",
      "192.0.2.1, 192.0.2.2",
      "invalid",
    ]) {
      await POST(
        req("chat/sessions", {
          method: "POST",
          headers: { "X-Forwarded-For": ip },
        }),
        ctx("chat", "sessions"),
      );
      const headers = fetch.mock.calls.at(-1).arguments[1].headers;
      assert.equal(
        headers.get("x-forwarded-for"),
        ip.includes(",") || ip === "invalid" ? null : ip,
      );
    }
  } finally {
    if (old === undefined) delete process.env.TRUST_PROXY_HEADERS;
    else process.env.TRUST_PROXY_HEADERS = old;
  }
});

test("passes Twilio's signature through on the webhook route", async () => {
  const fetch = mock.method(
    globalThis,
    "fetch",
    async () => new Response(null, { status: 200 }),
  );
  const res = await POST(
    req("webhooks/twilio/status", {
      method: "POST",
      body: "MessageSid=SM1&MessageStatus=delivered",
      headers: {
        "Content-Type": "application/x-www-form-urlencoded",
        "X-Twilio-Signature": "sig=",
        "X-Forwarded-For": "6.6.6.6",
      },
    }),
    ctx("webhooks", "twilio", "status"),
  );
  assert.equal(res.status, 200);
  const [url, init] = fetch.mock.calls[0].arguments;
  assert.equal(url, "http://localhost:8000/webhooks/twilio/status");
  assert.equal(init.headers.get("x-twilio-signature"), "sig=");
  assert.equal(init.headers.get("x-forwarded-for"), null);
  assert.equal(
    new TextDecoder().decode(init.body),
    "MessageSid=SM1&MessageStatus=delivered",
  );
});

test("passes LiveKit's signed token and the exact body through on its webhook route", async () => {
  const fetch = mock.method(
    globalThis,
    "fetch",
    async () => new Response(null, { status: 200 }),
  );
  const body = '{"event":"participant_joined","id":"EV_1"}';
  const res = await POST(
    req("webhooks/livekit", {
      method: "POST",
      body,
      headers: {
        "Content-Type": "application/webhook+json",
        Authorization: "Bearer signed.jwt.token",
      },
    }),
    ctx("webhooks", "livekit"),
  );
  assert.equal(res.status, 200);
  const [url, init] = fetch.mock.calls[0].arguments;
  assert.equal(url, "http://localhost:8000/webhooks/livekit");
  assert.equal(init.headers.get("authorization"), "Bearer signed.jwt.token");
  assert.equal(init.headers.get("content-type"), "application/webhook+json");
  assert.equal(new TextDecoder().decode(init.body), body);
});
