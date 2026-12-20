import assert from "node:assert/strict";
import { test } from "node:test";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { parseTicket } from "../src/lib/staffApi.ts";
import { uiFor } from "./uiLoader.mjs";

const ticket = (id, changes = {}) => parseTicket({
  ticket_id: id, status: "open", urgency: "routine", reason: "Billing question",
  caller: { first_name: "Maria", last_name: "González", phone: "(415) 555-0142" },
  created_at: "2026-11-13T09:00:00", revision: 1, ...changes,
});
test("filter controls label search scope, announce results and offer clear recovery", () => {
  const { CallbackFilters } = uiFor("clinic")("CallbackFilters");
  const html = renderToStaticMarkup(React.createElement(CallbackFilters, {
    value: { query: "Maria", urgency: "priority", ownership: "unacknowledged" },
    onChange: () => {}, first: 0, last: 0, total: 4,
  }));
  assert.match(html, /Search callbacks/);
  assert.match(html, /Awaiting ownership/);
  assert.match(html, /Urgent or emergency/);
  assert.match(html, /role="status">Showing 0–0 of 4 matching callbacks/);
  assert.match(html, /full saved history and unsaved requests in this worker/);
  assert.match(html, /Clear search and filters/);
});

test("filter changes reset a later page while retaining the other filters", async () => {
  const { changeCallbackView, DEFAULT_CALLBACK_VIEW } = await import('../src/lib/staffQueue.ts');
  const later = { ...DEFAULT_CALLBACK_VIEW, page: 8, query: 'González', status: 'all' };
  for (const change of [{ query: '4155550142' }, { urgency: 'priority' }, { ownership: 'assigned' }, { status: 'resolved' }]) {
    const next = changeCallbackView(later, change);
    assert.equal(next.page, 1);
    assert.deepEqual(next, { ...later, ...change, page: 1 });
  }
});

test("overlapping polls and query/token/signout changes discard stale list, detail and mutation results", async () => {
  const { CallbackRequestGate } = await import('../src/lib/staffQueue.ts');
  const gate = new CallbackRequestGate();
  const slowPoll = gate.start('list');
  const newerPoll = gate.start('list');
  assert.equal(slowPoll(), false);
  assert.equal(newerPoll(), true);
  for (const transition of ['query', 'token', 'signout', 'page', 'status']) {
    const list = gate.start('list'), detail = gate.start('detail'), action = gate.start('action');
    gate.invalidate();
    const next = gate.start('list');
    assert.equal(list(), false, transition);
    assert.equal(detail(), false, transition);
    assert.equal(action(), false, transition);
    assert.equal(next(), true, transition);
  }
});

const roster = (id, role = 'operator', personal = true) => ({ actor: { id, role, personal }, members: [
  { id: 'alice', role: 'operator' }, { id: 'bob', role: 'nurse' }, { id: 'owner', role: 'admin' },
] });

test("ownership controls distinguish assignment from acceptance and prevent silent theft", async () => {
  const { callbackPermissions } = await import('../src/lib/staffQueue.ts');
  const assigned = ticket('ESC-0050', { assigned_to: 'bob', assigned_by: 'alice', assigned_at: '2026-11-13' });
  assert.deepEqual(callbackPermissions(assigned, roster('alice')), { accept: false, handover: false, resolve: false });
  assert.deepEqual(callbackPermissions(assigned, roster('bob', 'nurse')), { accept: true, handover: false, resolve: true });
  assert.deepEqual(callbackPermissions(assigned, roster('owner', 'admin')), { accept: false, handover: true, resolve: true });
  const accepted = { ...assigned, acknowledged_by: 'bob', acknowledged_at: '2026-11-13' };
  assert.deepEqual(callbackPermissions(accepted, roster('bob', 'nurse')), { accept: false, handover: true, resolve: true });
  assert.equal(callbackPermissions(accepted, roster('legacy-operator', 'operator', false)).handover, false);
  const { TicketCard } = uiFor('clinic')('StaffQueue');
  const render = (team) => renderToStaticMarkup(React.createElement(TicketCard, { ticket: assigned, detail: null, roster: team,
    busy: false, onToggle: () => {}, onAction: () => {} }));
  const others = render(roster('alice'));
  assert.match(others, /Assigned to <strong>bob<\/strong>.*Awaiting acceptance/);
  assert.doesNotMatch(others, /Accepted by|Accept handover|Acknowledge ownership|Mark resolved/);
  assert.match(render(roster('bob')), /Accept handover/);
  assert.match(render(roster('owner', 'admin')), /Hand over/);
});

test("handover form labels a deliberate unaccepted assignment and requires a reason", () => {
  const { CallbackHandoverForm } = uiFor('clinic')('StaffQueue');
  const html = renderToStaticMarkup(React.createElement(CallbackHandoverForm, {
    ticket: ticket('ESC-0020', { acknowledged_by: 'alice', acknowledged_at: '2026-11-13' }),
    members: roster('alice').members, busy: false, onSubmit: () => {}, onCancel: () => {},
  }));
  assert.match(html, /They must accept it themselves/);
  assert.match(html, /Handover reason/);
  assert.match(html, /textarea[^>]*required=""/);
  assert.match(html, /Assign · awaiting acceptance/);
  assert.doesNotMatch(html, /<option value="alice"/);
  assert.match(html, /<option value="bob"/);
  assert.match(html, /button type="submit"[^>]*disabled=""/);
});
