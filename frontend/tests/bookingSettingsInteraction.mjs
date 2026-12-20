/** Real React/DOM exercise, no servers/providers. Pass a disposable happy-dom installation's package.json. */
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { resolve } from 'node:path';
import React, { act } from 'react';
import { bookingSettingsUi } from './bookingSettingsUiLoader.mjs';

if (!process.argv[2]) throw new Error('Install happy-dom@20.8.4 in a disposable prefix and pass its package.json path.');
const { Window } = createRequire(resolve(process.argv[2]))('happy-dom');
const browser = new Window({ url: 'http://synthetic.invalid' });
for (const key of ['window', 'document', 'navigator', 'HTMLElement', 'HTMLInputElement', 'HTMLSelectElement', 'Event', 'MouseEvent']) {
  Object.defineProperty(globalThis, key, { value: key === 'window' ? browser : browser[key], configurable: true });
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
const { createRoot } = await import('react-dom/client');
const { BookingSettings } = bookingSettingsUi();
const container = document.createElement('div');
document.body.append(container);
const root = createRoot(container);
const provider = { id: 'SYNTH-01', name: 'Synthetic Provider', service: 'Haircuts', locations: ['Synthetic Studio'] };
const policy = { timezone: 'UTC', duration_minutes: 30, buffer_before_minutes: 0, buffer_after_minutes: 0,
  weekly_windows: [{ day: 'mon', start: '09:00', end: '17:00', location: provider.locations[0] }], exceptions: [] };
let current = { provider, revision: 0, policy, runtime_timezone: 'UTC', timezone_matches: true,
  updated_by: null, updated_at: null, history: [] };
let source = { kind: 'local', source: 'sqlite', timezone: 'UTC', providers: [provider, { ...provider, id: 'SYNTH-02', name: 'Synthetic Two' }] };
let failNextSave = false, forbidden = false, delayed = null;
const writes = [];
const originalFetch = globalThis.fetch;
globalThis.fetch = async (url, init) => {
  assert.equal(init.headers.Authorization, 'Bearer synthetic-admin-token');
  assert.equal(init.cache, 'no-store');
  assert.doesNotMatch(url, /synthetic-admin-token/);
  if (delayed) return delayed;
  if (forbidden) return Response.json({ detail: 'Private body must not leak' }, { status: 403 });
  if (url === '/api/staff/booking-settings') return Response.json(source);
  if (init.method === 'GET') return Response.json(current);
  if (failNextSave) { failNextSave = false; throw new Error('Synthetic disconnect'); }
  const body = JSON.parse(init.body);
  writes.push(body);
  if (body.base_revision !== current.revision) return Response.json({ detail: 'Conflict' }, { status: 409 });
  current = { ...current, revision: current.revision + 1, policy: body.policy,
    updated_by: 'synthetic-admin', updated_at: '2030-01-01T00:00:00+00:00' };
  return Response.json(current);
};
function button(text) {
  const found = [...container.querySelectorAll('button')].find((item) => item.textContent === text);
  assert.ok(found, `Button missing: ${text}`);
  return found;
}
function field(label) {
  const found = [...container.querySelectorAll('label')].find((item) => [...item.childNodes].filter((node) => node.nodeType === 3).map((node) => node.textContent).join('') === label);
  assert.ok(found, `Field label missing: ${label}`);
  return found.querySelector('input,select');
}
async function enter(label, value) {
  const input = field(label);
  await act(async () => {
    const prototype = input.tagName === 'SELECT' ? browser.HTMLSelectElement.prototype : browser.HTMLInputElement.prototype;
    Object.getOwnPropertyDescriptor(prototype, 'value').set.call(input, value);
    input.dispatchEvent(new browser.Event(input.tagName === 'SELECT' ? 'change' : 'input', { bubbles: true }));
  });
}
async function click(text) { await act(async () => { button(text).click(); }); }
async function submit(text) {
  await act(async () => { button(text).closest('form').dispatchEvent(new browser.Event('submit', { bubbles: true, cancelable: true })); });
}
async function signIn() { await enter('Admin credential', 'synthetic-admin-token'); await submit('Load booking settings'); }
try {
  await act(async () => { root.render(React.createElement(BookingSettings)); });
  await signIn();
  assert.equal(field('Provider').value, 'SYNTH-01');
  assert.equal(field('Service duration (minutes)').value, '30');
  assert.equal(container.querySelector('input[type=password]'), null);
  await enter('Service duration (minutes)', '45');
  await click('Add date exception');
  await enter('Exception 1 date', '2030-01-07');
  await submit('Save booking settings');
  assert.equal(current.revision, 1);
  assert.equal(current.policy.duration_minutes, 45);
  assert.deepEqual(current.policy.exceptions, [{ kind: 'closed', date: '2030-01-07' }]);
  assert.match(container.textContent, /saved as revision 1/);
  await enter('Service duration (minutes)', '60');
  current = { ...current, revision: 2, policy: { ...current.policy, duration_minutes: 20 } };
  await submit('Save booking settings');
  assert.equal(button('Save booking settings').disabled, true);
  assert.equal(field('Service duration (minutes)').value, '60');
  await click('Load latest revision');
  assert.match(container.textContent, /source is now revision 2/);
  assert.equal(field('Service duration (minutes)').value, '60');
  await click('Keep draft for review');
  assert.equal(button('Save booking settings').disabled, false);
  await submit('Save booking settings');
  assert.equal(writes.at(-1).base_revision, 2);
  assert.equal(current.revision, 3);
  assert.equal(current.policy.duration_minutes, 60);
  await enter('Before buffer (minutes)', '10');
  failNextSave = true;
  await submit('Save booking settings');
  assert.match(container.textContent, /could not be confirmed/);
  assert.equal(button('Save booking settings').disabled, true);
  await click('Load latest revision');
  await click('Use latest values');
  assert.equal(field('Before buffer (minutes)').value, '0');
  assert.equal(button('Save booking settings').disabled, true);
  await enter('After buffer (minutes)', '5');
  browser.confirm = () => false;
  await enter('Provider', 'SYNTH-02');
  assert.equal(field('Provider').value, 'SYNTH-01');
  assert.equal(field('After buffer (minutes)').value, '5');
  browser.confirm = () => true;
  await click('Sign out of booking settings');
  assert.equal(field('Admin credential').value, '');
  assert.equal(container.querySelectorAll('input[type=number]').length, 0);
  assert.equal(browser.localStorage.length, 0);
  assert.equal(browser.sessionStorage.length, 0);
  forbidden = true;
  await signIn();
  assert.match(container.textContent, /active personal admin identity/);
  assert.doesNotMatch(container.textContent, /Private body/);
  assert.equal(field('Admin credential').value, '');
  forbidden = false;
  source = { kind: 'unsupported', source: 'fhir', message: 'Manage schedules in the authoritative EHR.' };
  await signIn();
  assert.match(container.textContent, /Schedules are managed in your EHR/);
  assert.equal(container.querySelector('input[type=number]'), null);
  await click('Sign out of booking settings');
  let resolveLate;
  delayed = new Promise((resolve) => { resolveLate = resolve; });
  await enter('Admin credential', 'synthetic-admin-token');
  await submit('Load booking settings');
  await click('Sign out of booking settings');
  await act(async () => { resolveLate(Response.json(source)); });
  assert.equal(field('Admin credential').value, '');
  assert.equal(container.querySelector('input[type=number]'), null);
  console.log('BookingSettings DOM exercise passed: sign-in, duration/exception save, stale and uncertain-save recovery, dirty provider-switch refusal, auth refusal, FHIR readonly, sign-out and late-response isolation.');
} finally {
  await act(async () => { root.unmount(); });
  globalThis.fetch = originalFetch;
  await browser.happyDOM.close();
}
