import assert from "node:assert/strict";
import { test } from "node:test";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import ts from "typescript";
import * as configApi from "../src/lib/agentConfigApi.ts";
import { configurationFor, dirtyDraft, draftFor } from "../src/lib/agentSetupForm.ts";
import { brandFor } from "../src/lib/brand.ts";

const business = { industry: "clinic", name: "Harbor Care", use_case: "front_desk", description: "Local care and reception", website: "", phone: "555-0100", email: "", address: "", hours: "", knowledge: "", services: ["Appointments"] };
function fixture() {
  return configApi.parseAgentConfig({ revision: 3, business_profile: "clinic", updated_by: "admin", updated_at: "2026-11-12T00:00:00Z",
    configuration: { greeting: null, agent_model: "openai:gpt-5.4-mini", cartesia_voice_id: "00000000-0000-4000-8000-000000000001", voice_idle_timeout_seconds: 120, voice_filler: true, turn_end_grace_ms: 800, turn_end_grace_connector_ms: 1800, deepgram_eot_threshold: null, deepgram_eot_timeout_ms: null },
    effective_models: [], providers: { openai: true }, services: { voice_input: true, voice_output: false }, readonly: { deepgram_model: "flux-general-en", cartesia_model: "sonic-3.6", agent_effort: "low", openai_reasoning_effort: null }, validation_issues: [], history: [], applies_to: "new_conversations",
    setup: { domains: ["clinic", "salon", "restaurant", "bar", "school", "university"].map((id) => ({ id, label: id, description: id + " front desk", booking_scope: "Confirmed bookings only" })),
      business_defaults: business, booking_source: "Demo booking records", use_cases: [{ id: "front_desk", label: "General reception", description: "Help visitors.", available: true }, { id: "intake", label: "Request intake", description: "Requires workflows.", available: false }],
      connectors: [{ id: "sandbox.message", name: "Sandbox message", description: "Local preview only", sandbox: true, permissions: [], data_categories: ["message_content"], destinations: [], category: "Local preview", supported: true, setup_fields: [], setup_help: "No messages leave.", server_configured: true, workspace_enabled: true },
        { id: "smtp.email", name: "SMTP email", description: "Approved email", sandbox: false, permissions: ["message.send"], data_categories: ["email_address"], destinations: ["SMTP server"], category: "Email", supported: true, setup_fields: ["SMTP_HOST", "SMTP_PASSWORD"], setup_help: "Add a sender on the server.", server_configured: false, workspace_enabled: true }] },
  });
}

test("business defaults become an explicit first setup, with normalized website and services", () => {
  const view = fixture(), draft = draftFor(view);
  assert.equal(draft.workspace.name, "Harbor Care");
  assert.equal(dirtyDraft(draft, view), true);
  draft.workspace.website = "harbor.example";
  draft.servicesText = "Appointments\n Questions \nAppointments";
  const saved = configurationFor(draft);
  assert.equal(saved.workspace.website, "https://harbor.example");
  assert.deepEqual(saved.workspace.services, ["Appointments", "Questions"]);
  assert.equal(saved.agent_model, "openai:gpt-5.4-mini");
  assert.deepEqual(saved.blocked_connectors, []);
});

test("published setup preserves connection restrictions and rejects accidental private website URLs", () => {
  const view = fixture();
  view.configuration.workspace = { ...business };
  view.configuration.blocked_connectors = ["smtp.email"];
  const draft = draftFor(view);
  assert.equal(dirtyDraft(draft, view), false);
  assert.deepEqual(configurationFor(draft).blocked_connectors, ["smtp.email"]);
  draft.workspace.website = "https://user:password@example.com";
  assert.throws(() => configurationFor(draft), configApi.AgentConfigError);
});

test("mismatched industry and disabled purposes prepare a publishable repair draft", () => {
  const view = fixture();
  view.configuration.workspace = { ...business, industry: "school", name: "Old school" };
  view.configuration.greeting = "Welcome to the old school.";
  const repaired = draftFor(view);
  assert.equal(repaired.workspace.industry, "clinic");
  assert.equal(repaired.workspace.name, "Harbor Care");
  assert.equal(repaired.greeting, "");
  assert.equal(dirtyDraft(repaired, view), true);
  view.configuration.workspace = { ...business, use_case: "intake" };
  assert.equal(draftFor(view).workspace.use_case, "front_desk");
  assert.equal(dirtyDraft(draftFor(view), view), true);
});

const nativeRequire = createRequire(import.meta.url);
const root = fileURLToPath(new URL("../src/", import.meta.url));
function component(id) {
  const cache = new Map();
  function load(name, parent = root) {
    if (name === "@/lib/brand") return { brand: brandFor("clinic") };
    if (name === "@/lib/agentConfigApi") return configApi;
    if (!name.startsWith("@/components/") && !name.startsWith(".")) return nativeRequire(name);
    const file = name.startsWith("@/") ? resolve(root, name.slice(2) + ".tsx") : resolve(parent, name + ".tsx");
    if (cache.has(file)) return cache.get(file).exports;
    const componentModule = { exports: {} }; cache.set(file, componentModule);
    const output = ts.transpileModule(readFileSync(file, "utf8"), { compilerOptions: { jsx: ts.JsxEmit.ReactJSX, module: ts.ModuleKind.CommonJS } }).outputText;
    new Function("require", "module", "exports", output)((dep) => load(dep, dirname(file)), componentModule, componentModule.exports);
    return componentModule.exports;
  }
  return load(id);
}

test("business setup presents six types with a separate-workspace action and public details", () => {
  const { BusinessSetup } = component("@/components/admin/BusinessSetup");
  const view = fixture(), draft = draftFor(view);
  const html = renderToStaticMarkup(React.createElement(BusinessSetup, { draft, setup: view.setup, busy: false, changeBusiness() {}, servicesChanged() {}, plan() {}, importBusiness() {} }));
  assert.match(html, /What kind of business/);
  assert.equal((html.match(/class="domain-option/g) || []).length, 6);
  assert.match(html, /Plan a new workspace/);
  assert.match(html, /Public contact email/);
  assert.match(html, /Actual appointment venues and bookable times/);
});

test("use-case choices are explicit and unavailable workflows stay disabled", () => {
  const { UseCaseSetup } = component("@/components/admin/BusinessSetup");
  const view = fixture();
  const html = renderToStaticMarkup(React.createElement(UseCaseSetup, { draft: draftFor(view), setup: view.setup, busy: false, changeBusiness() {} }));
  assert.match(html, /role="radiogroup"/);
  assert.match(html, /Requires enabled staff workflows/);
  assert.match(html, /Public knowledge/);
  assert.match(html.match(/<input[^>]*value="intake"[^>]*>/)?.[0] ?? "", /disabled=""/);
});

test("connections distinguish a real local preview from missing server setup", () => {
  const { ConnectionsSetup } = component("@/components/admin/ConnectionsSetup");
  const view = fixture();
  const html = renderToStaticMarkup(React.createElement(ConnectionsSetup, { connections: view.setup.connectors, blocked: [], busy: false, changed() {} }));
  assert.match(html, /Local preview/);
  assert.match(html, /Setup needed/);
  assert.match(html, /How to set up/);
  assert.doesNotMatch(html, /type="password"|SMTP_PASSWORD/);
  assert.match(html, /cannot recall a send already in progress/);
});
