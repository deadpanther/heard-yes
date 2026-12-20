import assert from 'node:assert/strict';
import { afterEach, mock, test } from 'node:test';
import { readFileSync, existsSync } from 'node:fs';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import ts from 'typescript';
import { AgentConfigError } from '../src/lib/agentConfigApi.ts';
import { configurationChanges, getConfigurationHistory, getConfigurationSnapshot, parsePreview, parseRevisionPage,
  parseSnapshot, previewAgentConfig, restoreAgentConfig } from '../src/lib/agentPreviewApi.ts';
import { DiagnosticsError, getDiagnostics, parseDiagnostics, providerOutcomes } from '../src/lib/diagnosticsApi.ts';

afterEach(() => mock.restoreAll());
const stamp = '2026-11-13T12:00:00Z';
const configuration = () => ({ greeting: null, agent_model: 'demo:demo', cartesia_voice_id: '00000000-0000-4000-8000-000000000001',
  voice_idle_timeout_seconds: 120, voice_filler: true, turn_end_grace_ms: 800, turn_end_grace_connector_ms: 1800,
  deepgram_eot_threshold: null, deepgram_eot_timeout_ms: null, blocked_connectors: [],
  workspace: { industry: 'clinic', name: 'Synthetic Harbor', use_case: 'front_desk', description: '', website: '', phone: '', email: '', address: '10 Synthetic Lane', hours: 'Monday 9 to 5', knowledge: '', services: [] } });
const configView = () => ({ revision: 3, configuration: configuration(), business_profile: 'clinic', updated_by: 'owner', updated_at: stamp,
  effective_models: [], providers: { demo: true }, services: { voice_input: false, voice_output: false },
  readonly: { deepgram_model: 'synthetic', cartesia_model: 'synthetic', agent_effort: 'low', openai_reasoning_effort: null },
  validation_issues: [], history: [{ revision: 3, saved_at: stamp, saved_by: 'owner' }], applies_to: 'new_conversations' });
const preview = () => ({ mode: 'scripted_synthetic', base_revision: 3, checked_at: stamp, greeting: 'Scripted welcome',
  warnings: ['Missing live model settings.'], limitations: 'Scripted only; not live models, voice, vendor EHR or clinical safety.',
  scenarios: ['public_information', 'opening', 'staff_handoff'].map((id) => ({ id, label: id, status: 'passed',
    summary: 'Synthetic tool completed.', action: 'Check live setup separately.', tools: ['get_clinic_info'],
    transcript: [{ speaker: 'caller', text: 'Synthetic question' }, { speaker: 'supervisor', text: 'Synthetic answer' }] })) });
const diagnostics = () => ({ checked_at: stamp, revision: 3, scope: 'process_local', process_started_at: stamp, observation_limit: 100,
  limitations: 'Worker-local; lost on restart. No live probes.',
  checks: [{ id: 'openai', label: 'OpenAI', status: 'configured', evidence: 'configuration_only', action: 'Presence does not prove access or credit.' }],
  observations: [{ provider: 'openai', operation: 'structured', outcome: 'credit_quota_exhausted', observed_at: stamp, matches_current_model: true }] });

test('preview sends the exact unsaved candidate and current base without publishing or retrying', async () => {
  const fetch = mock.method(globalThis, 'fetch', async () => Response.json(preview()));
  const draft = configuration(); draft.workspace.hours = 'Draft hours, not saved';
  const result = await previewAgentConfig('synthetic-admin', { base_revision: 3, configuration: draft });
  assert.equal(result.mode, 'scripted_synthetic');
  const [url, options] = fetch.mock.calls[0].arguments;
  assert.equal(url, '/api/staff/agent-config/preview'); assert.equal(options.method, 'POST');
  assert.equal(options.headers.Authorization, 'Bearer synthetic-admin'); assert.equal(options.cache, 'no-store');
  assert.deepEqual(JSON.parse(options.body), { base_revision: 3, configuration: draft });
  assert.equal(fetch.mock.callCount(), 1);
});

