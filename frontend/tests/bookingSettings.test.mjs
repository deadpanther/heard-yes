import assert from 'node:assert/strict';
import { test } from 'node:test';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { bookingSettingsUi } from './bookingSettingsUiLoader.mjs';
import {
  BookingSettingsError, bookingEditor, bookingDirty, updateBookingEditor,
  getBookingCatalog, getBookingSettings, saveBookingSettings, parseBookingCatalog, parseBookingSettings,
} from '../src/lib/bookingSettingsApi.ts';

const provider = { id: 'SYNTH-01', name: 'Synthetic Provider', service: 'Haircuts', locations: ['Synthetic Studio'] };
const policy = {
  timezone: 'America/Los_Angeles', duration_minutes: 30, buffer_before_minutes: 10, buffer_after_minutes: 5,
  weekly_windows: [{ day: 'mon', start: '09:00', end: '17:00', location: provider.locations[0] }],
  exceptions: [
    { kind: 'closed', date: '2030-01-01' },
    { kind: 'hours', date: '2030-01-02', windows: [{ start: '10:00', end: '14:00', location: provider.locations[0] }] },
    { kind: 'time_off', date: '2030-01-02', start: '12:00', end: '13:00' },
  ],
};
const view = { provider, revision: 1, policy, runtime_timezone: policy.timezone, timezone_matches: true,
  updated_by: 'synthetic-admin', updated_at: '2026-11-13T19:00:00+00:00',
  history: [{ revision: 1, saved_by: 'synthetic-admin', saved_at: '2026-11-13T19:00:00+00:00' }] };
const catalog = { kind: 'local', source: 'sqlite', timezone: policy.timezone, providers: [provider] };

function stubFetch(t, handler) {
  const original = globalThis.fetch;
  globalThis.fetch = handler;
  t.after(() => { globalThis.fetch = original; });
}

test('typed booking boundary accepts local policies and read-only FHIR without inventing local defaults', () => {
  assert.deepEqual(parseBookingCatalog(catalog), catalog);
  assert.deepEqual(parseBookingSettings(view), view);
  const external = { kind: 'unsupported', source: 'fhir', message: 'Manage schedules in the EHR.' };
  assert.deepEqual(parseBookingCatalog(external), external);
  assert.throws(() => parseBookingCatalog({ kind: 'local', source: 'fhir', providers: [] }), BookingSettingsError);
});

test('malformed booking duration, interval, weekday, exception and audit shapes fail closed', () => {
  for (const edit of [
    { duration_minutes: 0 }, { duration_minutes: '30' }, { duration_minutes: 30.5 }, { buffer_after_minutes: 241 },
    { weekly_windows: [{ ...policy.weekly_windows[0], day: 'holiday' }] },
    { weekly_windows: [{ ...policy.weekly_windows[0], start: '09:00:10' }] },
    { weekly_windows: [{ ...policy.weekly_windows[0], end: '08:00' }] },
    { exceptions: [{ kind: 'hours', date: '2030-01-02', windows: [] }] },
    { exceptions: [{ kind: 'closed', date: '2030-02-30' }] },
    { exceptions: [{ kind: 'closed', date: '2030-1-02' }] },
    { exceptions: [{ kind: 'time_off', date: '2030-01-02', start: '13:00', end: '12:00' }] },
    { exceptions: [{ kind: 'unknown', date: '2030-01-02' }] },
  ]) assert.throws(() => parseBookingSettings({ ...view, policy: { ...policy, ...edit } }), BookingSettingsError);
  for (const edit of [{ revision: true }, { revision: -1 }, { history: null }, { timezone_matches: 'yes' }, { provider: null }]) {
    assert.throws(() => parseBookingSettings({ ...view, ...edit }), BookingSettingsError);
  }
});

test('booking requests use same-origin auth headers, revision body, no-store and no credential URLs', async (t) => {
  const calls = [];
  stubFetch(t, async (url, init) => { calls.push({ url, init }); return Response.json(calls.length === 1 ? catalog : view); });
  await getBookingCatalog('synthetic-secret');
  await getBookingSettings('synthetic-secret', 'SYNTH/01');
  const body = { base_revision: 0, policy };
  await saveBookingSettings('synthetic-secret', provider.id, body);
  assert.equal(calls[0].url, '/api/staff/booking-settings');
  assert.equal(calls[1].url, '/api/staff/booking-settings/SYNTH%2F01');
  for (const { url, init } of calls) {
    assert.doesNotMatch(url, /synthetic-secret/);
    assert.equal(init.headers.Authorization, 'Bearer synthetic-secret');
    assert.equal(init.cache, 'no-store');
    assert.ok(init.signal instanceof AbortSignal);
  }
  assert.equal(calls[2].init.method, 'POST');
  assert.deepEqual(JSON.parse(calls[2].init.body), body);
});

for (const [status, kind] of [[401, 'unauthorized'], [403, 'forbidden'], [404, 'missing'], [409, 'conflict'], [422, 'invalid'], [503, 'unavailable']]) {
  test(`booking HTTP ${status} produces readable ${kind} feedback without exposing a raw response`, async (t) => {
    stubFetch(t, async () => Response.json({ detail: 'private-patient-or-provider-response' }, { status }));
    await assert.rejects(saveBookingSettings('synthetic', provider.id, { base_revision: 1, policy }), (error) => {
      assert.equal(error.kind, kind);
      assert.doesNotMatch(error.message, /private-patient-or-provider-response/);
      return true;
    });
  });
}

