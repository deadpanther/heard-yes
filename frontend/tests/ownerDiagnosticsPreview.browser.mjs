// Optional offline browser check: real guided setup and diagnostics components,
// synthetic fetch fixtures, no dev server or provider. Pass a disposable node_modules
// containing playwright and esbuild as argv[2]. Next's navigation boundary is an anchor.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const frontend = fileURLToPath(new URL('../', import.meta.url));
const load = createRequire(path.join(process.argv[2] || path.join(frontend, 'node_modules'), 'package.json'));
const { build } = load('esbuild'), { chromium } = load('playwright');
const bundled = await build({
  stdin: { contents: `import React from 'react'; import {createRoot} from 'react-dom/client';
    import {AgentConfigAdmin} from ${JSON.stringify(path.join(frontend, 'src/components/AgentConfigAdmin.tsx'))};
    import {Diagnostics} from ${JSON.stringify(path.join(frontend, 'src/components/Diagnostics.tsx'))};
    const root=createRoot(document.getElementById('root')); window.testRoot=root;
    window.mountAdmin=()=>root.render(React.createElement(AgentConfigAdmin));
    window.diagnosticsRef=React.createRef();
    window.mountDiagnostics=()=>root.render(React.createElement(Diagnostics,{ref:window.diagnosticsRef}));
    window.mountAdmin();`, resolveDir: frontend, loader: 'tsx' },
  bundle: true, write: false, platform: 'browser', format: 'iife', loader: { '.css': 'empty' },
  tsconfig: path.join(frontend, 'tsconfig.json'), define: { 'process.env.NODE_ENV': '"production"', 'process.env.NEXT_PUBLIC_BUSINESS_PROFILE': '"clinic"', 'process.env.NEXT_PUBLIC_BUSINESS_NAME': '""' },
  plugins: [{ name: 'navigation-boundary', setup(build) {
    build.onResolve({ filter: /^next\/link$/ }, () => ({ path: 'link', namespace: 'test-navigation' }));
    build.onLoad({ filter: /.*/, namespace: 'test-navigation' }, () => ({ contents: `import React from 'react'; export default function Link({prefetch,...props}){return React.createElement('a',props)}`, resolveDir: frontend }));
  } }],
});
const browser = await chromium.launch({ headless: true });
try {
  const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
  const errors = []; page.on('pageerror', (error) => errors.push(error.message));
  // Any real request is a test failure: every application fetch below is scripted.
  page.on('request', (request) => errors.push('Unexpected network request: ' + request.url()));
  await page.setContent('<!doctype html><html lang="en"><head><meta charset="utf-8"></head><body><div id="root"></div></body></html>');
  for (const file of ['src/app/globals.css', 'src/app/admin/admin.css', 'src/components/admin/configuration-preview.css', 'src/components/diagnostics.css']) {
    await page.addStyleTag({ content: readFileSync(path.join(frontend, file), 'utf8').replace('@import "tailwindcss";', '') });
  }
  await page.evaluate(() => {
    for (const name of ['localStorage', 'sessionStorage']) Object.defineProperty(window, name, { get() { throw new Error('Persistent credential storage is forbidden'); } });
    const stamp = '2026-11-13T12:00:00Z';
    const workspace = { industry: 'clinic', name: 'Synthetic Harbor', use_case: 'front_desk', description: '', website: '', phone: '', email: '', address: '10 Synthetic Lane', hours: 'Monday 9 AM to 5 PM', knowledge: '', services: [] };
    const config = { greeting: null, agent_model: 'demo:demo', cartesia_voice_id: '00000000-0000-4000-8000-000000000001', voice_idle_timeout_seconds: 120,
      voice_filler: true, turn_end_grace_ms: 800, turn_end_grace_connector_ms: 1800, deepgram_eot_threshold: null, deepgram_eot_timeout_ms: null,
      workspace, blocked_connectors: [] };
    const state = window.ownerTest = { calls: [], revision: 3, config, failNext: 0, deferNext: false, complete: null,
      observations: [], snapshots: new Map([[1, { ...config, workspace: { ...workspace, hours: 'Friday closed' } }]]) };
    const view = () => ({ revision: state.revision, configuration: state.config, business_profile: 'clinic', updated_by: 'owner', updated_at: stamp,
      effective_models: [], providers: { demo: true }, services: { voice_input: false, voice_output: false },
      readonly: { deepgram_model: 'synthetic', cartesia_model: 'synthetic', agent_effort: 'low', openai_reasoning_effort: null },
      validation_issues: [], history: [state.revision, 1].map((revision) => ({ revision, saved_by: 'owner', saved_at: stamp })), applies_to: 'new_conversations',
      setup: { domains: [{ id: 'clinic', label: 'Healthcare', description: 'Clinic front desk', booking_scope: 'Confirmed appointments only' }],
        use_cases: [{ id: 'front_desk', label: 'General reception', description: 'Welcome and assist', available: true }],
        business_defaults: workspace, connectors: [], booking_source: 'Demo booking records' } });
    window.fetch = async (url, options = {}) => {
      const body = options.body ? JSON.parse(options.body) : null;
      state.calls.push({ url, body, authorization: options.headers.Authorization });
      let response;
      if (state.failNext) { response = Response.json({ detail: 'SECRET_PROVIDER_BODY' }, { status: state.failNext }); state.failNext = 0; }
      else if (url === '/api/staff/agent-config') response = Response.json(view());
      else if (url.endsWith('/preview')) response = Response.json({ mode: 'scripted_synthetic', base_revision: body.base_revision, checked_at: stamp,
        greeting: 'Scripted welcome', warnings: [], limitations: 'Scripted synthetic preview. Not live models, voice, vendor EHR or clinical safety.',
        scenarios: ['public_information', 'opening', 'staff_handoff'].map((id) => ({ id, label: id, status: id === 'public_information' && !body.configuration.workspace.hours ? 'needs_attention' : 'passed',
          summary: 'Used draft: ' + body.configuration.workspace.hours, action: 'Review your published facts.', tools: ['get_clinic_info'],
          transcript: [{ speaker: 'caller', text: 'Synthetic question' }, { speaker: 'supervisor', text: body.configuration.workspace.name }] })) });
      else if (url.includes('/revisions/')) { const revision = Number(url.split('/').at(-1)); response = Response.json({ revision, configuration: state.snapshots.get(revision), saved_at: stamp, saved_by: 'owner' }); }
      else if (url.endsWith('/restore')) { state.revision++; state.config = state.snapshots.get(body.source_revision); response = Response.json(view()); }
      else if (url.includes('/history')) response = Response.json({ revisions: view().history, next_before_revision: null });
      else if (url.endsWith('/diagnostics')) response = Response.json({ checked_at: stamp, revision: state.revision, scope: 'process_local', process_started_at: stamp,
        observation_limit: 100, checks: [{ id: 'openai', label: 'OpenAI', status: 'configured', evidence: 'configuration_only', action: 'Presence is not access or credit proof.' }],
        observations: state.observations, limitations: 'Last 100 outcomes in this worker only, lost on restart. No live probes.' });
      else throw new Error('Unexpected fixture route');
      if (state.deferNext) { state.deferNext = false; return await new Promise((resolve) => { state.complete = () => resolve(response); }); }
      return response;
    };
  });
  await page.addScriptTag({ content: bundled.outputFiles[0].text });
  const visible = async (locator) => locator.waitFor({ state: 'visible' });
  const review = () => page.getByRole('button', { name: /Review & publish/ }).click();
  const signIn = async () => {
    await page.getByLabel('Admin credential', { exact: true }).fill('synthetic-admin');
    await page.getByRole('button', { name: 'Continue to business setup' }).click();
    await visible(page.getByLabel('Business name', { exact: true }));
  };
  await signIn();
  await page.getByLabel('Public opening hours', { exact: true }).fill('Draft Tuesday 10 AM to 4 PM');
  await review();
  await page.getByRole('button', { name: 'Run draft preview' }).click();
  await visible(page.getByText('Used draft: Draft Tuesday 10 AM to 4 PM').first());
  assert.equal(await page.evaluate(() => window.ownerTest.calls.filter((c) => c.url === '/api/staff/agent-config' && c.body).length), 0);
  assert.equal(await page.evaluate(() => window.ownerTest.calls.find((c) => c.url.endsWith('/preview')).body.configuration.workspace.hours), 'Draft Tuesday 10 AM to 4 PM');
  await page.getByRole('button', { name: 'Review revision 1', exact: true }).click();
  await visible(page.getByRole('dialog'));
  await visible(page.getByText('Restore: Friday closed', { exact: true }));
  await page.getByRole('dialog').getByRole('button', { name: 'Cancel', exact: true }).click();
  assert.equal(await page.evaluate(() => window.ownerTest.calls.filter((c) => c.url.endsWith('/restore')).length), 0);
  await page.getByRole('button', { name: 'Review revision 1', exact: true }).click();
  await page.getByRole('dialog').getByRole('button', { name: 'Restore as new revision', exact: true }).click();
  await visible(page.getByText('Restored as new revision 4.', { exact: false }));
  assert.deepEqual(await page.evaluate(() => window.ownerTest.calls.find((c) => c.url.endsWith('/restore')).body), { base_revision: 3, source_revision: 1 });
  await page.setViewportSize({ width: 390, height: 844 });
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), true);
  await page.evaluate(() => { window.ownerTest.failNext = 409; });
  await page.getByRole('button', { name: 'Run draft preview' }).click();
  await visible(page.getByText('Reload required', { exact: true }));
  assert.equal(await page.getByRole('button', { name: 'Run draft preview' }).isDisabled(), true);
  assert.doesNotMatch(await page.locator('body').innerText(), /SECRET_PROVIDER_BODY/);
  await page.getByRole('button', { name: 'Reload', exact: true }).click();
  await page.getByRole('button', { name: 'Sign out', exact: true }).click();
  await visible(page.getByRole('heading', { name: 'Sign in to set up' }));
  await page.evaluate(() => window.mountDiagnostics());
  await visible(page.getByRole('heading', { name: 'Sign in to inspect diagnostics' }));
  const diagnosticsSignIn = async () => {
    await page.getByLabel('Admin credential', { exact: true }).fill('synthetic-admin');
    await page.getByRole('button', { name: 'Continue to diagnostics' }).click();
    await visible(page.getByRole('heading', { name: 'Current configuration' }));
  };
  await diagnosticsSignIn();
  await visible(page.getByRole('heading', { name: 'No provider observations since this worker started' }));
  await page.evaluate(() => { window.ownerTest.observations = [{ provider: 'openai', operation: 'structured', outcome: 'credit_quota_exhausted', observed_at: '2026-11-13T12:00:00Z', matches_current_model: true }]; });
  await page.getByRole('button', { name: 'Refresh diagnostics' }).click();
  await visible(page.getByText('Credit or quota exhausted', { exact: true }));
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), true);
  await page.evaluate(() => { window.ownerTest.failNext = 503; });
  await page.getByRole('button', { name: 'Refresh diagnostics' }).click();
  await visible(page.getByRole('alert')); assert.match(await page.getByRole('alert').innerText(), /previous fetch/);
  assert.doesNotMatch(await page.locator('body').innerText(), /SECRET_PROVIDER_BODY/);
  await page.evaluate(() => { window.ownerTest.failNext = 403; });
  await page.getByRole('button', { name: 'Refresh diagnostics' }).click();
  await visible(page.getByRole('heading', { name: 'Sign in to inspect diagnostics' }));
  assert.equal(await page.getByLabel('Admin credential', { exact: true }).inputValue(), '');
  await page.evaluate(() => { window.ownerTest.deferNext = true; });
  await page.getByLabel('Admin credential', { exact: true }).fill('synthetic-admin');
  await page.getByRole('button', { name: 'Continue to diagnostics' }).click();
  await page.getByRole('button', { name: 'Sign out', exact: true }).click();
  await page.evaluate(() => window.ownerTest.complete());
  await visible(page.getByRole('heading', { name: 'Sign in to inspect diagnostics' }));
  assert.equal(await page.getByRole('heading', { name: 'Recent model-provider outcomes' }).count(), 0);
  assert.ok(await page.evaluate(() => window.ownerTest.calls.every((c) => !c.url.includes('synthetic-admin') && c.authorization === 'Bearer synthetic-admin')));
  assert.deepEqual(errors, []);
  console.log('Owner browser checks passed: unsaved guided preview, restore review/cancel/confirm, stale revision recovery, diagnostics unknown/quota states, auth clearing, late response isolation and mobile layout.');
} finally { await browser.close(); }
