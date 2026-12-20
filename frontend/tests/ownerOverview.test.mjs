import assert from 'node:assert/strict';
import { afterEach, mock, test } from 'node:test';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { getOwnerOverview, parseOwnerOverview } from '../src/lib/ownerOverviewApi.ts';
import { focusedCallback, focusedRequest } from '../src/lib/workspaceLinks.ts';
import { uiFor } from './uiLoader.mjs';

afterEach(() => mock.restoreAll());
const panel = { status: 'ready', checked_at: '2026-11-13T12:00:00Z', action: 'Review', href: '/workbench', metrics: [{ label: 'Needs verification', value: 3 }], items: [] };
const view = { actor: { id: 'owner', role: 'admin', clinic_id: 'test' }, automation_enabled: false, callbacks: panel, workflows: panel, delivery: panel };

test('overview parses unavailable sections without inventing zero metrics', () => {
  const parsed = parseOwnerOverview({ ...view, workflows: { status: 'unavailable', checked_at: panel.checked_at, action: 'Review', href: '/workbench', message: 'Check failed' } });
  assert.equal(parsed.workflows.status, 'unavailable');
  assert.equal('metrics' in parsed.workflows, false);
  for (const bad of [{ ...panel, metrics: [{ label: 'bad', value: -1 }] }, { ...panel, href: 'https://example.test' }, { ...panel, items: [{id:'x',label:'x',status:'failed',href:'/admin'}] }])
    assert.throws(() => parseOwnerOverview({ ...view, delivery: bad }));
});
test('overview requests keep credentials in headers and never read error bodies', async () => {
  const called = mock.method(globalThis, 'fetch', async () => Response.json(view));
  await getOwnerOverview('synthetic-staff');
  const [url, init] = called.mock.calls[0].arguments;
  assert.equal(url, '/api/staff/overview'); assert.equal(init.headers.Authorization, 'Bearer synthetic-staff');
  assert.equal(init.cache, 'no-store');
  mock.restoreAll();
  mock.method(globalThis, 'fetch', async () => new Response('PRIVATE DRIVER DETAILS', { status: 503 }));
  await assert.rejects(getOwnerOverview('synthetic'), (e) => !e.message.includes('PRIVATE'));
});
test('attention panels show unavailable states and uncertainty without a retry action', () => {
  const { AttentionPanel } = uiFor('clinic')('OwnerOverview');
  const unavailable = renderToStaticMarkup(React.createElement(AttentionPanel, { title: 'Requests', panel: {status:'unavailable',checked_at:panel.checked_at,action:'Review',href:'/workbench',message:'Could not check'},leave:()=>{} }));
  assert.match(unavailable, /Unavailable/); assert.match(unavailable, /Could not check/); assert.doesNotMatch(unavailable, /<dd>0/);
  const uncertain = renderToStaticMarkup(React.createElement(AttentionPanel, { title:'Recovery',panel:{...panel,items:[{id:'TSK-1',label:'Communication',status:'uncertain',href:'/workbench#request=TSK-1'}]},leave:()=>{} }));
  assert.match(uncertain, /href="\/workbench#request=TSK-1"/); assert.doesNotMatch(uncertain, /Retry send|Send again/);
});
test('owner pages have one active navigation link and caller pages remain focused', () => {
  const { WorkspaceShell } = uiFor('clinic')('WorkspaceShell');
  for (const page of ['overview','team','booking','diagnostics']) {
    const html = renderToStaticMarkup(React.createElement(WorkspaceShell,{page}));
    assert.equal((html.match(/aria-current="page"/g)??[]).length,1);
  }
  const { WorkspaceHeader } = uiFor('clinic')('WorkspaceHeader');
  const caller = renderToStaticMarkup(React.createElement(WorkspaceHeader,{page:'front-desk'}));
  assert.doesNotMatch(caller,/href="\/(team|overview|booking)"/);
});
test('focus links accept bounded public references, not arbitrary input', () => {
  assert.equal(focusedCallback('#callback=ESC-0201'),'ESC-0201');
  assert.equal(focusedCallback('#callback=esc-m0001'),'ESC-M0001');
  assert.equal(focusedRequest('#request=TSK-abc'),'TSK-abc');
  for (const bad of ['#callback=token-secret','#callback=ESC-1&token=secret','#request=https://example.test','#request=<script>']) {
    assert.equal(focusedCallback(bad),null); assert.equal(focusedRequest(bad),null);
  }
});
