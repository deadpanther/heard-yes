"use client";

import { useEffect, useRef, useState } from 'react';
import { AgentConfigError } from '@/lib/agentConfigApi';
import { configurationFor, type AgentDraft } from '@/lib/agentSetupForm';
import { previewAgentConfig, type ConfigurationPreview } from '@/lib/agentPreviewApi';
import './configuration-preview.css';

type PreviewState = { kind: 'idle' } | { kind: 'running' } |
  { kind: 'ready'; signature: string; result: ConfigurationPreview } | { kind: 'error'; message: string };

export function PreviewResults({ result }: { result: ConfigurationPreview }) {
  return <div className="configuration-preview-results">
    <p className="admin-help">Checked {new Date(result.checked_at).toLocaleString()} against saved revision {result.base_revision}, using your draft.</p>
    <p className="preview-limits">{result.limitations}</p>
    {result.warnings.map((message) => <p key={message} className="preview-warning">{message}</p>)}
    <details><summary>Scripted welcome</summary><p>{result.greeting}</p></details>
    <ul>{result.scenarios.map((scenario) => <li key={scenario.id}>
      <div className="preview-scenario-title"><h3>{scenario.label}</h3><span className={`preview-outcome ${scenario.status}`}>{scenario.status === 'passed' ? 'Script passed' : 'Needs attention'}</span></div>
      <p>{scenario.summary}</p><p className="admin-help">{scenario.action}</p>
      <details><summary>View synthetic conversation</summary><ol className="preview-transcript">{scenario.transcript.map((line, index) => <li key={index}><strong>{line.speaker === 'caller' ? 'Synthetic caller' : 'Scripted assistant'}</strong><p>{line.text}</p></li>)}</ol>
        <p className="admin-help">Conversation tools: {scenario.tools.length ? scenario.tools.join(', ') : 'Code-directed staff handoff'}</p></details>
    </li>)}</ul>
  </div>;
}

export function ConfigurationPreviewPanel({ token, revision, draft, blocked, activity, failed }: {
  token: string; revision: number; draft: AgentDraft; blocked: boolean; activity: (busy: boolean) => void; failed: (error: unknown) => void;
}) {
  const [state, setState] = useState<PreviewState>({ kind: 'idle' });
  const epoch = useRef(0);
  useEffect(() => () => { epoch.current += 1; }, []);
  const signature = JSON.stringify({ revision, draft });
  async function run() {
    if (blocked || state.kind === 'running') return;
    const at = epoch.current;
    setState({ kind: 'running' }); activity(true);
    try {
      const result = await previewAgentConfig(token, { base_revision: revision, configuration: configurationFor(draft) });
      if (at === epoch.current) setState({ kind: 'ready', signature, result });
    } catch (error) {
      if (at === epoch.current) {
        setState({ kind: 'error', message: error instanceof AgentConfigError ? error.message : 'Synthetic preview could not finish. No setup was published.' });
        failed(error);
      }
    } finally { activity(false); }
  }
  return <section className="admin-card setup-section configuration-preview" aria-labelledby="preview-title" aria-busy={state.kind === 'running'}>
    <h2 id="preview-title">Try this draft before publishing</h2>
    <p className="setup-lead">Run three scripted scenarios using disposable sample records: public information, an opening and a staff handoff. Your unsaved settings are used.</p>
    <button type="button" className="admin-secondary" disabled={blocked || state.kind === 'running'} onClick={run}>{state.kind === 'running' ? 'Running synthetic preview…' : 'Run draft preview'}</button>
    {state.kind === 'running' && <p role="status" className="admin-help">Running local conversation tools. No live model or external system is contacted.</p>}
    {state.kind === 'error' && <p role="alert" className="preview-warning">{state.message}</p>}
    {state.kind === 'ready' && (state.signature === signature ? <div role="status"><PreviewResults result={state.result} /></div> :
      <p role="status" className="preview-warning">Your draft changed after this preview. Run it again to check the current draft.</p>)}
    {state.kind === 'idle' && <p className="admin-help">Scripted preview does not validate live models, voice, vendor EHR, external delivery or clinical safety.</p>}
  </section>;
}
