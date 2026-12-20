/** Synthetic, non-interactive render samples using real components and production CSS. No API/voice calls. */
import { mkdirSync, writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { uiFor } from "../tests/uiLoader.mjs";
import { pageStyles } from "./uiStyles.mjs";

const output = new URL("../../dist/ui-refresh/", import.meta.url);
mkdirSync(output, { recursive: true });
const load = uiFor("school");
const { ChatWindow } = load("ChatWindow");
const { MessageBubble } = load("MessageBubble");
const { ChatStarters } = load("ChatStarters");
const { WorkspaceHeader } = load("WorkspaceHeader");
const { StaffQueue } = load("StaffQueue");
const { WorkflowWorkbench, TaskSummary, TaskActions } = load("WorkflowWorkbench");
const render = (View, props = {}) => renderToStaticMarkup(React.createElement(View, props));
let caller = render(ChatWindow);
caller = caller.replace(/<ul class="message-list">[\s\S]*?<\/ul>/,
  `<ul class="message-list">${render(MessageBubble, { message: { id: 1, role: "assistant",
    text: "Welcome to Cedar Grove School. I can help with visits and public information. How can I help you today?" } })}</ul>`
  + render(ChatStarters, { disabled: false, onSelect: () => {} }));
caller = caller.replace("Connecting to your assistant", "Conversation started")
  .replace("status-waiting", "").replace("Your assistant will be with you in a moment…", "How can we help you today?");

const task = { id: "TSK-SAMPLE-01", clinic_id: "demo", title: "Campus tour for a visiting family", kind: "intake",
  status: "submitted", revision: 1, content_hash: "synthetic", patient_id: "VISITOR-01", payload: { reason: "Campus tour" },
  assigned_to: null, created_by: "front-desk", created_at: "2026-11-11T09:00:00Z", updated_at: "2026-11-11T09:00:00Z",
  approval: null, receipt: null };
const review = `<div class="wb-page">${render(WorkspaceHeader, { page: "workbench", onSignOut: () => {} })}<main class="wb-main">
  <section class="wb-page-heading"><div><p class="wb-eyebrow">BUSINESS OPERATIONS</p><h1>Every request, accounted for.</h1><p>Capture, review, and track the work that needs a person’s attention.</p></div></section>
  <div class="wb-search-row"><label for="sample-search">Search loaded requests</label><div class="wb-search-field"><input id="sample-search" placeholder="Title, request ID or contact reference" /></div><span>1 of 1 loaded requests</span></div>
  <div class="wb-workspace"><section class="wb-request-list"><ul><li><button class="wb-request-row is-selected"><span class="wb-request-top"><span class="wb-status wb-status-submitted">Submitted</span><span class="wb-revision">r1</span></span><strong>${task.title}</strong><span class="wb-request-kind">Visitor intake</span><span class="wb-request-bottom">Unassigned</span></button></li></ul></section>
  <section class="wb-detail-column">${render(TaskSummary, { task })}${render(TaskActions, { task, role: "operator", actorId: "sample-staff", connectors: [], busy: false, evidenceReady: true, onAction: async () => false })}</section></div></main></div>`;

for (const [name, markup] of [["caller", caller], ["callbacks", render(StaffQueue)], ["workbench", render(WorkflowWorkbench)], ["review", review]]) {
  // Preserve the built route's actual cascade, not the filesystem order of hashed CSS chunks.
  const css = pageStyles(name === "caller" ? "index" : name === "callbacks" ? "staff" : "workbench")
    // A static preview frame cannot size itself using its own changing viewport height.
    .replace(/([\d.]+)(?:d|s|l)?vh\b/g, (_, value) => `${Math.round(Number(value) * 8)}px`);
  const html = `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="ui-render-kind" content="synthetic-static-fixture"><title>UI render sample</title><style>${css}
  html,body{height:auto;min-height:0;background:transparent}.app-shell,.staff-shell,.wb-page{height:auto;min-height:0}.chat-card{height:600px;min-height:460px}.workspace{flex:none}.wb-login-layout{margin-top:34px;margin-bottom:34px}
  </style></head><body>${markup}<script>document.fonts.ready.then(()=>{const input=document.querySelector('#sample-search');if(input)input.focus();const button=document.querySelector('.workspace-header .staff-link');const link=document.querySelector('.workspace-nav a:not([aria-current])');console.log(JSON.stringify({width:innerWidth,overflow:document.documentElement.scrollWidth>innerWidth,signOut:button?{size:getComputedStyle(button).fontSize,weight:getComputedStyle(button).fontWeight}:null,inactiveLink:link?getComputedStyle(link).color:null,searchOutline:input?getComputedStyle(input).outlineStyle:null,wrapperOutline:input?getComputedStyle(input.parentElement).outlineStyle:null}));});</script></body></html>`;
  writeFileSync(new URL(`${name}.html`, output), html);
}
console.log(`Static UI samples written to ${fileURLToPath(output)}. They do not verify interaction or provider behavior.`);
