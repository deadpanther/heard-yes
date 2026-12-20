import assert from "node:assert/strict";
import { test } from "node:test";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { uiFor } from "./uiLoader.mjs";
import { searchRequests } from "../src/lib/requestSearch.ts";
import { stylesheetHrefs } from "../scripts/uiStyles.mjs";

for (const profile of ["clinic", "salon", "restaurant", "bar", "school", "university"]) {
  test(`${profile} caller stays focused and staff navigation identifies the current page`, () => {
    const load = uiFor(profile);
    for (const [name, page] of [["ChatWindow", "front-desk"], ["StaffQueue", "callbacks"], ["WorkflowWorkbench", "workbench"]]) {
      const View = load(name)[name];
      const html = renderToStaticMarkup(React.createElement(View));
      if (name === "ChatWindow") {
        assert.doesNotMatch(html, /aria-label="Workspace navigation"|href="\/staff"|href="\/workbench"/);
      } else assert.match(html, /aria-label="Workspace navigation"/);
      const current = html.match(/<a\b[^>]*aria-current="page"[^>]*>/g) ?? [];
      assert.equal(current.length, 1);
      assert.ok(current[0].includes(`href="${page === "front-desk" ? "/" : page === "callbacks" ? "/staff" : "/workbench"}"`));
      if (name === "ChatWindow" && profile !== "clinic") assert.doesNotMatch(html, /Your care|Let’s take care of you/);
    }
  });
}

test("starting actions remain disabled until the caller can send a message", () => {
  const { ChatStarters } = uiFor("restaurant")("ChatStarters");
  const html = renderToStaticMarkup(React.createElement(ChatStarters, { disabled: true, onSelect: () => {} }));
  assert.equal((html.match(/disabled=""/g) ?? []).length, 4);
  assert.match(html, /Plan a visit/);
  assert.doesNotMatch(html, /Book a table|Guaranteed seating/);
});

test("staff navigation clears the page credential before leaving, without clearing it on its active tab", () => {
  const { WorkspaceShell } = uiFor("school")("WorkspaceShell");
  let cleared = 0;
  const tree = WorkspaceShell({ page: "callbacks", children: null, onSignOut: () => { cleared += 1; } });
  tree.props.onNavigate({}, "workbench");
  assert.equal(cleared, 1);
  tree.props.onNavigate({}, "callbacks");
  assert.equal(cleared, 1);
  const html = renderToStaticMarkup(tree);
  assert.match(html, /Switching workspaces clears this page/);
});

test("render samples follow stylesheet link order even when chunk hashes sort differently", () => {
  assert.deepEqual(stylesheetHrefs('<link href="/_next/static/z.css" rel="stylesheet"><link rel="preload" href="/_next/static/a.css"><link rel="stylesheet" href="/_next/static/b.css">'),
    ["/_next/static/z.css", "/_next/static/b.css"]);
});

test("loaded-request search matches public references and titles without searching clinical payloads", () => {
  const tasks = [
    { id: "TSK-17", title: "Campus tour", patient_id: "VISITOR-1", payload: { draft: "private-clinical-text" } },
    { id: "TSK-18", title: "Host appointment", patient_id: null, payload: {} },
  ];
  assert.deepEqual(searchRequests(tasks, "  CAMPUS "), [tasks[0]]);
  assert.deepEqual(searchRequests(tasks, "tsk-18"), [tasks[1]]);
  assert.deepEqual(searchRequests(tasks, "visitor-1"), [tasks[0]]);
  assert.deepEqual(searchRequests(tasks, "private-clinical-text"), []);
  assert.deepEqual(searchRequests(tasks, ""), tasks);
  assert.equal(tasks.length, 2);
});
