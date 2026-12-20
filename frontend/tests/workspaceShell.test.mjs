import assert from 'node:assert/strict';
import { test } from 'node:test';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { uiFor } from './uiLoader.mjs';

test('setup guidance gives first-time owners real destinations without claiming completion', () => {
  const { GettingStarted } = uiFor('clinic')('GettingStarted');
  const html = renderToStaticMarkup(React.createElement(GettingStarted));
  for (const href of ['/admin', '/booking', '/team', '/client', '/overview', '#access']) assert.ok(html.includes(`href="${href}"`));
  assert.match(html, /There is no default admin password or public sign-up/);
  assert.match(html, /add-user --id owner-admin --role admin/);
  assert.doesNotMatch(html, /Setup complete|100%|role="progressbar"|type="password"/);
});

test('the shared shell preserves a page navigation veto for dirty drafts', () => {
  const { WorkspaceShell } = uiFor('clinic')('WorkspaceShell');
  let prompted = 0, signedOut = 0;
  const event = { defaultPrevented: false, preventDefault() { this.defaultPrevented = true; } };
  const tree = WorkspaceShell({ page: 'admin', children: null,
    onSignOut() { signedOut++; }, onNavigate(next) { prompted++; next.preventDefault(); } });
  tree.props.onNavigate(event, 'admin');
  assert.equal(prompted, 0);
  tree.props.onNavigate(event, 'team');
  assert.equal(prompted, 1); assert.equal(event.defaultPrevented, true); assert.equal(signedOut, 0);
});

test('operators keep daily work in view and personal admins receive management navigation', () => {
  const { WorkspaceShell } = uiFor('salon')('WorkspaceShell');
  const render = (props) => renderToStaticMarkup(React.createElement(WorkspaceShell, { page: 'overview', ...props }, null));
  const operator = render({ onSignOut() {}, admin: false });
  assert.match(operator, /href="\/staff"/); assert.match(operator, /href="\/workbench"/);
  assert.doesNotMatch(operator, /href="\/team"|href="\/booking"/);
  assert.match(render({ onSignOut() {}, admin: true }), /href="\/team"/);
  assert.match(render({}), /href="\/getting-started"/);
});
