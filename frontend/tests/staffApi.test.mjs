import assert from "node:assert/strict";
import { afterEach, mock, test } from "node:test";
import {
  getTicket,
  listTickets,
  parseTicket,
  resolveTicket,
  StaffApiError,
} from "../src/lib/staffApi.ts";

afterEach(() => mock.restoreAll());
const ticket = {
  ticket_id: "ESC-0001",
  status: "open",
  urgency: "urgent",
  callback_eta: "within 1 hour",
  reason: "Out of medication",
  caller: { first_name: "Maria", nested: { x: 1 } },
  verified_patient_id: null,
  requested_action: null,
  created_at: "2026-11-05T10:00:00",
  resolved_at: null,
  revision: 1,
};
const respond = (body, options) =>
  mock.method(globalThis, "fetch", async () => Response.json(body, options));

test("parses tickets and drops non-string caller fields", () => {
  assert.deepEqual(parseTicket(ticket).caller, { first_name: "Maria" });
  assert.throws(
    () => parseTicket({ ...ticket, urgency: "panic" }),
    StaffApiError,
  );
});

test("sends the token as a bearer header, never in the URL", async () => {
  const fetch = respond({ tickets: [ticket] });
  const list = await listTickets("secret-token", "open");
  assert.equal(list[0].ticket_id, "ESC-0001");
  const [url, init] = fetch.mock.calls[0].arguments;
  assert.equal(url, "/api/staff/tickets?status=open");
  assert.equal(init.headers.Authorization, "Bearer secret-token");
  assert.ok(!url.includes("secret-token"));
});

test("maps auth, disabled and missing-ticket responses", async () => {
  respond({}, { status: 401 });
  await assert.rejects(listTickets("t", "open"), { kind: "unauthorized" });
  mock.restoreAll();
  respond({}, { status: 404 });
  await assert.rejects(listTickets("t", "all"), { kind: "disabled" });
  await assert.rejects(resolveTicket("t", "ESC-0009", 1), { kind: "not_found" });
});

test("keeps only well-formed transcript lines", async () => {
  respond({
    ...ticket,
    session_id: "s1",
    transcript: [{ speaker: "caller", text: "Hi" }, { speaker: 1 }],
  });
  const detail = await getTicket("t", "ESC-0001");
  assert.deepEqual(detail.transcript, [{ speaker: "caller", text: "Hi" }]);
});

test("private full-history search uses a JSON body, exact metadata and no-store", async () => {
  const { searchTickets } = await import('../src/lib/staffApi.ts');
  const fetch = respond({ tickets: [ticket], total: 201, pages: 9, page: 9, page_size: 25, has_previous: true, has_next: false });
  const filters = { status: 'open', query: 'María (415) 555-0142', urgency: 'priority', ownership: 'unacknowledged', page: 9, page_size: 25 };
  const found = await searchTickets('staff-secret', filters);
  assert.equal(found.total, 201);
  const [url, init] = fetch.mock.calls[0].arguments;
  assert.equal(url, '/api/staff/tickets/search');
  assert.equal(init.method, 'POST');
  assert.equal(init.cache, 'no-store');
  assert.equal(init.headers.Authorization, 'Bearer staff-secret');
  assert.equal(init.headers['Content-Type'], 'application/json');
  assert.deepEqual(JSON.parse(init.body), filters);
  assert.ok(!url.includes('María') && !url.includes('415') && !url.includes('staff-secret'));
});

test("rejects malformed pagination and revisions at the typed boundary", async () => {
  const { parseSearchResult } = await import('../src/lib/staffApi.ts');
  const valid = { tickets: [ticket], total: 1, pages: 1, page: 1, page_size: 25, has_previous: false, has_next: false };
  assert.equal(parseSearchResult(valid).tickets.length, 1);
  for (const invalid of [{ total: -1 }, { pages: 2 }, { page: 0 }, { page_size: 101 }, { tickets: [] }, { has_next: true }])
    assert.throws(() => parseSearchResult({ ...valid, ...invalid }), StaffApiError);
  for (const revision of [undefined, null, 0, -1, 1.5, '1']) assert.throws(() => parseTicket({ ...ticket, revision }), StaffApiError);
});

test("handover and acceptance send explicit revisions without client authority", async () => {
  const { handoverTicket, acknowledgeTicket } = await import('../src/lib/staffApi.ts');
  const fetch = respond({ ...ticket, revision: 3, assigned_to: 'bob', acknowledged_by: null, acknowledged_at: null });
  const found = await handoverTicket('secret', 'ESC-0001', { revision: 2, assignee_id: 'bob', reason: 'Next shift' });
  assert.equal(found.acknowledged_by, null);
  assert.equal(found.assigned_to, 'bob');
  assert.deepEqual(JSON.parse(fetch.mock.calls[0].arguments[1].body), { revision: 2, assignee_id: 'bob', reason: 'Next shift' });
  await acknowledgeTicket('bob-secret', 'ESC-0001', 3);
  assert.deepEqual(JSON.parse(fetch.mock.calls[1].arguments[1].body), { revision: 3 });
  await resolveTicket('bob-secret', 'ESC-0001', 4);
  assert.deepEqual(JSON.parse(fetch.mock.calls[2].arguments[1].body), { revision: 4 });
});

test("maps stale ownership and invalid assignees without displaying provider bodies", async () => {
  const { handoverTicket, searchTickets } = await import('../src/lib/staffApi.ts');
  respond({ detail: 'private server details' }, { status: 409 });
  await assert.rejects(handoverTicket('t', 'ESC-0001', { revision: 1, assignee_id: 'bob', reason: 'Shift' }), (error) => {
    assert.equal(error.kind, 'conflict');
    assert.ok(!error.message.includes('private server'));
    return true;
  });
  mock.restoreAll();
  respond({}, { status: 422 });
  await assert.rejects(handoverTicket('t', 'ESC-0001', { revision: 1, assignee_id: 'revoked', reason: 'Shift' }), { kind: 'invalid' });
  mock.restoreAll();
  respond({}, { status: 404 });
  await assert.rejects(searchTickets('t', {}), { kind: 'disabled' });
});

test("safe roster parsing discards credential-management fields", async () => {
  const { getRoster } = await import('../src/lib/staffApi.ts');
  respond({ actor: { id: 'alice', role: 'operator', personal: true, token: 'secret' },
    members: [{ id: 'bob', role: 'nurse', token_hash: 'hidden' }] });
  assert.deepEqual(await getRoster('t'), { actor: { id: 'alice', role: 'operator', personal: true }, members: [{ id: 'bob', role: 'nurse' }] });
});

test("refuses a search response for a different page than requested", async () => {
  const { searchTickets } = await import('../src/lib/staffApi.ts');
  respond({ tickets: [ticket], total: 26, page: 2, page_size: 25, pages: 2, has_previous: true, has_next: false });
  await assert.rejects(searchTickets('t', { status: 'open', query: '', urgency: 'all', ownership: 'all', page: 1, page_size: 25 }), StaffApiError);
});
