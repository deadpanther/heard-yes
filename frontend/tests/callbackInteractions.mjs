// Standalone synthetic DOM exercise. Install jsdom without saving, then run from frontend/.
// See docs/implementation/callback-operations.md for commands; no server or provider is used.
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { readFileSync, existsSync } from 'node:fs';
import { resolve, dirname } from 'node:path';
const cwd = process.cwd();
const require = createRequire(`${cwd}/package.json`);
const { JSDOM } = require('jsdom');
const dom = new JSDOM('<!doctype html><div id="root"></div>', { url: 'http://synthetic.test/staff' });
Object.assign(globalThis, { window: dom.window, self: dom.window, document: dom.window.document, HTMLElement: dom.window.HTMLElement,
  IS_REACT_ACT_ENVIRONMENT: true });
Object.defineProperty(globalThis, 'navigator', { value: dom.window.navigator, configurable: true });
const React = require('react');
const { createRoot } = require('react-dom/client');
const ts = require('typescript');
const modules = new Map();
function load(id, parent = cwd + '/src') {
  if (!id.startsWith('@/') && !id.startsWith('.')) return require(id);
  const base = id.startsWith('@/') ? resolve(cwd, 'src', id.slice(2)) : resolve(parent, id);
  const file = [base, base + '.tsx', base + '.ts'].find((path) => /\.tsx?$/.test(path) && existsSync(path));
  assert.ok(file, id);
  if (modules.has(file)) return modules.get(file).exports;
  const uiModule = { exports: {} };
  modules.set(file, uiModule);
  const output = ts.transpileModule(readFileSync(file, 'utf8'), { fileName: file, compilerOptions: {
    jsx: ts.JsxEmit.ReactJSX, module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022,
  } }).outputText;
  new Function('require', 'module', 'exports', output)((next) => load(next, dirname(file)), uiModule, uiModule.exports);
  return uiModule.exports;
}
const { StaffQueue } = load('@/components/StaffQueue');
const { act } = React;
const root = createRoot(document.getElementById('root'));
const tick = () => new Promise((resolve) => setTimeout(resolve, 30));
const calls = [];
const pollers = new Set();
const originalSetInterval = globalThis.setInterval;
const originalClearInterval = globalThis.clearInterval;
globalThis.setInterval = (fn, delay, ...args) => {
  if (delay !== 30_000) return originalSetInterval(fn, delay, ...args);
  pollers.add(fn);
  return fn;
};
globalThis.clearInterval = (id) => { if (!pollers.delete(id)) originalClearInterval(id); };
Object.defineProperty(document, 'visibilityState', { value: 'visible', configurable: true });
let unfilteredTotal = 254;
let callback = { ticket_id: 'ESC-0001', status: 'open', urgency: 'emergency', reason: 'Synthetic priority caller',
  caller: { first_name: 'Synthetic', last_name: 'Caller', phone: '(415) 555-0142' }, created_at: '2026-11-13T09:00:00',
  callback_eta: 'immediately', revision: 1, assigned_to: null, assigned_at: null, assigned_by: null,
  acknowledged_by: null, acknowledged_at: null, resolved_at: null, verified_patient_id: null, requested_action: null };