test('FHIR booking refusal remains distinct from a revision conflict', async (t) => {
  stubFetch(t, async () => Response.json({ detail: 'Local booking settings are read-only for FHIR. Manage schedules in the authoritative EHR.' }, { status: 409 }));
  await assert.rejects(saveBookingSettings('synthetic', provider.id, { base_revision: 1, policy }), (error) => error.kind === 'unsupported');
});

test('unknown booking save outcome and malformed success require reload', async (t) => {
  stubFetch(t, async () => { throw new Error('network failed'); });
  await assert.rejects(saveBookingSettings('synthetic', provider.id, { base_revision: 1, policy }), /could not be confirmed.*Reload/);
  globalThis.fetch = async () => Response.json({ secret: 'private' });
  await assert.rejects(saveBookingSettings('synthetic', provider.id, { base_revision: 1, policy }), /Reload before saving/);
});

test('stale booking recovery preserves draft and base until an explicit recovery choice', () => {
  let editor = bookingEditor(view);
  const draft = { ...policy, duration_minutes: 45, exceptions: [{ kind: 'closed', date: '2030-02-01' }] };
  editor = updateBookingEditor(editor, { kind: 'change', draft });
  assert.equal(bookingDirty(editor), true);
  editor = updateBookingEditor(editor, { kind: 'require-reload' });
  assert.equal(editor.recovery.kind, 'reload-required');
  assert.deepEqual(editor.draft, draft);
  const latest = { ...view, revision: 2, policy: { ...policy, duration_minutes: 60 } };
  editor = updateBookingEditor(editor, { kind: 'loaded-latest', view: latest });
  assert.equal(editor.recovery.kind, 'compare');
  assert.equal(editor.view.revision, 1);
  assert.deepEqual(editor.draft, draft);
  const kept = updateBookingEditor(editor, { kind: 'keep-draft' });
  assert.equal(kept.view.revision, 2);
  assert.deepEqual(kept.draft, draft);
  assert.equal(kept.recovery.kind, 'current');
  assert.equal(bookingDirty(kept), true);
  const used = updateBookingEditor(editor, { kind: 'use-latest' });
  assert.deepEqual(used.draft, latest.policy);
  assert.equal(used.view.revision, 2);
  assert.equal(bookingDirty(used), false);
  const saved = updateBookingEditor(kept, { kind: 'saved', view: { ...latest, revision: 3, policy: draft } });
  assert.equal(saved.view.revision, 3);
  assert.equal(bookingDirty(saved), false);
});

test('clean booking reload adopts newest values; an uncertain save requires an explicit choice', () => {
  const initial = bookingEditor(view), latest = { ...view, revision: 2 };
  assert.equal(updateBookingEditor(initial, { kind: 'loaded-latest', view: latest }).view.revision, 2);
  const unknown = updateBookingEditor(initial, { kind: 'require-reload' });
  assert.equal(updateBookingEditor(unknown, { kind: 'loaded-latest', view: latest }).recovery.kind, 'compare');
});

test('booking entry renders credentials without exposing provider data before sign-in', () => {
  const { BookingSettings } = bookingSettingsUi();
  const html = renderToStaticMarkup(React.createElement(BookingSettings));
  assert.match(html, /type="password"/);
  assert.match(html, /autoComplete="off"/);
  assert.match(html, /personal admin/);
  assert.match(html, /page’s memory/);
  assert.doesNotMatch(html, /Synthetic Provider|Save booking settings/);
  assert.match(html, /Load booking settings/);
});

test('real booking form renders durations, locations, weekly windows and each exception type', () => {
  const { BookingPolicyForm } = bookingSettingsUi();
  const html = renderToStaticMarkup(React.createElement(BookingPolicyForm, { view, draft: policy, busy: false, change() {} }));
  for (const label of ['Service duration', 'Before buffer', 'After buffer', 'Window 1 day', 'Window 1 start', 'Window 1 end', 'Window 1 location',
    'Exception 1 date', 'Exception 1 type', 'Exception 2 window 1 start', 'Time off 3 start', 'Time off 3 end']) assert.ok(html.includes(label), label);
  assert.match(html, /Synthetic Studio/);
  assert.match(html, /One service/);
  assert.match(html, /America\/Los_Angeles/);
  assert.match(html, /replace the entire date/);
  assert.match(html, /Existing appointments keep their actual times/);
  const fields = html.match(/<(?:input|select)\b[^>]*id="([^"]+)"/g) ?? [];
  assert.ok(fields.length > 15);
  for (const field of fields) {
    const id = field.match(/id="([^"]+)"/)[1];
    assert.ok(html.includes(`for="${id}"`), `missing accessible label for ${id}`);
  }
});

test('booking form disables controls during a write and explicitly reviews changed timezones', () => {
  const { BookingPolicyForm } = bookingSettingsUi();
  const html = renderToStaticMarkup(React.createElement(BookingPolicyForm, {
    view: { ...view, runtime_timezone: 'UTC', timezone_matches: false }, draft: policy, busy: true, change() {},
  }));
  assert.match(html, /<fieldset disabled=""/);
  assert.match(html, /Scheduling is blocked/);
  assert.match(html, /Review using runtime timezone/);
});
