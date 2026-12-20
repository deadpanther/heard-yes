import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { test } from "node:test";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import ts from "typescript";
import * as api from "../src/lib/teamAdminApi.ts";

// Render the shipped component with real React; styles are tested by the build.
const require = createRequire(import.meta.url);
const source = readFileSync(new URL("../src/components/TeamAdministration.tsx", import.meta.url), "utf8");
const output = ts.transpileModule(source, { compilerOptions: { jsx: ts.JsxEmit.ReactJSX, module: ts.ModuleKind.CommonJS } }).outputText;
const componentModule = { exports: {} };
new Function("require", "module", "exports", output)((id) => id === "@/lib/teamAdminApi" ? api : id.endsWith(".css") ? {} : require(id), componentModule, componentModule.exports);
const { TeamAdministration, TeamMembers, TeamEnrollmentForm, TeamConfirmationContent, TeamIssuedCredential } = componentModule.exports;
const stamp = "2026-11-13T12:00:00Z";
const member = (changes = {}) => ({ id: "owner", role: "admin", active: true, auth_method: "local_token", revision: 1, created_at: stamp, ...changes });
function nodes(tree, type) {
  if (Array.isArray(tree)) return tree.flatMap((child) => nodes(child, type));
  if (!React.isValidElement(tree)) return [];
  return [...(tree.type === type ? [tree] : []), ...nodes(tree.props.children, type)];
}
const render = (component, props) => renderToStaticMarkup(React.createElement(component, props));

test("standalone team panel starts signed out with masked credentials and no invented workspace header value", () => {
  const html = render(TeamAdministration);
  assert.match(html, /Sign in to manage your team/);
  assert.match(html, /type="password"/); assert.match(html, /autoComplete="off"/);
  assert.doesNotMatch(html, /Staff access|staff_\w+|Workspace navigation|href=/);
  assert.doesNotMatch(source, /localStorage|sessionStorage|document\.cookie|console\.|WorkspaceHeader/);
});

test("the list disables last-admin revocation and OIDC rotation and passes exact targets to confirmations", () => {
  const owner = member(), sso = member({ id: "sso", role: "operator", auth_method: "oidc" }), revoked = member({ id: "revoked", active: false });
  const view = { actor_id: "owner", members: [owner, sso, revoked] }, actions = [];
  const tree = TeamMembers({ view, blocked: false, onAction: (...args) => actions.push(args) });
  const buttons = nodes(tree, "button");
  const action = (label) => buttons.find((item) => item.props["aria-label"] === label);
  assert.equal(action("Revoke access for owner").props.disabled, true);
  assert.equal(action("Rotate credential for sso").props.disabled, true);
  assert.equal(action("Revoke access for revoked").props.disabled, true);
  action("Revoke access for sso").props.onClick();
  action("Rotate credential for owner").props.onClick();
  assert.deepEqual(actions, [["revoke", sso], ["rotate", owner]]);
  assert.match(render(TeamMembers, { view, blocked: false, onAction: () => {} }), /Last active admin|Organization sign-in/);
  assert.ok(nodes(TeamMembers({ view, blocked: true, onAction: () => {} }), "button").every((button) => button.props.disabled));
});

test("enrollment uses only server-supplied existing roles and never submits a new credential", () => {
  const draft = { staff_id: "alex-desk", role: "operator" }, changes = [];
  let submitted = 0;
  const props = { draft, roles: ["operator", "admin"], blocked: false, onChange: (value) => changes.push(value), onSubmit: () => submitted++ };
  const tree = TeamEnrollmentForm(props);
  assert.deepEqual(nodes(tree, "option").map((item) => item.props.value), ["operator", "admin"]);
  nodes(tree, "select")[0].props.onChange({ target: { value: "admin" } });
  nodes(tree, "input")[0].props.onChange({ target: { value: "blair" } });
  tree.props.onSubmit();
  assert.deepEqual(changes, [{ ...draft, role: "admin" }, { ...draft, staff_id: "blair" }]);
  assert.equal(submitted, 1);
  const html = render(TeamEnrollmentForm, { ...props, blocked: true });
  assert.equal((html.match(/disabled=""/g) ?? []).length, 3);
  assert.doesNotMatch(html, /type="email"|name="token"|Invite by email/);
});

test("revocation and rotation have explicit confirmations, self-access warnings and pending controls", () => {
  for (const kind of ["revoke", "rotate"]) {
    let confirmed = 0, cancelled = 0;
    const props = { confirmation: { kind, member: member() }, self: true, busy: false, confirm: () => confirmed++, close: () => cancelled++ };
    const tree = TeamConfirmationContent(props), buttons = nodes(tree, "button");
    assert.equal(confirmed, 0); buttons[1].props.onClick(); buttons[0].props.onClick();
    assert.equal(confirmed, 1); assert.equal(cancelled, 1);
    assert.match(render(TeamConfirmationContent, props), /This is your/);
    assert.ok(nodes(TeamConfirmationContent({ ...props, busy: true }), "button").every((button) => button.props.disabled));
  }
  assert.match(render(TeamConfirmationContent, { confirmation: { kind: "enroll", enrollment: { staff_id: "second-admin", role: "admin" } },
    self: false, busy: false, confirm: () => {}, close: () => {} }), /Administrators can enroll and revoke staff/);
});

test("issued credential controls mask by default, reveal only on request and explicitly discard", () => {
  let revealed = 0, dismissed = 0;
  const props = { issued: { staffId: "alex", token: "synthetic-once" }, revealed: false, reveal: () => revealed++, dismiss: () => dismissed++ };
  const tree = TeamIssuedCredential(props);
  assert.equal(nodes(tree, "input")[0].props.type, "password");
  assert.equal(nodes(tree, "input")[0].props.readOnly, true);
  assert.equal(nodes(tree, "input")[0].props.autoComplete, "off");
  assert.equal(nodes(TeamIssuedCredential({ ...props, revealed: true }), "input")[0].props.type, "text");
  const buttons = nodes(tree, "button"); buttons[0].props.onClick(); buttons[1].props.onClick();
  assert.equal(revealed, 1); assert.equal(dismissed, 1);
  assert.match(render(TeamIssuedCredential, props), /cannot retrieve it after dismissal/);
});
