import { type ChangeEvent, type FormEvent, useEffect, useRef, useState } from "react";
import { Icon } from "@/components/Icon";
import { AgentConfigError, downloadBusinessPlan, parseBusinessDetails, type BusinessDetails, type DomainChoice, type SetupMetadata } from "@/lib/agentConfigApi";
import type { AgentDraft } from "@/lib/agentSetupForm";
import { SetupDialog } from "./SetupDialog";

export type BusinessProps = {
  draft: AgentDraft; setup: SetupMetadata; busy: boolean;
  changeBusiness: <K extends keyof BusinessDetails>(field: K, value: BusinessDetails[K]) => void;
  servicesChanged: (value: string) => void; plan: (domain: DomainChoice) => void;
  importBusiness: (business: BusinessDetails) => void;
};

export function BusinessSetup({ draft, setup, busy, changeBusiness, servicesChanged, plan, importBusiness }: BusinessProps) {
  const [importError, setImportError] = useState<string | null>(null);
  const file = useRef<HTMLInputElement>(null);
  const active = setup.domains.find((domain) => domain.id === draft.workspace.industry);
  async function importDetails(event: ChangeEvent<HTMLInputElement>) {
    const input = event.target.files?.[0];
    if (!input) return;
    try {
      if (input.size > 32_000) throw new Error();
      const raw: unknown = JSON.parse(await input.text());
      if (!raw || typeof raw !== "object" || !("version" in raw) || raw.version !== 1 || !("business" in raw)) throw new Error();
      const business = parseBusinessDetails(raw.business);
      if (business.industry !== draft.workspace.industry) {
        setImportError("Open the matching business-type workspace before importing this file."); return;
      }
      importBusiness(business); setImportError(null);
    } catch { setImportError("Choose a valid business.json setup file. Your current edits are unchanged."); }
    finally { event.target.value = ""; }
  }
  return <>
    <section className="admin-card setup-section">
      <div className="setup-card-heading"><div><p className="admin-eyebrow">1 · Business</p><h2>What kind of business is this?</h2>
        <p>Each business type gets its own workspace and records.</p></div><span className="setup-pill">{active?.label ?? "Current workspace"}</span></div>
      <div className="domain-grid" aria-label="Business types">{setup.domains.map((domain) => <button key={domain.id} type="button"
        className={`domain-option${domain.id === draft.workspace.industry ? " is-current" : ""}`} disabled={busy}
        onClick={() => domain.id !== draft.workspace.industry && plan(domain)} aria-pressed={domain.id === draft.workspace.industry}>
        <Icon name={domain.id === "clinic" ? "plus" : domain.id === "school" || domain.id === "university" ? "shield" : "chat"} />
        <strong>{domain.label}</strong><small>{domain.id === draft.workspace.industry ? "Current workspace" : "Plan a new workspace"}</small>
      </button>)}</div>
      <p className="setup-scope"><Icon name="shield" /><span>{active?.booking_scope} Selecting another type creates a deployment plan and leaves this workspace’s records in place.</span></p>
    </section>
    <section className="admin-card setup-section"><div className="setup-card-heading"><div><h2>Your business details</h2><p>Public information the assistant can use in new conversations.</p></div>
      <button className="setup-text-button" type="button" onClick={() => file.current?.click()} disabled={busy}>Import details</button>
      <input ref={file} hidden type="file" accept="application/json,.json" onChange={importDetails} /></div>
      {importError && <p className="setup-inline-error" role="alert">{importError}</p>}
      <label htmlFor="setup-name">Business name</label><input id="setup-name" value={draft.workspace.name} maxLength={120} required disabled={busy} onChange={(e) => changeBusiness("name", e.target.value)} placeholder="Your business name" />
      <label htmlFor="setup-about">What does your business do?</label><textarea id="setup-about" rows={3} maxLength={1500} value={draft.workspace.description} disabled={busy} onChange={(e) => changeBusiness("description", e.target.value)} placeholder="A short introduction for your visitors." />
      <label htmlFor="setup-website">Website</label><input id="setup-website" inputMode="url" value={draft.workspace.website} maxLength={512} disabled={busy} onChange={(e) => changeBusiness("website", e.target.value)} placeholder="https://your-business.example" />
      <div className="admin-fields"><div><label htmlFor="setup-phone">Public phone</label><input id="setup-phone" type="tel" value={draft.workspace.phone} maxLength={80} disabled={busy} onChange={(e) => changeBusiness("phone", e.target.value)} /></div>
        <div><label htmlFor="setup-email">Public contact email</label><input id="setup-email" type="email" value={draft.workspace.email} maxLength={254} disabled={busy} onChange={(e) => changeBusiness("email", e.target.value)} /></div></div>
      <label htmlFor="setup-address">Public contact address</label><textarea id="setup-address" rows={2} value={draft.workspace.address} maxLength={300} disabled={busy} onChange={(e) => changeBusiness("address", e.target.value)} />
      <label htmlFor="setup-hours">Public opening hours</label><textarea id="setup-hours" rows={2} value={draft.workspace.hours} maxLength={400} disabled={busy} onChange={(e) => changeBusiness("hours", e.target.value)} placeholder="Monday–Friday, 9:00 AM–5:00 PM" />
      <p className="admin-help">These are public contact details. Actual appointment venues and bookable times still come from your record system.</p>
      <label htmlFor="setup-services">Services <span>One per line, up to 12</span></label><textarea id="setup-services" rows={4} value={draft.servicesText} disabled={busy} onChange={(e) => servicesChanged(e.target.value)} placeholder="Consultations\nAppointments\nVisitor information" />
      <p className="admin-help">Published service names help answer questions. Bookable resources and staff are managed in your record system.</p>
    </section>
  </>;
}

