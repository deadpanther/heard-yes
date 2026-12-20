"use client";

import Link from "next/link";
import { type FormEvent, useCallback, useEffect, useRef, useState } from "react";
import { WorkspaceShell, AccessHelp } from "@/components/WorkspaceShell";
import { Icon } from "@/components/Icon";
import { getOwnerOverview, type OverviewPanel, type OwnerOverview as Overview } from "@/lib/ownerOverviewApi";
import { StaffApiError } from "@/lib/staffApi";
import { DashboardButton } from "@/components/obsidian/DashboardShell";

export function AttentionPanel({ title, description, panel, leave }: { title: string; description?: string; panel: OverviewPanel; leave: () => void }) {
  return <section className="owner-panel" aria-label={title}>
    <header><h2>{title}</h2><span className={`owner-state owner-state--${panel.status}`}>{panel.status === 'ready' ? 'Checked' : panel.status === 'disabled' ? 'Disabled' : 'Unavailable'}</span></header>
    {description && <p className="owner-panel-description">{description}</p>}
    {panel.status === 'ready' ? <>
      <dl className="owner-metrics">{panel.metrics.map((metric) => <div key={metric.label}><dt>{metric.label}</dt><dd>{metric.value}</dd></div>)}</dl>
      {panel.items.length ? <ul className="owner-attention-list">{panel.items.map((item) => <li key={item.id}>
        <Link href={item.href} prefetch={false} onClick={leave}><span>{item.label}<small>{item.id}</small></span><span>{item.status.replaceAll('_', ' ')} <Icon name="arrow" /></span></Link>
      </li>)}</ul> : <p className="owner-panel-clear"><Icon name="check" /><span>Nothing flagged here.<small>Open the workspace to review all work.</small></span></p>}
    </> : <p role="status" className="owner-help">{panel.message}</p>}
    <footer><time dateTime={panel.checked_at}>Checked {new Date(panel.checked_at).toLocaleTimeString([], { timeStyle: 'short' })}</time>
      {panel.status !== 'disabled' && <Link href={panel.href} prefetch={false} onClick={leave}>{panel.action} <Icon name="arrow" /></Link>}</footer>
  </section>;
}

type Session = { kind: 'signed-out' } | { kind: 'active'; token: string; view: Overview | null };
export function OwnerOverview() {
  const [session, setSession] = useState<Session>({ kind: 'signed-out' });
  const [draft, setDraft] = useState(''), [error, setError] = useState<string | null>(null);
  const [reload, setReload] = useState(0), [loading, setLoading] = useState(false);
  const heading = useRef<HTMLHeadingElement>(null);
  const token = session.kind === 'active' ? session.token : null;
  const view = session.kind === 'active' ? session.view : null;
  const signOut = useCallback(() => { setSession({ kind: 'signed-out' }); setDraft(''); setLoading(false); }, []);
  useEffect(() => {
    if (!token) return;
    let live = true;
    const load = async () => {
      setLoading(true);
      try {
        const next = await getOwnerOverview(token);
        if (live) {
          setSession((state) => state.kind === 'active' && state.token === token ? { ...state, view: next } : state);
          setError(null);
        }
      } catch (problem) {
        if (live) {
          if (problem instanceof StaffApiError && (problem.kind === 'unauthorized' || problem.kind === 'forbidden')) signOut();
          setError(problem instanceof StaffApiError ? problem.message : 'The overview could not refresh.');
        }
      } finally { if (live) setLoading(false); }
    };
    void load();
    return () => { live = false; };
  }, [token, reload, signOut]);
  function login(event: FormEvent) {
    event.preventDefault();
    if (!draft.trim()) return;
    setSession({ kind: 'active', token: draft.trim(), view: null }); setDraft(''); setError(null);
    heading.current?.focus();
  }
  return <div className="staff-shell">
    <WorkspaceShell page="overview" admin={view?.actor.role === 'admin'} onSignOut={token ? signOut : undefined}>
    <main className="staff-main owner-main"><p className="eyebrow">OWNER &amp; STAFF WORKSPACE</p>
      <h1 ref={heading} tabIndex={-1}>Know what needs attention.</h1>
      <p className="staff-intro">Callbacks, requests and delivery outcomes in one place. Use Refresh overview to check the latest counts.</p>
      {error && <p className="staff-error" role="alert">{error}{view && ' Previously checked sections remain visible below.'}</p>}
      {!token ? <div className="owner-access-layout"><section className="owner-welcome" aria-labelledby="owner-welcome-title"><span className="workspace-feature-icon"><Icon name="calendar" /></span>
        <h2 id="owner-welcome-title">Your day, with a clear next step.</h2><p>See the work that needs a person, then open the right workspace to act.</p>
        <ul><li><Icon name="phone" /><span><strong>Return the right calls first</strong><small>Review priority callbacks and take ownership.</small></span></li>
          <li><Icon name="shield" /><span><strong>Keep requests moving</strong><small>Check approvals, outcomes and items needing review.</small></span></li>
          <li><Icon name="refresh" /><span><strong>Recover with confidence</strong><small>Verify uncertain outcomes before another action.</small></span></li></ul>
        <Link href="/getting-started" prefetch={false} className="dashboard-action-link">New here? Start with the setup guide <Icon name="arrow" /></Link>
      </section><form className="staff-signin owner-signin" onSubmit={login}><p className="eyebrow">YOUR DAILY WORKSPACE</p><h2>Open your overview</h2><label htmlFor="owner-token">Staff credential</label>
        <input id="owner-token" type="password" autoComplete="off" spellCheck={false} value={draft} onChange={(event) => setDraft(event.target.value)} />
        <button className="primary-button" disabled={!draft.trim()}>Open overview</button><p>Your credential stays in this page’s memory. Moving to another workspace signs you out.</p><AccessHelp /></form></div>
      : !view ? <div className="staff-empty" role="status"><Icon name="clock" /><h2>{error ? 'Overview unavailable' : 'Checking your workspaces'}</h2>
        <button className="staff-link" type="button" disabled={loading} onClick={() => setReload((n) => n + 1)}>Try again</button></div>
      : <><div className="owner-toolbar"><p>Business <strong>{view.actor.clinic_id}</strong> · Signed in as <strong>{view.actor.id}</strong></p>
        <DashboardButton disabled={loading} onClick={() => setReload((n) => n + 1)}><Icon name="refresh" />{loading ? 'Refreshing…' : 'Refresh overview'}</DashboardButton></div>
        {!view.automation_enabled && <p className="owner-note">Scheduled delivery processing is paused in this installation. Existing jobs may still need review.</p>}
        <div className="owner-panels"><AttentionPanel title="Callbacks" description="People waiting for a staff follow-up." panel={view.callbacks} leave={signOut} />
          <AttentionPanel title="Requests and review" description="Work that needs a decision or a closer look." panel={view.workflows} leave={signOut} />
          <AttentionPanel title="Delivery recovery" description="Outcomes to verify before taking another action." panel={view.delivery} leave={signOut} /></div>
        <p className="owner-help">Counts cover the supported work in this business; lists show at most five attention items. An uncertain outcome needs external verification, not an automatic resend.</p>
        {view.actor.role === 'admin' && <section className="owner-settings" aria-label="Business controls"><h2>Keep your front desk ready</h2><div>
          {[['/booking','Bookable hours and services'],['/team','Team access'],['/diagnostics','Connection diagnostics'],['/admin','Business setup and previews']].map(([href,label]) => <Link key={href} href={href} onClick={signOut} prefetch={false}>{label} <Icon name="arrow" /></Link>)}
        </div></section>}
      </>}
    </main>
  </WorkspaceShell></div>;
}
