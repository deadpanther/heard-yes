import assert from "node:assert/strict";
import { afterEach, mock, test } from "node:test";
import {
  TeamAdminError, applyMemberChange, enrollStaff, getTeam, memberControls, parseIssuedAccess,
  parseTeamMember, parseTeamView, revokeStaff, rotateStaffToken,
} from "../src/lib/teamAdminApi.ts";

afterEach(() => mock.restoreAll());
const stamp = "2026-11-13T12:00:00+00:00";
const member = (changes = {}) => ({ id: "owner", role: "admin", active: true, auth_method: "local_token", revision: 1, created_at: stamp, ...changes });
const fixture = (changes = {}) => ({ clinic_id: "synthetic-business", actor_id: "owner", allowed_roles: ["admin", "operator", "auditor", "clinician", "nurse"],
  members: [member()], history: [], history_limit: 50, ...changes });
const event = (changes = {}) => ({ id: 1, staff_id: "alex-desk", actor_id: "owner", action: "created", created_at: stamp, ...changes });
const issued = (changes = {}) => ({ member: member({ id: "alex-desk", role: "operator" }), event: event(), issued_token: "staff_" + "s".repeat(64), ...changes });

test("team parsing projects only declared safe membership and event fields", () => {
  const view = parseTeamView(fixture({ credentials: "private", members: [member({ token_hash: "private-hash", oidc_subject: "private-subject" })],
    history: [event({ token: "private-token", oidc_issuer: "https://private.example.test" })] }));
  assert.equal(view.members[0].role, "admin");
  assert.doesNotMatch(JSON.stringify(view), /private|oidc_|token_hash|credentials/);
  assert.equal(parseTeamMember(member({ role: "auditor", auth_method: "oidc", active: false })).active, false);
});

test("team parsing refuses malformed membership, authority, timestamps and revisions", () => {
  for (const data of [null, [], fixture({ members: null }), fixture({ history: {} }), fixture({ allowed_roles: ["caller"] }),
    fixture({ actor_id: "someone-else" }), fixture({ allowed_roles: ["admin", "admin"] }), fixture({ history_limit: 0 }),
    fixture({ members: [member(), member()] }), fixture({ members: [member({ active: false })] }),
    fixture({ members: [member({ role: "operator" })] })]) assert.throws(() => parseTeamView(data), TeamAdminError);
  for (const update of [{ role: "caller" }, { active: "true" }, { revision: "1" }, { revision: 1.1 }, { revision: -1 },
    { auth_method: "shared" }, { created_at: "not-time" }, { id: "" }]) assert.throws(() => parseTeamMember(member(update)), TeamAdminError);
});

test("issued-access parsing requires a local credential for the matching active member", () => {
  assert.equal(parseIssuedAccess(issued()).issued_token, "staff_" + "s".repeat(64));
  for (const update of [{ issued_token: undefined }, { issued_token: "server-detail-or-jwt" }, { event: event({ staff_id: "wrong-member" }) },
    { member: member({ id: "alex-desk", auth_method: "oidc" }) }, { member: member({ id: "alex-desk", active: false }) }]) {
    assert.throws(() => parseIssuedAccess(issued(update)), TeamAdminError);
  }
});

test("admin requests keep credentials in headers and target identifiers in bodies, with no retry", async () => {
  const synthetic = "synthetic-admin-memory-token";
  const responses = [fixture(), issued(), issued({ member: member({ id: "alex-desk", role: "operator", revision: 2 }), event: event({ action: "token_rotated" }) }),
    { member: member({ id: "alex-desk", role: "operator", active: false, revision: 3 }), event: event({ action: "revoked" }) }];
  const fetch = mock.method(globalThis, "fetch", async () => Response.json(responses.shift()));
  await getTeam(synthetic);
  await enrollStaff(synthetic, { staff_id: "alex-desk", role: "operator" });
  await rotateStaffToken(synthetic, { staff_id: "alex-desk", revision: 1 });
  await revokeStaff(synthetic, { staff_id: "alex-desk", revision: 2 });
  assert.equal(fetch.mock.callCount(), 4);
  for (const [index, call] of fetch.mock.calls.entries()) {
    const [url, options] = call.arguments;
    assert.equal(url, ["/api/staff/team", "/api/staff/team/members", "/api/staff/team/rotate-token", "/api/staff/team/revoke"][index]);
    assert.ok(!url.includes(synthetic) && !url.includes("alex-desk"));
    assert.equal(options.headers.Authorization, `Bearer ${synthetic}`);
    assert.equal(options.cache, "no-store"); assert.equal(options.redirect, "error"); assert.equal(options.credentials, "omit");
    assert.ok(options.signal instanceof AbortSignal);
    assert.equal(options.method, index ? "POST" : "GET");
    if (index) assert.ok(!options.body.includes(synthetic));
  }
  assert.deepEqual(JSON.parse(fetch.mock.calls[1].arguments[1].body), { staff_id: "alex-desk", role: "operator" });
  assert.deepEqual(JSON.parse(fetch.mock.calls[2].arguments[1].body), { staff_id: "alex-desk", revision: 1 });
});