export function UseCaseSetup({ draft, setup, busy, changeBusiness }: BusinessProps) {
  return <>
    <section className="admin-card setup-section"><p className="admin-eyebrow">2 · Use case</p><h2>What should your assistant focus on?</h2>
      <p className="setup-lead">Choose a primary purpose. The business’s allowed actions, verification and staff approvals remain in place.</p>
      <div className="use-case-list" role="radiogroup" aria-label="Primary use case">{setup.use_cases.map((choice) => <label key={choice.id} className={`use-case-option${draft.workspace.use_case === choice.id ? " is-current" : ""}`}>
        <input type="radio" name="use-case" value={choice.id} checked={draft.workspace.use_case === choice.id} disabled={busy || !choice.available} onChange={() => changeBusiness("use_case", choice.id)} />
        <span><strong>{choice.label}</strong><small>{choice.description}</small>{!choice.available && <em>Requires enabled staff workflows</em>}</span>
      </label>)}</div>
    </section>
    <section className="admin-card setup-section"><h2>What should it know?</h2><p className="setup-lead">Add published FAQs, service information or instructions for reaching your team. Keep private records out of this public knowledge.</p>
      <label htmlFor="setup-knowledge">Public knowledge & frequently asked questions</label><textarea id="setup-knowledge" rows={8} maxLength={4000} value={draft.workspace.knowledge} disabled={busy}
        onChange={(e) => changeBusiness("knowledge", e.target.value)} placeholder="For example: where to park, how to prepare for a visit, or how to contact the billing team." />
      <p className="admin-help">Business facts guide answers; they cannot change clinical policy, staff permissions or confirmation requirements.</p>
    </section>
  </>;
}

export function WorkspacePlan({ domain, token, close }: { domain: DomainChoice; token: string; close: () => void }) {
  const [name, setName] = useState("");
  const [hostname, setHostname] = useState(domain.id + ".example.com");
  const [timezone, setTimezone] = useState(Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC");
  const [busy, setBusy] = useState(false), [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const live = useRef(true), heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => { live.current = true; heading.current?.focus(); return () => { live.current = false; }; }, []);
  async function download(event: FormEvent) {
    event.preventDefault(); setBusy(true); setError(null); setNotice(null);
    try {
      const blob = await downloadBusinessPlan(token, { industry: domain.id, name: name.trim(), hostname: hostname.trim().toLowerCase(), timezone: timezone.trim() });
      if (!live.current) return;
      const url = URL.createObjectURL(blob), link = document.createElement("a");
      link.href = url; link.download = "business-setup.zip"; document.body.append(link); link.click(); link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      setNotice("Setup plan prepared for download. The current workspace has not changed.");
    } catch (reason) { if (live.current) setError(reason instanceof AgentConfigError ? reason.message : "The setup plan could not be downloaded."); }
    finally { if (live.current) setBusy(false); }
  }
  return <SetupDialog titleId="workspace-plan-title" close={close}>
    <div className="setup-card-heading"><div><p className="admin-eyebrow">New business workspace</p><h2 id="workspace-plan-title" ref={heading} tabIndex={-1}>Set up {domain.label.toLowerCase()}</h2></div><button type="button" className="setup-text-button" onClick={close} aria-label="Close workspace plan">Close</button></div>
    <p className="setup-lead">{domain.description}. A separate workspace keeps its records and configuration isolated.</p>
    <p className="setup-scope"><Icon name="shield" /><span>This downloads a setup plan for your operator. It does not activate a new workspace or change the current business type.</span></p>
    {error && <p role="alert" className="setup-inline-error">{error}</p>}
    {notice && <p role="status" className="admin-alert">{notice}</p>}
    <form onSubmit={download}><label htmlFor="plan-name">New business name</label><input id="plan-name" value={name} required maxLength={120} disabled={busy} onChange={(e) => setName(e.target.value)} />
      <label htmlFor="plan-hostname">Deployment hostname</label><input id="plan-hostname" value={hostname} required maxLength={253} disabled={busy} onChange={(e) => setHostname(e.target.value)} />
      <p className="admin-help">Use your own hostname before deployment. The example is a placeholder.</p>
      <label htmlFor="plan-timezone">Time zone</label><input id="plan-timezone" value={timezone} required maxLength={80} disabled={busy} onChange={(e) => setTimezone(e.target.value)} />
      <p className="admin-help">The bundle includes an isolated deployment manifest, blank credential template and importable business details. New credentials and server setup are still required.</p>
      <div className="setup-dialog-actions"><button type="button" className="admin-secondary" onClick={close}>Back to setup</button><button className="admin-primary" disabled={busy || !name.trim()}>{busy ? "Preparing…" : "Download setup plan"}<Icon name="arrow" /></button></div>
    </form>
  </SetupDialog>;
}
