import assert from "node:assert/strict";
import { afterEach, mock, test } from "node:test";
import {
  ApiError,
  parseMessageResponse,
  sendMessage,
  startSession,
  startVoice,
  stopVoice,
} from "../src/lib/api.ts";

afterEach(() => mock.restoreAll());
const response = {
  session_id: "session-test",
  reply: "How can I help?",
  active_agent: "scheduling",
  caller_details: {},
  escalation_ticket: null,
};
const respond = (body, options) =>
  mock.method(globalThis, "fetch", async () => Response.json(body, options));

test("parses replies and drops non-string patient fields", () => {
  const result = parseMessageResponse({
    ...response,
    caller_details: {
      name: "Test Patient",
      invalid: { nested: true },
      empty: null,
    },
  });
  assert.deepEqual(result.caller_details, {
    name: "Test Patient",
    invalid: null,
    empty: null,
  });
});
test("accepts new backend agent names and an absent optional ticket", () => {
  const rest = { ...response };
  delete rest.escalation_ticket;
  assert.equal(
    parseMessageResponse({ ...rest, active_agent: "new_agent" }).active_agent,
    "new_agent",
  );
  assert.equal(parseMessageResponse(rest).escalation_ticket, null);
});
test("rejects malformed response boundaries without logging patient data", () => {
  const logger = mock.method(console, "error");
  for (const invalid of [
    null,
    [],
    {},
    { ...response, session_id: "" },
    { ...response, reply: " " },
    { ...response, active_agent: 3 },
    { ...response, caller_details: [] },
    { ...response, escalation_ticket: {} },
  ]) {
    assert.throws(
      () => parseMessageResponse(invalid),
      (error) => error instanceof ApiError && error.kind === "bad_response",
    );
  }
  assert.equal(logger.mock.callCount(), 0);
});
test("uses same-origin JSON requests without caching patient replies", async () => {
  const fetch = respond(response);
  await sendMessage("a/b", "Hello");
  const [url, options] = fetch.mock.calls[0].arguments;
  assert.equal(url, "/api/chat/sessions/a%2Fb/messages");
  assert.equal(options.cache, "no-store");
  assert.equal(options.body, JSON.stringify({ message: "Hello" }));
});
test("turns expiry into an explicit recovery error", async () => {
  respond({}, { status: 404 });
  await assert.rejects(sendMessage("expired", "Hello"), {
    kind: "session_expired",
  });
});
test("honors rate-limit guidance and suppresses server details", async () => {
  respond(
    { detail: "private data" },
    { status: 429, headers: { "Retry-After": "30" } },
  );
  await assert.rejects(
    startSession(),
    (error) =>
      error.kind === "rate_limited" &&
      error.message.includes("30 seconds") &&
      !error.message.includes("private"),
  );
});
test("distinguishes unavailable chat from unconfigured voice", async () => {
  respond({ detail: "internal credential missing" }, { status: 503 });
  await assert.rejects(startSession(), { kind: "server_error" });
  await assert.rejects(startVoice("session-test"), {
    kind: "voice_unavailable",
  });
});
test("does not expose server details or session tokens in console errors", async () => {
  const logger = mock.method(console, "error");
  respond({ detail: "Patient Jane, secret-token" }, { status: 500 });
  await assert.rejects(
    startSession(),
    (error) =>
      !error.message.includes("Jane") &&
      !error.message.includes("secret-token"),
  );
  assert.equal(logger.mock.callCount(), 0);
});
test("handles broken JSON, network loss, and voice cleanup without bodies", async () => {
  mock.method(
    globalThis,
    "fetch",
    async () => new Response("invalid", { status: 200 }),
  );
  await assert.rejects(startSession(), { kind: "bad_response" });
  mock.restoreAll();
  mock.method(globalThis, "fetch", async () => {
    throw new TypeError("Network failed");
  });
  await assert.rejects(startSession(), { kind: "unreachable" });
  mock.restoreAll();
  mock.method(
    globalThis,
    "fetch",
    async () => new Response(null, { status: 204 }),
  );
  await assert.doesNotReject(stopVoice("session-test"));
});