test("mutation clients reject a mismatched target or a success without the requested state change", async () => {
  for (const [action, body, response] of [
    [enrollStaff, { staff_id: "other", role: "operator" }, issued()],
    [enrollStaff, { staff_id: "alex-desk", role: "admin" }, issued()],
    [rotateStaffToken, { staff_id: "alex-desk", revision: 1 }, issued()],
    [revokeStaff, { staff_id: "alex-desk", revision: 1 }, issued({ event: event({ action: "revoked" }) })],
  ]) {
    const fetch = mock.method(globalThis, "fetch", async () => Response.json(response));
    await assert.rejects(action("memory-token", body), TeamAdminError);
    fetch.mock.restore();
  }
});

test("safe errors do not echo server details, credentials or fetch exception messages", async () => {
  for (const [status, kind] of [[401, "unauthorized"], [403, "forbidden"], [404, "not_found"], [409, "conflict"],
    [422, "invalid"], [429, "rate_limited"], [500, "unavailable"], [503, "unavailable"]]) {
    const fetch = mock.method(globalThis, "fetch", async () => Response.json({ detail: "PRIVATE-CREDENTIAL" }, { status }));
    await assert.rejects(getTeam("private-token"), (error) => error instanceof TeamAdminError && error.kind === kind && !error.message.includes("PRIVATE"));
    assert.equal(fetch.mock.callCount(), 1); fetch.mock.restore();
  }
  const fetch = mock.method(globalThis, "fetch", async () => { throw new Error("PRIVATE-CREDENTIAL"); });
  await assert.rejects(getTeam("private-token"), (error) => error.kind === "unavailable" && !error.message.includes("PRIVATE"));
  fetch.mock.restore();
  mock.method(globalThis, "fetch", async () => new Response("invalid-json"));
  await assert.rejects(getTeam("private-token"), TeamAdminError);
});

test("controls protect the last admin, inactive staff, OIDC credentials and pending or uncertain state", () => {
  const admin = member(), another = member({ id: "second-admin" });
  assert.deepEqual(memberControls(admin, [admin], false), { lastAdmin: true, canRevoke: false, canRotate: true });
  assert.equal(memberControls(admin, [admin, another], false).canRevoke, true);
  assert.equal(memberControls(admin, [admin, member({ id: "revoked", active: false })], false).canRevoke, false);
  const oidc = member({ id: "sso", role: "operator", auth_method: "oidc" });
  assert.deepEqual(memberControls(oidc, [admin, oidc], false), { lastAdmin: false, canRevoke: true, canRotate: false });
  for (const current of [admin, oidc, member({ active: false })]) {
    assert.equal(memberControls(current, [admin, another], true).canRotate, false);
    assert.equal(memberControls(current, [admin, another], true).canRevoke, false);
  }
});

test("completed changes update the member and bounded safe history without retaining issued credentials", () => {
  const before = parseTeamView(fixture({ history_limit: 1, history: [event({ id: 1 })] }));
  const after = applyMemberChange(before, parseIssuedAccess(issued({ event: event({ id: 2 }) })));
  assert.equal(before.members.length, 1); assert.equal(after.members.length, 2);
  assert.deepEqual(after.history.map((item) => item.id), [2]);
  assert.doesNotMatch(JSON.stringify(after), /issued_token|staff_sssss/);
  const revoked = { member: member({ id: "alex-desk", role: "operator", active: false, revision: 2 }), event: event({ id: 3, action: "revoked" }) };
  assert.equal(applyMemberChange(after, revoked).members.find((item) => item.id === "alex-desk").active, false);
});