test('preview and snapshot boundaries drop extras and reject malformed scenario modes or revision data', () => {
  assert.doesNotMatch(JSON.stringify(parsePreview({ ...preview(), raw_provider_body: 'secret' })), /secret|raw_provider_body/);
  for (const bad of [{ ...preview(), mode: 'live_model_validated' }, { ...preview(), scenarios: [] },
    { ...preview(), scenarios: preview().scenarios.map((s) => ({ ...s, status: 'safe' })) }]) assert.throws(() => parsePreview(bad), AgentConfigError);
  assert.equal(parseSnapshot({ revision: 2, saved_by: 'owner', saved_at: stamp, configuration: configuration() }).revision, 2);
  assert.throws(() => parseSnapshot({ revision: -1, saved_by: 'owner', saved_at: stamp, configuration: configuration() }), AgentConfigError);
  assert.throws(() => parseRevisionPage({ revisions: [], next_before_revision: '2' }), AgentConfigError);
});

test('revision history and restore use safe selectors and exact current base, with a new resulting revision', async () => {
  const fetch = mock.method(globalThis, 'fetch', async (url) => Response.json(url.endsWith('/restore') ? configView() : url.includes('/revisions/') ?
    { revision: 1, configuration: configuration(), saved_at: stamp, saved_by: 'owner' } : { revisions: [], next_before_revision: null }));
  await getConfigurationHistory('admin', 2); await getConfigurationSnapshot('admin', 1);
  await restoreAgentConfig('admin', { base_revision: 2, source_revision: 1 });
  assert.deepEqual(fetch.mock.calls.map((c) => c.arguments[0]), ['/api/staff/agent-config/history?before_revision=2', '/api/staff/agent-config/revisions/1', '/api/staff/agent-config/restore']);
  assert.deepEqual(JSON.parse(fetch.mock.calls[2].arguments[1].body), { base_revision: 2, source_revision: 1 });
  assert.ok(fetch.mock.calls.every((c) => !c.arguments[0].includes('admin')));
});

test('diagnostics parsing allows only fixed safe outcome/evidence categories and strips provider bodies', () => {
  const parsed = parseDiagnostics({ ...diagnostics(), provider_body: 'SECRET', observations: diagnostics().observations.map((o) => ({ ...o, message: 'SECRET' })) });
  assert.doesNotMatch(JSON.stringify(parsed), /SECRET|provider_body|message/);
  for (const outcome of Object.keys(providerOutcomes)) assert.equal(parseDiagnostics({ ...diagnostics(), observations: [{ ...diagnostics().observations[0], outcome }] }).observations[0].outcome, outcome);
  for (const bad of [{ ...diagnostics(), scope: 'durable' }, { ...diagnostics(), observations: [{ ...diagnostics().observations[0], outcome: 'secret body' }] },
    { ...diagnostics(), process_started_at: 'never' }, { ...diagnostics(), checks: [{ ...diagnostics().checks[0], evidence: 'live_verified' }] }]) assert.throws(() => parseDiagnostics(bad), DiagnosticsError);
});

test('diagnostics reads existing evidence with in-memory authorization and no probe body', async () => {
  const fetch = mock.method(globalThis, 'fetch', async () => Response.json(diagnostics()));
  await getDiagnostics('synthetic-admin');
  const [url, options] = fetch.mock.calls[0].arguments;
  assert.equal(url, '/api/staff/diagnostics'); assert.equal(options.headers.Authorization, 'Bearer synthetic-admin');
  assert.equal(options.cache, 'no-store'); assert.equal(options.body, undefined); assert.equal(fetch.mock.callCount(), 1);
});

test('all operation errors remain safe and stale previews/restores require reload instead of retry', async () => {
  for (const status of [401, 403, 409, 422, 503]) {
    const fetch = mock.method(globalThis, 'fetch', async () => Response.json({ detail: 'SECRET_PROVIDER_BODY' }, { status }));
    await assert.rejects(previewAgentConfig('admin', { base_revision: 3, configuration: configuration() }), (error) => error instanceof AgentConfigError && !error.message.includes('SECRET'));
    await assert.rejects(restoreAgentConfig('admin', { base_revision: 3, source_revision: 1 }), (error) => error instanceof AgentConfigError && !error.message.includes('SECRET'));
    await assert.rejects(getDiagnostics('admin'), (error) => error instanceof DiagnosticsError && !error.message.includes('SECRET'));
    assert.equal(fetch.mock.callCount(), 3); fetch.mock.restore();
  }
});

