import { Icon } from "@/components/Icon";
import type { AgentConfigView } from "@/lib/agentConfigApi";
import type { AgentDraft } from "@/lib/agentSetupForm";

const PACING = [
  { label: "Quick", description: "Short pauses for brisk conversations", grace: "400", connector: "1200" },
  { label: "Balanced", description: "A natural pause for most visitors", grace: "800", connector: "1800" },
  { label: "Patient", description: "More time to finish a thought", grace: "1500", connector: "3000" },
];

export function VoiceSetup({ draft, view, busy, change }: { draft: AgentDraft; view: AgentConfigView; busy: boolean; change: <K extends keyof AgentDraft>(field: K, value: AgentDraft[K]) => void }) {
  return <>
    <section className="admin-card setup-section"><p className="admin-eyebrow">3 · Voice & AI</p><h2>How should the conversation feel?</h2>
      <p className="setup-lead">Start with the welcome and pacing. Technical model and voice settings are available below.</p>
      <label htmlFor="admin-greeting">Welcome message <span>Optional</span></label><textarea id="admin-greeting" rows={3} maxLength={600} value={draft.greeting} disabled={busy} onChange={(e) => change("greeting", e.target.value)} placeholder={`Leave empty for a welcome using ${draft.workspace.name || "your business name"}.`} />
      <p className="admin-help">Used for browser conversations and incoming calls. Outgoing calls keep their identity-check greeting.</p>
      <label>Conversation pace</label><div className="pacing-options">{PACING.map((preset) => <button key={preset.label} type="button" disabled={busy}
        aria-pressed={draft.turn_end_grace_ms === preset.grace && draft.turn_end_grace_connector_ms === preset.connector}
        onClick={() => { change("turn_end_grace_ms", preset.grace); change("turn_end_grace_connector_ms", preset.connector); }}>
        <strong>{preset.label}</strong><small>{preset.description}</small></button>)}</div>
      <label className="admin-toggle" htmlFor="admin-filler"><span><strong>Reassure visitors while working</strong><small>Say a brief “One moment” when a response needs more work.</small></span><input id="admin-filler" type="checkbox" checked={draft.voice_filler} disabled={busy} onChange={(e) => change("voice_filler", e.target.checked)} /></label>
      <div className="setup-speech-status"><Icon name="mic" /><div><strong>{view.services.voice_input ? "Speech input configured" : "Speech input needs server setup"}</strong><small>{view.services.voice_output ? "Speech output configured" : "Provider speech output is not configured; browser fallback may be available."}</small></div></div>
      <p className="admin-help">Configuration indicates credential presence. It does not verify provider access or available credits.</p>
    </section>
    <section className="admin-card setup-section"><details className="setup-technical"><summary>Advanced voice and model settings</summary>
      <label htmlFor="admin-model">Default model <span>provider:model</span></label><input id="admin-model" value={draft.agent_model} required maxLength={128} disabled={busy} onChange={(e) => change("agent_model", e.target.value)} />
      <p className="admin-help">Only providers configured on the server can be selected. Role overrides stay server-managed.</p>
      <label htmlFor="admin-voice">Cartesia voice ID</label><input id="admin-voice" value={draft.cartesia_voice_id} required maxLength={36} disabled={busy} onChange={(e) => change("cartesia_voice_id", e.target.value)} />
      <p className="admin-help">Use a voice UUID available to your Cartesia account. Provider credentials are managed on the server.</p>
      <div className="admin-fields"><div><label htmlFor="admin-idle">Idle timeout <span>seconds</span></label><input id="admin-idle" type="number" min="0.1" max="86400" step="any" required value={draft.voice_idle_timeout_seconds} disabled={busy} onChange={(e) => change("voice_idle_timeout_seconds", e.target.value)} /></div>
        <div><label htmlFor="admin-grace">Pause after speech <span>ms</span></label><input id="admin-grace" type="number" min="0" max="60000" required value={draft.turn_end_grace_ms} disabled={busy} onChange={(e) => change("turn_end_grace_ms", e.target.value)} /></div>
        <div><label htmlFor="admin-connector">Pause after “and” or “so” <span>ms</span></label><input id="admin-connector" type="number" min="0" max="60000" required value={draft.turn_end_grace_connector_ms} disabled={busy} onChange={(e) => change("turn_end_grace_connector_ms", e.target.value)} /></div>
        <div><label htmlFor="admin-eot">End-of-turn confidence</label><input id="admin-eot" type="number" min="0.5" max="1" step="0.01" placeholder="Provider default" value={draft.deepgram_eot_threshold} disabled={busy} onChange={(e) => change("deepgram_eot_threshold", e.target.value)} /></div>
        <div><label htmlFor="admin-eot-timeout">End-of-turn timeout <span>ms</span></label><input id="admin-eot-timeout" type="number" min="500" max="60000" placeholder="Provider default" value={draft.deepgram_eot_timeout_ms} disabled={busy} onChange={(e) => change("deepgram_eot_timeout_ms", e.target.value)} /></div></div>
      <div className="admin-server-facts"><span>Transcription <strong>{view.readonly.deepgram_model}</strong></span><span>Speech engine <strong>{view.readonly.cartesia_model}</strong></span><span>Model effort <strong>{view.readonly.agent_effort}</strong></span></div>
      <details className="admin-advanced"><summary>Effective role models · read only</summary><ul className="admin-models">{view.effective_models.map((model) => <li key={model.role}><span>{model.role}</span><code>{model.spec}</code><small>{model.inherited ? "Default model" : "Server override"}</small></li>)}</ul></details>
    </details></section>
  </>;
}