const members = [{ id: 'alice', role: 'operator' }, { id: 'bob', role: 'nurse' }, { id: 'owner', role: 'admin' }];
let pendingDetail;
let heldSearch;
let shouldHoldSearch = false;
let shouldHoldDetail = false;
globalThis.fetch = async (url, init) => {
  calls.push([url, init]);
  const actor = init.headers.Authorization.replace('Bearer ', '');
  if (url.endsWith('/roster')) return Response.json({ actor: { ...members.find((m) => m.id === actor), personal: true }, members });
  if (url.endsWith('/search')) {
    const search = JSON.parse(init.body);
    if (shouldHoldSearch) { shouldHoldSearch = false; return new Promise((resolve) => { heldSearch = resolve; }); }
    const total = search.query ? (search.query === 'missing' ? 0 : 1) : unfilteredTotal;
    const length = Math.min(search.page_size, Math.max(0, total - (search.page - 1) * search.page_size));
    const tickets = Array.from({ length }, (_, i) => i === 0 && search.page === 1 ? callback :
      { ...callback, ticket_id: `ESC-${String((search.page - 1) * search.page_size + i + 1).padStart(4, '0')}`,
        caller: { first_name: `Synthetic page ${search.page} item ${i}`, last_name: '' }, urgency: 'routine' });
    return Response.json({ tickets, total, page: search.page, page_size: search.page_size, pages: Math.ceil(total / search.page_size),
      has_previous: search.page > 1, has_next: search.page < Math.ceil(total / search.page_size) });
  }
  if (url.endsWith('/ESC-0001')) {
    if (shouldHoldDetail) { shouldHoldDetail = false; return new Promise((resolve) => { pendingDetail = resolve; }); }
    return Response.json({ ...callback, transcript: [{ speaker: 'caller', text: 'Synthetic private transcript' }] });
  }
  const body = JSON.parse(init.body);
  if (body.revision !== callback.revision) return Response.json({}, { status: 409 });
  if (url.endsWith('/acknowledge')) callback = { ...callback, revision: callback.revision + 1, acknowledged_by: actor, acknowledged_at: '2026-11-13T09:01:00' };
  else if (url.endsWith('/handover')) {
    assert.deepEqual(Object.keys(body).sort(), ['assignee_id', 'reason', 'revision']);
    callback = { ...callback, revision: callback.revision + 1, assigned_to: body.assignee_id, assigned_by: actor,
      assigned_at: '2026-11-13T09:02:00', acknowledged_by: null, acknowledged_at: null };
  } else throw new Error('Unexpected URL: ' + url);
  return Response.json(callback);
};
const button = (text) => [...document.querySelectorAll('button')].find((node) => node.textContent.trim() === text);
const card = () => document.querySelector('.staff-ticket');
const cardButton = (text) => [...card().querySelectorAll('button')].find((node) => node.textContent.trim() === text);
const changeInput = async (selector, value) => {
  await act(async () => {
    const input = document.querySelector(selector);
    const type = input.tagName === 'TEXTAREA' ? dom.window.HTMLTextAreaElement : input.tagName === 'SELECT' ? dom.window.HTMLSelectElement : dom.window.HTMLInputElement;
    Object.getOwnPropertyDescriptor(type.prototype, 'value').set.call(input, value);
    input.dispatchEvent(new dom.window.Event(input.tagName === 'SELECT' ? 'change' : 'input', { bubbles: true }));
  });
};
const click = async (node) => { assert.ok(node); await act(async () => { node.click(); await tick(); }); await act(async () => { await tick(); }); };
const poll = async () => { await act(async () => { for (const refresh of pollers) refresh(); await tick(); }); await act(async () => { await tick(); }); };
const login = async (actor) => {
  await changeInput('#staff-token', actor);
  await act(async () => { document.querySelector('.staff-signin').dispatchEvent(new dom.window.Event('submit', { bubbles: true, cancelable: true })); await tick(); });
  await act(async () => { await tick(); });
};
await act(async () => { root.render(React.createElement(StaffQueue)); });
await login('alice');
assert.match(document.body.textContent, /254 matching callbacks/);
assert.equal(document.querySelectorAll('.staff-ticket').length, 25);
await click(button('Next'));
assert.match(document.body.textContent, /Page 2 of 11/);
await poll();
assert.match(document.body.textContent, /Page 2 of 11/);
assert.equal(JSON.parse(calls.filter(([url]) => url.endsWith('/search')).at(-1)[1].body).page, 2);
await changeInput('#callback-search', 'Caller');
await act(async () => { await new Promise((resolve) => setTimeout(resolve, 240)); });
assert.equal(JSON.parse(calls.filter(([url]) => url.endsWith('/search')).at(-1)[1].body).page, 1);
assert.equal(document.querySelectorAll('.staff-ticket').length, 1);
assert.ok(calls.every(([url]) => !url.includes('Caller') && !url.includes('415')));
await click(cardButton('Acknowledge ownership'));
await act(async () => { await new Promise((resolve) => setTimeout(resolve, 240)); });
assert.match(card().textContent, /Accepted by alice/);
await click(cardButton('Hand over'));
await changeInput('#assignee-ESC-0001', 'bob');
await changeInput('#handover-reason-ESC-0001', 'Synthetic next shift');
await click(button('Assign · awaiting acceptance'));
await act(async () => { await new Promise((resolve) => setTimeout(resolve, 240)); });
assert.match(card().textContent, /Assigned to bob.*Awaiting acceptance/);
assert.doesNotMatch(card().textContent, /Accepted by bob|Accept handover/);
await click(button('Sign out'));
assert.equal(document.querySelector('#callback-search'), null);
await login('bob');
await click(cardButton('Accept handover'));
assert.match(card().textContent, /Accepted by bob/);
await click(cardButton('Hand over'));
await changeInput('#assignee-ESC-0001', 'alice');
await changeInput('#handover-reason-ESC-0001', 'Synthetic stale request');
callback = { ...callback, revision: callback.revision + 1 };
await poll();
assert.match(document.body.textContent, /This callback changed while you were writing/);
assert.equal(button('Assign · awaiting acceptance').disabled, true);
await click(cardButton('Close handover'));
await click(cardButton('Hand over'));
await changeInput('#assignee-ESC-0001', 'alice');
await changeInput('#handover-reason-ESC-0001', 'Synthetic competing assignment');
callback = { ...callback, revision: callback.revision + 1 };
await click(button('Assign · awaiting acceptance'));
assert.match(document.body.textContent, /This callback changed/);
assert.match(card().textContent, /Accepted by bob/);
// A detail started before sign-out must not restore private text under the next credential.
shouldHoldDetail = true;
await click(cardButton('View call'));
assert.ok(pendingDetail);
await click(button('Sign out'));
await login('alice');
await act(async () => { pendingDetail(Response.json({ ...callback, transcript: [{ speaker: 'caller', text: 'STALE PRIVATE TRANSCRIPT' }] })); await tick(); });
assert.doesNotMatch(document.body.textContent, /STALE PRIVATE TRANSCRIPT/);
// A search started before a filter change must never replace the newer view.
shouldHoldSearch = true;
await click(button('Refresh'));
assert.ok(heldSearch);
await changeInput('#callback-search', 'missing');
await act(async () => { await new Promise((resolve) => setTimeout(resolve, 240)); });
assert.match(document.body.textContent, /No matching callbacks/);
await act(async () => { heldSearch(Response.json({ tickets: [callback], total: 1, page: 1, page_size: 25, pages: 1, has_previous: false, has_next: false })); await tick(); });
assert.match(document.body.textContent, /No matching callbacks/);
assert.equal(document.querySelectorAll('.staff-ticket').length, 0);
// When polling removes the selected last page, fetch the remaining page instead of getting stuck.
await click(button('Clear search and filters'));
await click(button('Next'));
assert.match(document.body.textContent, /Page 2 of 11/);
unfilteredTotal = 1;
await poll();
await act(async () => { await tick(); });
assert.match(document.body.textContent, /Page 1 of 1/);
assert.equal(document.querySelectorAll('.staff-ticket').length, 1);
// A newer poll wins even when an older poll completes afterward.
const staleCallback = structuredClone(callback);
shouldHoldSearch = true;
await poll();
callback = { ...callback, reason: 'Synthetic newest poll' };
await poll();
await act(async () => { heldSearch(Response.json({ tickets: [staleCallback], total: 1, page: 1, page_size: 25, pages: 1, has_previous: false, has_next: false })); await tick(); });
assert.equal(document.querySelector('.staff-reason').textContent, 'Synthetic newest poll');
assert.ok(calls.every(([, init]) => init.cache === 'no-store'));
await act(async () => root.unmount());
assert.equal(pollers.size, 0);
globalThis.setInterval = originalSetInterval;
globalThis.clearInterval = originalClearInterval;
console.log('PASS: mounted callback UI — private POST paging, filter reset, deliberate handover/acceptance, polling/page recovery, stale handover conflicts, signout isolation and stale search rejection.');
