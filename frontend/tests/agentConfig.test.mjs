import assert from "node:assert/strict";
import { afterEach, mock, test } from "node:test";
import { AgentConfigError, getAgentConfig, parseAgentConfig, saveAgentConfig } from "../src/lib/agentConfigApi.ts";
import { GET, POST } from "../src/app/api/[...path]/route.ts";

afterEach(() => mock.restoreAll());
const fixture = () => ({
  revision: 3, business_profile: "clinic", updated_by: "admin-a", updated_at: "2026-11-12T05:00:00Z",
  configuration: { greeting: null, agent_model: "openai:gpt-5.4-mini",
    cartesia_voice_id: "00000000-0000-4000-8000-000000000001", voice_idle_timeout_seconds: 120,
    voice_filler: true, turn_end_grace_ms: 800, turn_end_grace_connector_ms: 1800,
    deepgram_eot_threshold: null, deepgram_eot_timeout_ms: null },
  effective_models: [{ role: "supervisor", spec: "openai:gpt-5.4-mini", inherited: true }],
  providers: { openai: true, anthropic: false }, services: { voice_input: true, voice_output: false },
  readonly: { deepgram_model: "flux-general-en", cartesia_model: "sonic-3.6", agent_effort: "low", openai_reasoning_effort: null },
  validation_issues: [], history: [{ revision: 3, saved_by: "admin-a", saved_at: "2026-11-12T05:00:00Z" }],
  applies_to: "new_conversations",
});

test("admin configuration parsing keeps only declared non-secret fields and validates revisions", () => {
  const source = { ...fixture(), api_key: "must-be-dropped", configuration: { ...fixture().configuration, token: "drop" } };
  const parsed = parseAgentConfig(source);
  assert.equal(parsed.revision, 3);
  assert.equal(parsed.configuration.greeting, null);
  assert.deepEqual(parsed.providers, [{ id: "openai", configured: true }, { id: "anthropic", configured: false }]);
  assert.doesNotMatch(JSON.stringify(parsed), /must-be-dropped|token/);
  for (const bad of [{ ...fixture(), revision: -1 }, { ...fixture(), applies_to: "active_calls" },
    { ...fixture(), configuration: { ...fixture().configuration, voice_filler: "yes" } },
    { ...fixture(), services: null }]) assert.throws(() => parseAgentConfig(bad), AgentConfigError);
});

test("configuration saves send the exact revision with a memory-only bearer and no automatic retry", async () => {
  const fetch = mock.method(globalThis, "fetch", async () => Response.json(fixture()));
  const config = fixture().configuration;
  await saveAgentConfig("private-admin", { base_revision: 3, configuration: config });
  const [url, options] = fetch.mock.calls[0].arguments;
  assert.equal(url, "/api/staff/agent-config");
  assert.equal(options.headers.Authorization, "Bearer private-admin");
  assert.equal(options.cache, "no-store");
  assert.equal(options.method, "POST");
  assert.deepEqual(JSON.parse(options.body), { base_revision: 3, configuration: config });
  assert.equal(fetch.mock.callCount(), 1);
});

test("admin auth, scope and stale saves use actionable safe errors", async () => {
  for (const [status, kind] of [[401, "unauthorized"], [403, "forbidden"], [404, "unauthorized"],
    [409, "conflict"], [422, "invalid"], [503, "unavailable"]]) {
    const fetch = mock.method(globalThis, "fetch", async () => Response.json({ detail: "private-server-detail" }, { status }));
    await assert.rejects(getAgentConfig("admin"), (error) => error instanceof AgentConfigError && error.kind === kind && !error.message.includes("private-server-detail"));
    assert.equal(fetch.mock.callCount(), 1);
    fetch.mock.restore();
  }
});

test("proxy forwards only the exact configuration path and preserves staff authentication", async () => {
  const fetch = mock.method(globalThis, "fetch", async () => Response.json(fixture()));
  const path = { params: Promise.resolve({ path: ["staff", "agent-config"] }) };
  const request = new Request("http://app.test/api/staff/agent-config", { headers: { Authorization: "Bearer admin" } });
  assert.equal((await GET(request, path)).status, 200);
  assert.equal(fetch.mock.calls[0].arguments[1].headers.get("authorization"), "Bearer admin");
  assert.equal((await POST(new Request(request, { method: "POST", body: "{}" }), path)).status, 200);
  assert.equal((await GET(request, { params: Promise.resolve({ path: ["staff", "agent-config", "credentials"] }) })).status, 404);
  assert.equal(fetch.mock.callCount(), 2);
});
