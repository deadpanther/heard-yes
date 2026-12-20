"use client";

import { type FormEvent, useEffect, useImperativeHandle, useRef, useState, type Ref } from 'react';
import { DiagnosticsError, getDiagnostics, providerOutcomes, type ConfigurationCheck, type DiagnosticsView } from '@/lib/diagnosticsApi';
import './diagnostics.css';

type Access = { kind: 'signed-out' } | { kind: 'loading' } | { kind: 'ready'; token: string; view: DiagnosticsView };
export type DiagnosticsHandle = { signOut: () => void };

const statusLabels = { configured: 'Settings present', missing_settings: 'Missing settings', disabled: 'Turned off', scripted: 'Scripted only', invalid: 'Review setup' } satisfies Record<ConfigurationCheck['status'], string>;
const timestamp = (value: string) => new Date(value).toLocaleString();

export function DiagnosticsEvidence({ view }: { view: DiagnosticsView }) {
  return <div className="diagnostics-evidence">
    <div className="diagnostics-scope"><strong>{view.scope === "stored" ? "Saved provider evidence" : "Worker-local evidence"}</strong><p>{view.limitations}</p><small>Worker started {timestamp(view.process_started_at)} · Configuration checked {timestamp(view.checked_at)} · Revision {view.revision}</small></div>
    <section aria-labelledby="diagnostic-checks-title"><h2 id="diagnostic-checks-title">Current configuration</h2><p>Settings presence is not an availability test. Voice and connections have configuration-only evidence here.</p>
      <ul className="diagnostics-checks">{view.checks.map((check) => <li key={check.id}><div><h3>{check.label}</h3><span className={`diagnostics-badge ${check.status}`}>{statusLabels[check.status]}</span></div><p>{check.action}</p><small>Evidence: configuration only</small></li>)}</ul>
    </section>
    <section aria-labelledby="diagnostic-outcomes-title"><h2 id="diagnostic-outcomes-title">Recent model-provider outcomes</h2><p>Up to {view.observation_limit} normal and structured calls {view.scope === "stored" ? "for this business" : "in this worker"}. Fetching this panel makes no provider calls.</p>
      {view.observations.length ? <ol className="diagnostics-outcomes">{view.observations.map((item, index) => <li key={`${item.observed_at}-${index}`}><div><h3>{item.provider === 'openai' ? 'OpenAI' : 'Anthropic'} · {item.operation === 'complete' ? 'Conversation' : 'Structured call'}</h3><span className={`diagnostics-badge ${item.outcome === 'success' ? 'configured' : 'invalid'}`}>{providerOutcomes[item.outcome].label}</span></div>
        <time dateTime={item.observed_at}>{timestamp(item.observed_at)}</time><p>{providerOutcomes[item.outcome].action}</p><small>{item.matches_current_model ? 'Matches a currently selected model. Credentials may have changed since this call.' : 'Earlier or other model selection; does not establish the current model’s status.'}</small></li>)}</ol> :
        <div className="diagnostics-empty" role="status"><h3>{view.scope === "stored" ? "No saved provider observations" : "No provider observations since this worker started"}</h3><p>Availability is unknown. Outcomes appear after actual model calls. {view.scope === "process_local" && "A restart clears this history. "}Credentials present alone do not prove access or credit.</p></div>}
    </section>
  </div>;
}

/** Standalone owner panel. Its host owns navigation and can clear access through the ref. */
export function Diagnostics({ ref, onSessionChange, embedded = false }: { ref?: Ref<DiagnosticsHandle>; onSessionChange?: (signedIn: boolean) => void; embedded?: boolean }) {
  const [access, setAccess] = useState<Access>({ kind: 'signed-out' });
  const [credential, setCredential] = useState(''), [error, setError] = useState<string | null>(null), [busy, setBusy] = useState(false);
  const epoch = useRef(0);
  useEffect(() => () => { epoch.current += 1; }, []);
  function signOut() {
    epoch.current += 1; setAccess({ kind: 'signed-out' }); setCredential(''); setError(null); setBusy(false); onSessionChange?.(false);
  }
  useImperativeHandle(ref, () => ({ signOut }));
  function fail(reason: unknown) {
    if (reason instanceof DiagnosticsError && reason.kind !== 'unavailable') signOut();
    setError(reason instanceof DiagnosticsError ? reason.message : 'Diagnostics are unavailable. Reload to try again.');
  }
  async function signIn(event: FormEvent) {
    event.preventDefault(); const token = credential.trim(); if (!token || access.kind === 'loading') return;
    const at = ++epoch.current; setAccess({ kind: 'loading' }); setCredential(''); setError(null);
    try { const view = await getDiagnostics(token); if (at === epoch.current) { setAccess({ kind: 'ready', token, view }); onSessionChange?.(true); } }
    catch (reason) { if (at === epoch.current) { setAccess({ kind: 'signed-out' }); fail(reason); } }
  }
  async function reload() {
    if (access.kind !== 'ready' || busy) return;
    const at = epoch.current; setBusy(true); setError(null);
    try { const view = await getDiagnostics(access.token); if (at === epoch.current) setAccess({ ...access, view }); }
    catch (reason) { if (at === epoch.current) fail(reason); }
    finally { if (at === epoch.current) setBusy(false); }
  }
  return <div className="diagnostics-panel">
    <div className="diagnostics-heading"><div><p className="diagnostics-eyebrow">Owner operations</p><h1>Connection diagnostics</h1><p>Review setup and observed provider failures without exposing credentials or caller content.</p></div>
      {!embedded && access.kind !== 'signed-out' && <button type="button" onClick={signOut}>Sign out</button>}</div>
    {error && <p className="diagnostics-error" role="alert">{error}{access.kind === 'ready' ? ' The evidence below is from the previous fetch; it has not been refreshed.' : ''}</p>}
    {access.kind === 'ready' ? <><div className="diagnostics-actions"><button type="button" onClick={reload} disabled={busy}>{busy ? 'Refreshing…' : 'Refresh diagnostics'}</button><span role="status">{busy ? 'Refreshing saved evidence; no live probes.' : 'No live probes run on this page.'}</span></div><DiagnosticsEvidence view={access.view} /></> :
      <section className="diagnostics-login"><h2>Sign in to inspect diagnostics</h2><p>Use an active personal admin credential for this business.</p><form onSubmit={signIn}><label htmlFor="diagnostics-credential">Admin credential</label><input id="diagnostics-credential" type="password" autoComplete="off" spellCheck={false} required value={credential} onChange={(event) => setCredential(event.target.value)} disabled={access.kind === 'loading'} />
        <button disabled={access.kind === 'loading' || !credential.trim()}>{access.kind === 'loading' ? 'Checking access…' : 'Continue to diagnostics'}</button></form><p>Credentials stay in page memory and clear on sign-out.</p></section>}
  </div>;
}
