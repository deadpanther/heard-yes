// Optional real-browser lifecycle check. No server, external API, screenshot or real credential.
// Install playwright + esbuild in a disposable prefix, then pass its node_modules as argv[2].
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";
import { fileURLToPath } from "node:url";

const frontend = fileURLToPath(new URL("../", import.meta.url));
const load = createRequire(path.join(process.argv[2] || path.join(frontend, "node_modules"), "package.json"));
const { build } = load("esbuild"), { chromium } = load("playwright");
const bundled = await build({
  stdin: { contents: `import React from "react"; import {createRoot} from "react-dom/client";
    import {TeamAdministration} from ${JSON.stringify(path.join(frontend, "src/components/TeamAdministration.tsx"))};
    window.teamRef = React.createRef(); window.teamRoot = createRoot(document.getElementById("root"));
    window.sessionChanges = []; window.teamRoot.render(React.createElement(TeamAdministration,
      {ref:window.teamRef, onSessionChange:(value)=>window.sessionChanges.push(value)}));`,
    resolveDir: frontend, loader: "tsx" },
  bundle: true, write: false, platform: "browser", format: "iife", loader: { ".css": "empty" },
  tsconfig: path.join(frontend, "tsconfig.json"), define: { "process.env.NODE_ENV": '"production"' },
});
const browser = await chromium.launch({ headless: true });
try {
  const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
  const pageErrors = [];
  page.on("pageerror", () => pageErrors.push("Unexpected browser error"));
  await page.setContent('<!doctype html><html lang="en"><head><meta charset="utf-8"></head><body><div id="root"></div></body></html>');
  await page.addStyleTag({ content: readFileSync(path.join(frontend, "src/app/globals.css"), "utf8").replace('@import "tailwindcss";', "") });
  await page.addStyleTag({ content: readFileSync(path.join(frontend, "src/components/team-administration.css"), "utf8") });
  await page.evaluate(() => {
    for (const name of ["localStorage", "sessionStorage"]) Object.defineProperty(window, name, { get() { throw new Error("Persistent storage is forbidden"); } });
    const stamp = "2026-11-13T12:00:00Z";
    const member = (id, role, extra = {}) => ({ id, role, active: true, auth_method: "local_token", revision: 1, created_at: stamp, ...extra });
    const state = window.teamTest = {
      members: [member("owner", "admin"), member("sso", "operator", { auth_method: "oidc" }), member("former", "auditor", { active: false })],
      history: [], calls: [], actorId: "owner", nextEvent: 1, nextToken: 1, failNext: 0, deferNext: false, complete: null, ownerToken: "synthetic-admin",
    };
    const snapshot = () => ({ clinic_id: "synthetic-business", actor_id: state.actorId, allowed_roles: ["operator", "admin", "nurse", "clinician", "auditor"],
      members: state.members, history: state.history.slice(0, 50), history_limit: 50 });
    window.fetch = async (url, options) => {
      state.calls.push({ url, authorization: options.headers.Authorization, body: options.body });
      let response;
      if (state.failNext) { response = Response.json({ detail: "PRIVATE-SERVER-DETAIL" }, { status: state.failNext }); state.failNext = 0; }
      else if (url === "/api/staff/team") response = Response.json(snapshot());
      else {
        const body = JSON.parse(options.body);
        let target = state.members.find((item) => item.id === body.staff_id), issued_token, action;
        if (url.endsWith("/members")) { target = member(body.staff_id, body.role); state.members.push(target); action = "created"; }
        else { target.revision += 1; action = url.endsWith("/revoke") ? "revoked" : "token_rotated"; if (action === "revoked") target.active = false; }
        if (action !== "revoked") { issued_token = "staff_" + String(state.nextToken++).padStart(64, "x"); if (target.id === "owner") state.ownerToken = issued_token; }
        const event = { id: state.nextEvent++, staff_id: target.id, actor_id: state.actorId, action, created_at: stamp };
        state.history.unshift(event);
        response = Response.json({ member: target, event, ...(issued_token ? { issued_token } : {}) }, { status: action === "created" ? 201 : 200 });
      }
      if (state.deferNext) { state.deferNext = false; return await new Promise((resolve) => { state.complete = () => resolve(response); }); }
      return response;
    };
  });
  await page.addScriptTag({ content: bundled.outputFiles[0].text });
  const visible = async (locator) => { await locator.waitFor({ state: "visible" }); };
  const signIn = async () => {
    await page.getByLabel("Admin credential", { exact: true }).fill("synthetic-admin");
    await page.getByRole("button", { name: "Continue to team access" }).click();
    await visible(page.getByRole("heading", { name: "Staff access", exact: true }));
  };
  const dismiss = async () => { await page.getByRole("button", { name: "I have saved it · dismiss" }).click(); };
  const confirm = (name) => page.getByRole("dialog").getByRole("button", { name, exact: true }).click();
  const enroll = async (id, role = "operator") => {
    await page.getByLabel("Staff identifier", { exact: true }).fill(id); await page.getByLabel("Access role", { exact: true }).selectOption(role);
    await page.getByRole("button", { name: "Review enrollment" }).click();
    await confirm("Enroll staff member"); await visible(page.getByLabel("New personal credential", { exact: true }));
  };

  await signIn();
  assert.equal(await page.getByRole("button", { name: "Revoke access for owner", exact: true }).isDisabled(), true);
  assert.equal(await page.getByRole("button", { name: "Rotate credential for sso", exact: true }).isDisabled(), true);
  await page.getByLabel("Staff identifier", { exact: true }).fill("bad space");
  await page.getByRole("button", { name: "Review enrollment" }).click();
  assert.equal(await page.getByRole("dialog").count(), 0);
  await page.getByLabel("Staff identifier", { exact: true }).fill("alex-desk");
  await page.getByRole("button", { name: "Review enrollment" }).click();
  await confirm("Cancel");
  assert.equal(await page.evaluate(() => window.teamTest.calls.length), 1);
  await page.evaluate(() => { window.teamTest.deferNext = true; });
  await page.getByRole("button", { name: "Review enrollment" }).click(); await confirm("Enroll staff member");
  assert.equal(await page.getByRole("dialog").getByRole("button", { name: "Confirming…" }).isDisabled(), true);
  await page.evaluate(() => window.teamTest.complete());
  const tokenInput = page.getByLabel("New personal credential", { exact: true }); await visible(tokenInput);
  assert.equal(await tokenInput.getAttribute("type"), "password");
  assert.equal(await page.getByRole("button", { name: "Review enrollment" }).isDisabled(), true);
  await page.getByRole("button", { name: "Show credential", exact: true }).click(); assert.equal(await tokenInput.getAttribute("type"), "text");
  await page.getByRole("button", { name: "Hide credential", exact: true }).click(); await dismiss(); assert.equal(await tokenInput.count(), 0);
  await page.getByRole("button", { name: "Rotate credential for alex-desk", exact: true }).click(); await confirm("Confirm rotation"); await visible(tokenInput); await dismiss();
  await page.evaluate(() => { window.teamTest.failNext = 409; });
  await page.getByRole("button", { name: "Revoke access for alex-desk", exact: true }).click(); await confirm("Confirm revocation");
  await visible(page.getByRole("alert")); assert.ok(!(await page.getByRole("alert").innerText()).includes("PRIVATE"));
  assert.equal(await page.getByRole("button", { name: "Review enrollment" }).isDisabled(), true);
  await page.getByRole("button", { name: "Reload team", exact: true }).click();
  await page.getByRole("button", { name: "Rotate credential for owner", exact: true }).click();
  await visible(page.getByRole("dialog").getByText(/This is your credential/)); await confirm("Confirm rotation"); await visible(tokenInput); await dismiss();
  await page.getByRole("button", { name: "Reload team", exact: true }).click();
  await page.waitForFunction(() => window.teamTest.calls.at(-1).authorization === "Bearer " + window.teamTest.ownerToken);
  await page.setViewportSize({ width: 390, height: 844 });
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), true);
  await enroll("backup-admin", "admin"); await dismiss();
  await page.getByRole("button", { name: "Revoke access for owner", exact: true }).click();
  await visible(page.getByRole("dialog").getByText(/You will be signed out/)); await confirm("Confirm revocation");
  await visible(page.getByRole("heading", { name: "Sign in to manage your team" }));
  assert.equal(await tokenInput.count(), 0);
  await page.evaluate(() => { window.teamTest.actorId = "backup-admin"; window.teamTest.deferNext = true; });
  await page.getByLabel("Admin credential", { exact: true }).fill("synthetic-admin"); await page.getByRole("button", { name: "Continue to team access" }).click();
  await page.getByRole("button", { name: "Sign out", exact: true }).click(); await page.evaluate(() => window.teamTest.complete());
  await visible(page.getByRole("heading", { name: "Sign in to manage your team" }));
  assert.equal(await page.getByLabel("Admin credential", { exact: true }).inputValue(), "");
  await signIn(); await page.evaluate(() => { window.teamTest.deferNext = true; });
  await page.getByLabel("Staff identifier", { exact: true }).fill("late-response"); await page.getByRole("button", { name: "Review enrollment" }).click(); await confirm("Enroll staff member");
  await page.evaluate(() => { window.teamRef.current.signOut(); window.teamTest.complete(); });
  await visible(page.getByRole("heading", { name: "Sign in to manage your team" })); assert.equal(await tokenInput.count(), 0);
  await signIn(); assert.equal(await tokenInput.count(), 0);
  await page.evaluate(() => { window.teamTest.deferNext = true; }); await page.getByRole("button", { name: "Reload team", exact: true }).click();
  await page.evaluate(() => { window.teamRoot.unmount(); window.teamTest.complete(); });
  assert.equal(await page.locator("#root").innerHTML(), "");
  assert.equal(await page.evaluate(() => window.teamTest.calls.every((call) => !call.url.includes("staff_") && !call.url.includes("synthetic-admin") && !call.url.includes("alex-desk"))), true);
  assert.deepEqual(pageErrors, []);
  console.log("Team browser lifecycle passed: confirmations, issued-credential clearing, self-rotation/revocation, stale recovery, mobile layout and late-response isolation.");
} finally { await browser.close(); }