function component(id) {
  const cache = new Map();
  function load(name, parent = import.meta.url) {
    if (name.endsWith('.css')) return {};
    if (!name.startsWith('@/') && !name.startsWith('.')) return createRequire(parent)(name);
    const base = name.startsWith('@/') ? new URL('../src/' + name.slice(2), import.meta.url) : new URL(name, parent);
    const file = [base, new URL(base.href + '.tsx'), new URL(base.href + '.ts')].find((candidate) => /\.tsx?$/.test(candidate.pathname) && existsSync(candidate));
    if (!file) throw new Error('No module ' + name);
    if (cache.has(file.href)) return cache.get(file.href).exports;
    const componentModule = { exports: {} }; cache.set(file.href, componentModule);
    const output = ts.transpileModule(readFileSync(file, 'utf8'), { fileName: fileURLToPath(file), compilerOptions: { jsx: ts.JsxEmit.ReactJSX, module: ts.ModuleKind.CommonJS } }).outputText;
    new Function('require', 'module', 'exports', output)((next) => load(next, file.href), componentModule, componentModule.exports);
    return componentModule.exports;
  }
  return load(id);
}
const render = (View, props) => renderToStaticMarkup(React.createElement(View, props));
function nodes(tree, type) {
  if (Array.isArray(tree)) return tree.flatMap((c) => nodes(c, type));
  if (!React.isValidElement(tree)) return [];
  return [...(tree.type === type ? [tree] : []), ...nodes(tree.props.children, type)];
}

test('standalone diagnostics sign-in masks credentials and empty worker evidence is explicitly unknown', () => {
  const { Diagnostics, DiagnosticsEvidence } = component('@/components/Diagnostics');
  const html = render(Diagnostics);
  assert.match(html, /type="password"/); assert.match(html, /autoComplete="off"/);
  assert.match(html, /Sign in to inspect diagnostics/); assert.doesNotMatch(html, /Workspace navigation|href=/);
  const empty = render(DiagnosticsEvidence, { view: { ...diagnostics(), observations: [] } });
  assert.match(empty, /Availability is unknown/); assert.match(empty, /restart clears/); assert.match(empty, /configuration only/);
  const evidence = render(DiagnosticsEvidence, { view: diagnostics() });
  assert.match(evidence, /Credit or quota exhausted/); assert.match(evidence, /Credentials may have changed/);
  for (const file of ['Diagnostics.tsx', 'admin/ConfigurationPreview.tsx', 'admin/ConfigurationHistory.tsx']) {
    assert.doesNotMatch(readFileSync(new URL('../src/components/' + file, import.meta.url), 'utf8'), /localStorage|sessionStorage|document\.cookie|console\./);
  }
});

test('preview shows scripted scope and useful failures rather than a live-model safety claim', () => {
  const { PreviewResults } = component('@/components/admin/ConfigurationPreview');
  const result = preview(); result.scenarios[0].status = 'needs_attention';
  result.scenarios[0].action = 'Add public hours and address in Business details.';
  const html = render(PreviewResults, { result });
  assert.match(html, /Needs attention/); assert.match(html, /Add public hours and address/);
  assert.match(html, /not live models, voice, vendor EHR or clinical safety/);
  assert.match(html, /using your draft/); assert.match(html, /Synthetic caller|Scripted assistant/);
});

test('restore compares saved field values and waits for an explicit confirmation', () => {
  const { RestoreConfirmation } = component('@/components/admin/ConfigurationHistory');
  const current = configuration(), previous = { ...configuration(), workspace: { ...configuration().workspace, hours: 'Friday closed' } };
  assert.deepEqual(configurationChanges(current, previous), [{ label: 'Public hours', before: 'Monday 9 to 5', after: 'Friday closed' }]);
  let confirmed = 0;
  const props = { snapshot: { revision: 1, configuration: previous, saved_at: stamp, saved_by: 'owner' }, view: configView(),
    dirty: true, busy: false, confirm: () => confirmed++, close() {} };
  const tree = RestoreConfirmation(props);
  assert.equal(confirmed, 0); nodes(tree, 'button')[1].props.onClick(); assert.equal(confirmed, 1);
  const html = render(RestoreConfirmation, props);
  assert.match(html, /revision 4/); assert.match(html, /Friday closed/); assert.match(html, /unpublished draft will be replaced/);
  assert.match(html, /Existing conversations keep/); assert.match(html, /Old snapshots are preserved/);
  assert.ok(nodes(RestoreConfirmation({ ...props, busy: true }), 'button').every((button) => button.props.disabled));
});
