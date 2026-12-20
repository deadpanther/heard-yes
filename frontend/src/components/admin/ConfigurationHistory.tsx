"use client";

import { useEffect, useRef, useState } from 'react';
import { AgentConfigError, type AgentConfigView } from '@/lib/agentConfigApi';
import { configurationChanges, getConfigurationHistory, getConfigurationSnapshot, restoreAgentConfig,
  type RevisionMetadata, type RevisionSnapshot } from '@/lib/agentPreviewApi';
import { SetupDialog } from './SetupDialog';
import './configuration-preview.css';

type Selection = { kind: 'none' } | { kind: 'loading' } | { kind: 'ready'; snapshot: RevisionSnapshot };

export function RestoreConfirmation({ snapshot, view, dirty, busy, confirm, close }: {
  snapshot: RevisionSnapshot; view: AgentConfigView; dirty: boolean; busy: boolean; confirm: () => void; close: () => void;
}) {
  const changes = configurationChanges(view.configuration, snapshot.configuration);
  return <><h2 id="restore-title">Restore revision {snapshot.revision} as a new revision?</h2>
    <p className="setup-lead">This publishes revision {view.revision + 1} using revision {snapshot.revision}’s settings. Existing conversations keep their saved setup. Restored connection restrictions apply to subsequent dispatches.</p>
    {dirty && <p className="preview-warning">Your current unpublished draft will be replaced after restoration.</p>}
    {changes.length ? <dl className="configuration-changes">{changes.map((change) => <div key={change.label}><dt>{change.label}</dt><dd><span>Current: {change.before}</span><span>Restore: {change.after}</span></dd></div>)}</dl> :
      <p className="admin-help">These settings match the current saved setup. Restoring still creates a new audited revision.</p>}
    <p className="admin-help">Old snapshots are preserved. Current validation, active-admin access and base-revision checks apply.</p>
    <div className="setup-dialog-actions"><button type="button" className="admin-secondary" disabled={busy} onClick={close}>Cancel</button><button type="button" className="admin-primary" disabled={busy} onClick={confirm}>{busy ? 'Restoring…' : 'Restore as new revision'}</button></div>
  </>;
}

export function ConfigurationHistory({ token, view, dirty, blocked, activity, restored, failed }: {
  token: string; view: AgentConfigView; dirty: boolean; blocked: boolean; activity: (busy: boolean) => void;
  restored: (view: AgentConfigView) => void; failed: (error: unknown) => void;
}) {
  const [selection, setSelection] = useState<Selection>({ kind: 'none' });
  const [history, setHistory] = useState<{ revisions: RevisionMetadata[]; next: number | null } | null>(null);
  const [busy, setBusy] = useState(false), [message, setMessage] = useState<string | null>(null);
  const epoch = useRef(0);
  useEffect(() => () => { epoch.current += 1; }, []);
  function fail(error: unknown) {
    setMessage(error instanceof AgentConfigError ? error.message : 'Revision history is unavailable. Reload to try again.'); failed(error);
  }
  async function loadMore() {
    if (blocked || busy) return;
    const at = epoch.current; setBusy(true); activity(true); setMessage(null);
    try {
      const page = await getConfigurationHistory(token, history?.next ?? undefined);
      if (at === epoch.current) setHistory({ revisions: [...(history?.revisions ?? []), ...page.revisions], next: page.next_before_revision });
    } catch (error) { if (at === epoch.current) fail(error); }
    finally { if (at === epoch.current) setBusy(false); activity(false); }
  }
  async function select(revision: number) {
    if (blocked || busy) return;
    const at = epoch.current; setSelection({ kind: 'loading' }); setBusy(true); activity(true); setMessage(null);
    try { const snapshot = await getConfigurationSnapshot(token, revision); if (at === epoch.current) setSelection({ kind: 'ready', snapshot }); }
    catch (error) { if (at === epoch.current) { setSelection({ kind: 'none' }); fail(error); } }
    finally { if (at === epoch.current) setBusy(false); activity(false); }
  }
  async function restore() {
    if (blocked || busy || selection.kind !== 'ready') return;
    const at = epoch.current; setBusy(true); activity(true); setMessage(null);
    try {
      const next = await restoreAgentConfig(token, { base_revision: view.revision, source_revision: selection.snapshot.revision });
      if (at === epoch.current) { setSelection({ kind: 'none' }); setHistory(null); restored(next); }
    } catch (error) { if (at === epoch.current) { setSelection({ kind: 'none' }); fail(error); } }
    finally { if (at === epoch.current) setBusy(false); activity(false); }
  }
  const revisions = history?.revisions ?? view.history;
  return <section className="admin-card setup-section configuration-preview" aria-labelledby="history-title">
    <h2 id="history-title">Configuration history</h2><p className="admin-help">Review a saved revision and its changes before restoring it. A restore always creates a new revision.</p>
    {message && <p className="preview-warning" role="alert">{message}</p>}
    {selection.kind === 'loading' && <p role="status" className="admin-help">Loading the selected revision…</p>}
    {revisions.length ? <ol className="configuration-history">{revisions.map((item) => <li key={item.revision}><div><strong>Revision {item.revision}{item.revision === view.revision ? ' · current' : ''}</strong><small>{new Date(item.saved_at).toLocaleString()} · {item.saved_by}</small></div>
      <button type="button" className="admin-secondary" disabled={blocked || busy || item.revision === view.revision} onClick={() => select(item.revision)} aria-label={`Review revision ${item.revision}`}>Review restore</button></li>)}</ol> : <p className="admin-help">Your first saved setup will appear here.</p>}
    {(!history || history.next !== null) && view.history.length > 0 && <button type="button" className="admin-secondary" disabled={blocked || busy} onClick={loadMore}>{history ? 'Load older revisions' : 'Browse revision history'}</button>}
    {selection.kind === 'ready' && <SetupDialog titleId="restore-title" close={() => { if (!busy) setSelection({ kind: 'none' }); }}><RestoreConfirmation snapshot={selection.snapshot} view={view} dirty={dirty} busy={busy || blocked} confirm={restore} close={() => setSelection({ kind: 'none' })} /></SetupDialog>}
  </section>;
}
