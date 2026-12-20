"use client";

import { type FormEvent, type MouseEvent, useEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";
import Link from "next/link";
import { WorkspaceShell, AccessHelp } from "@/components/WorkspaceShell";
import { Icon } from "@/components/Icon";
import { brand } from "@/lib/brand";
import { AgentConfigError, getAgentConfig, saveAgentConfig, type AgentConfigView, type BusinessDetails, type DomainChoice } from "@/lib/agentConfigApi";
import { configurationFor, dirtyDraft, draftFor, type AgentDraft } from "@/lib/agentSetupForm";
import { BusinessSetup, UseCaseSetup, WorkspacePlan } from "@/components/admin/BusinessSetup";
import { ConnectionsSetup } from "@/components/admin/ConnectionsSetup";
import { VoiceSetup } from "@/components/admin/VoiceSetup";
import { SetupDialog } from "@/components/admin/SetupDialog";
import { ConfigurationPreviewPanel } from "@/components/admin/ConfigurationPreview";
import { ConfigurationHistory } from "@/components/admin/ConfigurationHistory";

type Step = "business" | "purpose" | "voice" | "connections" | "review";
const STEPS = [
  { id: "business", label: "Business details", hint: "Type, name & contact", icon: "pin" },
  { id: "purpose", label: "Use case & knowledge", hint: "What it should help with", icon: "chat" },
  { id: "voice", label: "Voice & AI", hint: "Welcome & conversation style", icon: "mic" },
  { id: "connections", label: "Connections", hint: "Email, calendars & tools", icon: "calendar" },
  { id: "review", label: "Review & publish", hint: "Check your saved setup", icon: "check" },
] satisfies { id: Step; label: string; hint: string; icon: "pin" | "chat" | "mic" | "calendar" | "check" }[];
type Access = { kind: "signed-out" } | { kind: "loading" } | { kind: "ready"; token: string; view: AgentConfigView; draft: AgentDraft };

export function AgentConfigAdmin() {
  const [access, setAccess] = useState<Access>({ kind: "signed-out" });
  const [credential, setCredential] = useState("");
  const [step, setStep] = useState<Step>("business");
  const [editingFromReview, setEditingFromReview] = useState(false);
  const [planDomain, setPlanDomain] = useState<DomainChoice | null>(null);
  const [leave, setLeave] = useState<{ href: string | null } | null>(null);
  const [error, setError] = useState<string | null>(null), [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false), [mustReload, setMustReload] = useState(false);
  const epoch = useRef(0), title = useRef<HTMLHeadingElement>(null);
  const stepNavigation = useRef<HTMLElement>(null);
  useEffect(() => {
    stepNavigation.current?.querySelector<HTMLButtonElement>('[aria-current="step"]')?.scrollIntoView({ block: "nearest", inline: "nearest" });
  }, [step]);
  const savedBusinessName = access.kind === "ready" ? access.view.configuration.workspace?.name : undefined;
  useEffect(() => { document.title = `${savedBusinessName || brand.businessName} – Business setup`; }, [savedBusinessName]);

  function signOut() {
    epoch.current += 1;
    setAccess({ kind: "signed-out" }); setCredential(""); setBusy(false); setMustReload(false);
    setNotice(null); setError(null); setPlanDomain(null); setStep("business"); setEditingFromReview(false);
    setLeave(null);
  }
  function requestSignOut() { if (hasEdits) setLeave({ href: null }); else signOut(); }
  function navigateWorkspace(event: MouseEvent<HTMLAnchorElement>) {
    if (hasEdits) { event.preventDefault(); setLeave({ href: event.currentTarget.href }); }
    else signOut();
  }
  function discardAndLeave() {
    const href = leave?.href;
    flushSync(signOut);
    if (href) window.location.assign(href);
  }
  function failed(reason: unknown) {
    if (reason instanceof AgentConfigError && (reason.kind === "unauthorized" || reason.kind === "forbidden")) signOut();
    setError(reason instanceof AgentConfigError ? reason.message : "That action could not be confirmed. Reload before trying again.");
    if (!(reason instanceof AgentConfigError) || reason.kind === "conflict" || reason.kind === "unavailable") setMustReload(true);
  }
  async function signIn(event: FormEvent) {
    event.preventDefault(); const token = credential.trim(); if (!token) return;
    const at = ++epoch.current;
    setAccess({ kind: "loading" }); setCredential(""); setError(null); setNotice(null);
    try {
      const view = await getAgentConfig(token), draft = draftFor(view);
      if (at === epoch.current) { setAccess({ kind: "ready", token, view, draft }); setMustReload(false); title.current?.focus(); }
    } catch (reason) { if (at === epoch.current) { setAccess({ kind: "signed-out" }); failed(reason); } }
  }
  function change<K extends keyof AgentDraft>(field: K, value: AgentDraft[K]) {
    setAccess((current) => current.kind === "ready" ? { ...current, draft: { ...current.draft, [field]: value } } : current);
    setNotice(null);
  }
  function changeBusiness<K extends keyof BusinessDetails>(field: K, value: BusinessDetails[K]) {
    setAccess((current) => current.kind === "ready" ? { ...current, draft: { ...current.draft, workspace: { ...current.draft.workspace, [field]: value } } } : current);
    setNotice(null);
  }
  function importBusiness(workspace: BusinessDetails) {
    setAccess((current) => current.kind === "ready" ? { ...current, draft: { ...current.draft, workspace, servicesText: workspace.services.join("\n") } } : current);
    setNotice("Business details imported into your draft. Review them and save to publish.");
  }
  async function reload() {
    if (hasEdits && !window.confirm("Discard your unpublished edits and load the saved setup?")) return;
    if (access.kind !== "ready" || busy) return;
    const at = epoch.current; setBusy(true); setError(null); setNotice(null);
    try { const view = await getAgentConfig(access.token), draft = draftFor(view);
      if (at === epoch.current) { setAccess({ ...access, view, draft }); setMustReload(false); }
    } catch (reason) { if (at === epoch.current) failed(reason); }
    finally { if (at === epoch.current) setBusy(false); }
  }
  async function save(event: FormEvent) {
    event.preventDefault(); if (access.kind !== "ready" || busy || mustReload) return;
    const at = epoch.current; setBusy(true); setError(null); setNotice(null);
    try {
      const view = await saveAgentConfig(access.token, { base_revision: access.view.revision, configuration: configurationFor(access.draft) });
      if (at === epoch.current) {
        setAccess({ ...access, view, draft: draftFor(view) });
        setNotice(`Setup saved as revision ${view.revision}. New conversations will use it. Connection preferences also apply to new dispatches.`);
      }
    } catch (reason) { if (at === epoch.current) failed(reason); }
    finally { if (at === epoch.current) setBusy(false); }
  }
  function navigate(next: Step, fromReview = false) {
    setEditingFromReview(fromReview);
    flushSync(() => setStep(next));
    stepHeading.current?.focus();
  }
  const stepHeading = useRef<HTMLHeadingElement>(null);

  const ready = access.kind === "ready" ? access : null;
  const setup = ready?.view.setup;
  const dirty = ready ? dirtyDraft(ready.draft, ready.view) : false;
  const hasEdits = ready ? JSON.stringify(ready.draft) !== JSON.stringify(draftFor(ready.view)) : false;
  const resetNeeded = ready ? Boolean(ready.view.configuration.workspace &&
    (ready.view.configuration.workspace.industry !== ready.view.business_profile || ready.view.validation_issues.includes('workspace.use_case'))) : false;
  const activeStep = STEPS.find((item) => item.id === step) ?? STEPS[0];
  const stepIndex = STEPS.findIndex((item) => item.id === step);
  const domain = setup?.domains.find((item) => item.id === ready?.draft.workspace.industry);
  const useCase = setup?.use_cases.find((item) => item.id === ready?.draft.workspace.use_case);
  const available = ready && setup ? setup.connectors.filter((c) => c.supported && c.server_configured && !ready.draft.blocked_connectors.includes(c.id)) : [];
  const businessProps = ready && setup ? { draft: ready.draft, setup, busy, changeBusiness, servicesChanged: (value: string) => change("servicesText", value), plan: setPlanDomain, importBusiness } : null;
  const generation = epoch.current;
  const activity = (value: boolean) => { if (generation === epoch.current) setBusy(value); };

  return <div className={`admin-page setup-page${ready ? " setup-page--ready" : ""}`}>
    <WorkspaceShell page="admin" businessName={ready?.view.configuration.workspace?.name} onNavigate={navigateWorkspace} onSignOut={access.kind !== "signed-out" ? requestSignOut : undefined}>
    <main className="admin-main setup-main" id="main-content">
      <div className="admin-heading setup-heading"><div><p className="admin-eyebrow">Open Front Desk · Business setup</p>
        <h1 ref={title} tabIndex={-1}>Set up your front desk.</h1><p>Choose what it does, add your business details and connect the right tools.</p></div>
        {ready && dirty ? <span className="setup-preview-note">Try your draft in Review & publish</span>
          : <Link href="/client" className="admin-client-link" onClick={navigateWorkspace} prefetch={false}>Open saved client <Icon name="arrow" /></Link>}
      </div>
      {error && <div className="admin-alert admin-alert--error" role="alert"><Icon name="shield" /><span>{error}</span></div>}
      {notice && <div className="admin-alert" role="status"><Icon name="check" /><span>{notice}</span></div>}
      {resetNeeded && <div className="admin-alert" role="status"><Icon name="shield" /><span>The saved business type or use case no longer matches this workspace. Current defaults are prepared in your draft. Review the details and save to repair setup.</span></div>}
      {!ready ? <div className="admin-welcome">
        <section className="admin-intro"><span className="admin-intro-icon"><Icon name="chat" /></span><h2>Make it feel like your business.</h2>
          <p>A guided setup, from your public contact details to the way your assistant welcomes callers. Preview your draft before saving it.</p>
          <ol className="admin-welcome-path"><li><span>01</span><div><strong>Introduce your business</strong><p>Add public facts, services and answers to common questions.</p></div></li>
            <li><span>02</span><div><strong>Choose how it helps</strong><p>Set a conversation style and review available connections.</p></div></li>
            <li><span>03</span><div><strong>Preview, save and try it</strong><p>Check a scripted preview, then start a new caller conversation.</p></div></li></ol></section>
        <section className="admin-card admin-login"><p className="admin-eyebrow">Workspace administrator</p><h2>Sign in to set up</h2><p>Use the personal admin credential provided by your operator.</p>
          <form onSubmit={signIn}><label htmlFor="admin-credential">Admin credential</label><input id="admin-credential" type="password" autoComplete="off" spellCheck={false} value={credential} onChange={(e) => setCredential(e.target.value)} disabled={access.kind === "loading"} required />
            <button className="admin-primary" disabled={access.kind === "loading" || !credential.trim()}>{access.kind === "loading" ? "Checking access…" : "Continue to business setup"}<Icon name="arrow" /></button></form>
          <p className="admin-help">Credentials stay in this page’s memory. Shared operator tokens do not grant setup access.</p><AccessHelp /></section>
      </div> : !setup || !businessProps ? <div className="admin-alert admin-alert--error">Setup choices are unavailable. Reload after updating the backend.</div> : <div className="setup-layout">
        <nav ref={stepNavigation} className="setup-navigation" aria-label="Setup steps"><p className="admin-eyebrow">Your workspace</p>{STEPS.map((item, index) => <button key={item.id} type="button" disabled={busy} aria-current={step === item.id ? "step" : undefined} className={step === item.id ? "is-current" : ""} onClick={() => navigate(item.id)}>
          <span className="setup-step-number">{index + 1}</span><span><strong>{item.label}</strong><small>{item.hint}</small></span></button>)}
          <div className="setup-nav-note"><Icon name="shield" /><p>Business type, records and safety boundaries stay isolated to this workspace.</p></div></nav>
        <form className="admin-editor setup-editor" onSubmit={save} aria-busy={busy}>
          <div className="setup-step-title"><span>Step {stepIndex + 1} of {STEPS.length}</span><h2 ref={stepHeading} tabIndex={-1}>{activeStep.label}</h2><span className="admin-revision">Revision {ready.view.revision}</span></div>
          {step === "business" && <><BusinessSetup {...businessProps} />
            <Link href="/booking" className="admin-client-link" onClick={navigateWorkspace} prefetch={false}>Check upcoming openings in Booking rules <Icon name="arrow" /></Link>
          </>}
          {step === "purpose" && <UseCaseSetup {...businessProps} />}
          {step === "voice" && <VoiceSetup draft={ready.draft} view={ready.view} busy={busy} change={change} />}
          {step === "connections" && <ConnectionsSetup connections={setup.connectors} blocked={ready.draft.blocked_connectors} busy={busy} changed={(ids) => change("blocked_connectors", ids)} />}
          {step === "review" && <><section className="admin-card setup-section"><p className="admin-eyebrow">5 · Review</p><h2>Ready for a new conversation?</h2><p className="setup-lead">Review and preview your draft with synthetic scenarios before publishing it.</p>
            <dl className="setup-review-list"><div><dt>Business</dt><dd>{ready.draft.workspace.name || "Add a business name"}</dd></div><div><dt>Business type</dt><dd>{domain?.label}</dd></div><div><dt>Primary purpose</dt><dd>{useCase?.label}</dd></div>
              <div><dt>Public hours</dt><dd>{ready.draft.workspace.hours || "No hours provided"}</dd></div>
              <div><dt>Services</dt><dd>{ready.draft.servicesText.split("\n").map((service) => service.trim()).filter(Boolean).join(", ") || "No services listed"}</dd></div>
              <div><dt>Welcome message</dt><dd>{ready.draft.greeting.trim() || (setup.welcome_template ?? "Thank you for contacting {business_name}. How can I help?").replace("{business_name}", ready.draft.workspace.name || "our front desk")}</dd></div>
              <div><dt>Website</dt><dd>{ready.draft.workspace.website || "Not provided"}</dd></div><div><dt>Connections</dt><dd>{available.length ? available.map((c) => c.name).join(", ") : "No configured connections selected"}</dd></div><div><dt>Booking source</dt><dd>{setup.booking_source}</dd></div></dl>
            <div className="review-edit-actions">
              <button type="button" className="admin-secondary" disabled={busy} onClick={() => navigate("business", true)}>Edit business details</button>
              <button type="button" className="admin-secondary" disabled={busy} onClick={() => navigate("voice", true)}>Edit welcome message</button>
            </div>
            <p className="setup-scope"><Icon name="shield" /><span>Conversation changes apply to new sessions. Existing conversations keep their saved setup. Connection restrictions are checked again before dispatch.</span></p>
            {setup.booking_source === "Demo booking records" && <p className="setup-inline-note">Sample booking records are active. Set up your real record system before accepting real bookings. Calendar mirroring does not replace booking availability.</p>}
            <p className="admin-help">Provider credentials, clinical rules, staff permissions and confirmation requirements remain server-managed. Configured services still need access and credit checks.</p>
            {!dirty && <Link href="/client" className="admin-client-link setup-review-preview" onClick={navigateWorkspace} prefetch={false}>Open saved client <Icon name="arrow" /></Link>}
          </section>
            <ConfigurationPreviewPanel token={ready.token} revision={ready.view.revision} draft={ready.draft} blocked={busy || mustReload} activity={activity} failed={failed} />
            <ConfigurationHistory key={ready.view.revision} token={ready.token} view={ready.view} dirty={hasEdits} blocked={busy || mustReload} activity={activity} failed={failed} restored={(view) => {
              if (generation === epoch.current) { setAccess({ ...ready, view, draft: draftFor(view) }); setNotice(`Restored as new revision ${view.revision}. Existing conversations keep their saved setup.`); }
            }} />
          </>}
          <div className="setup-step-actions"><button type="button" className="admin-secondary" disabled={busy || stepIndex === 0} onClick={() => navigate(STEPS[stepIndex - 1].id)}>Back</button>
            {editingFromReview ? <button type="button" className="admin-primary" disabled={busy} onClick={() => navigate("review")}>Return to review <Icon name="arrow" /></button> : stepIndex < STEPS.length - 1 && <button type="button" className="admin-primary" disabled={busy} onClick={() => navigate(STEPS[stepIndex + 1].id)}>Next: {STEPS[stepIndex + 1].label}<Icon name="arrow" /></button>}</div>
          <div className="admin-save-bar setup-save-bar"><div><strong>{mustReload ? "Reload required" : dirty ? "Draft changes" : "Setup is saved"}</strong><p>{mustReload ? "Reload to verify the published revision." : dirty ? "Draft changes are not published until you save." : "New conversations use the saved setup."}</p></div><div className="admin-save-actions">
            <button type="button" className="admin-secondary" onClick={reload} disabled={busy}>{dirty ? "Discard & reload" : "Reload"}</button><button className={step === "review" ? "admin-primary" : "admin-secondary"} disabled={busy || !dirty || mustReload}>{busy ? "Working…" : "Save setup"}<Icon name="check" /></button></div></div>
        </form>
        <aside className="setup-context"><section className="admin-card setup-preview"><p className="admin-eyebrow">Your assistant</p><span className="setup-preview-icon"><Icon name="chat" /></span><h2>{ready.draft.workspace.name || "Your business"}</h2>
          <p>{useCase?.label ?? "Choose a purpose"}</p><div className="setup-preview-fact"><Icon name="pin" /><span>{domain?.label}</span></div><div className="setup-preview-fact"><Icon name="calendar" /><span>{available.length} connection{available.length === 1 ? "" : "s"} available</span></div>
          <blockquote>{ready.draft.greeting || (setup.welcome_template ?? 'Thank you for contacting {business_name}. How can I help?').replace('{business_name}', ready.draft.workspace.name || 'our front desk')}</blockquote><small>Draft welcome text. Save setup before opening a new client conversation. A custom welcome takes precedence.</small></section>
          <section className="setup-context-note"><Icon name="shield" /><p><strong>Clear boundaries</strong><span>Public business facts guide answers. Record access, consent and staff approvals remain protected.</span></p></section>
          <section className="setup-context-note"><Icon name="mic" /><p><strong>Services are server-configured</strong><span>Presence checks do not verify model credits or external delivery. Set up missing credentials through your operator.</span></p></section>
        </aside>
      </div>}
    </main><footer className="admin-footer">Open Front Desk · Business setup</footer>
    {ready && planDomain && <WorkspacePlan domain={planDomain} token={ready.token} close={() => setPlanDomain(null)} />}
    {leave && <SetupDialog titleId="unsaved-setup-title" close={() => setLeave(null)}><h2 id="unsaved-setup-title">Keep your setup changes?</h2><p className="setup-lead">You have unpublished edits. Keep editing, or discard them before leaving this workspace.</p><div className="setup-dialog-actions"><button type="button" className="admin-secondary" onClick={() => setLeave(null)}>Keep editing</button><button type="button" className="admin-primary" onClick={discardAndLeave}>Discard and leave</button></div></SetupDialog>}
  </WorkspaceShell></div>;
}
