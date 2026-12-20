import { AgentConfigError, configurationResponse, parseAgentConfig, parseAgentConfiguration,
  type AgentConfiguration, type AgentConfigView, type BusinessDetails, type CandidateConfiguration, type RestoreConfiguration } from './agentConfigApi.ts';

export type PreviewScenario = {
  id: 'public_information' | 'opening' | 'staff_handoff'; label: string;
  status: 'passed' | 'needs_attention'; summary: string; action: string;
  transcript: { speaker: string; text: string }[]; tools: string[];
};
export type ConfigurationPreview = {
  mode: 'scripted_synthetic'; base_revision: number; checked_at: string; greeting: string;
  scenarios: PreviewScenario[]; warnings: string[]; limitations: string;
};
export type RevisionMetadata = AgentConfigView['history'][number];
export type RevisionSnapshot = RevisionMetadata & { configuration: AgentConfiguration };
export type RevisionPage = { revisions: RevisionMetadata[]; next_before_revision: number | null };

const malformed = () => new AgentConfigError('unavailable', 'The server returned unreadable preview or history data. Reload before trying again.');
function isRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}
function row(value: unknown): Record<string, unknown> {
  if (!isRecord(value)) throw malformed();
  return value;
}
function text(value: unknown): string { if (typeof value !== 'string') throw malformed(); return value; }
function revision(value: unknown): number {
  if (typeof value !== 'number' || !Number.isSafeInteger(value) || value < 0) throw malformed(); return value;
}
function list<T>(value: unknown, parse: (item: unknown) => T): T[] {
  if (!Array.isArray(value) || value.length > 100) throw malformed(); return value.map(parse);
}
function metadata(value: unknown): RevisionMetadata {
  const v = row(value); return { revision: revision(v.revision), saved_by: text(v.saved_by), saved_at: text(v.saved_at) };
}
export function parsePreview(value: unknown): ConfigurationPreview {
  const v = row(value);
  if (v.mode !== 'scripted_synthetic') throw malformed();
  const scenarios = list(v.scenarios, (item): PreviewScenario => {
    const s = row(item);
    if (s.id !== 'public_information' && s.id !== 'opening' && s.id !== 'staff_handoff') throw malformed();
    if (s.status !== 'passed' && s.status !== 'needs_attention') throw malformed();
    return { id: s.id, label: text(s.label), status: s.status, summary: text(s.summary), action: text(s.action),
      transcript: list(s.transcript, (item) => { const t = row(item); return { speaker: text(t.speaker), text: text(t.text) }; }), tools: list(s.tools, text) };
  });
  if (scenarios.length !== 3 || new Set(scenarios.map((s) => s.id)).size !== 3) throw malformed();
  return { mode: v.mode, base_revision: revision(v.base_revision), checked_at: text(v.checked_at), greeting: text(v.greeting),
    scenarios, warnings: list(v.warnings, text), limitations: text(v.limitations) };
}
export function parseSnapshot(value: unknown): RevisionSnapshot {
  return { ...metadata(value), configuration: parseAgentConfiguration(row(value).configuration) };
}
export function parseRevisionPage(value: unknown): RevisionPage {
  const v = row(value);
  return { revisions: list(v.revisions, metadata), next_before_revision: v.next_before_revision === null ? null : revision(v.next_before_revision) };
}

export async function previewAgentConfig(token: string, body: CandidateConfiguration): Promise<ConfigurationPreview> {
  const response = await configurationResponse(token, '/api/staff/agent-config/preview', body);
  try { return parsePreview(await response.json()); } catch { throw malformed(); }
}
export async function getConfigurationSnapshot(token: string, sourceRevision: number): Promise<RevisionSnapshot> {
  const response = await configurationResponse(token, `/api/staff/agent-config/revisions/${revision(sourceRevision)}`);
  try { return parseSnapshot(await response.json()); } catch { throw malformed(); }
}
export async function getConfigurationHistory(token: string, beforeRevision?: number): Promise<RevisionPage> {
  const query = beforeRevision === undefined ? '' : `?before_revision=${revision(beforeRevision)}`;
  const response = await configurationResponse(token, '/api/staff/agent-config/history' + query);
  try { return parseRevisionPage(await response.json()); } catch { throw malformed(); }
}
export async function restoreAgentConfig(token: string, body: RestoreConfiguration): Promise<AgentConfigView> {
  const response = await configurationResponse(token, '/api/staff/agent-config/restore', body);
  try { return parseAgentConfig(await response.json()); } catch { throw malformed(); }
}

export function configurationChanges(current: AgentConfiguration, previous: AgentConfiguration): { label: string; before: string; after: string }[] {
  const changes: { label: string; before: string; after: string }[] = [];
  const format = (value: unknown) => value === null || value === '' ? 'Default / not provided' :
    Array.isArray(value) ? value.join(', ') || 'None' : typeof value === 'boolean' ? value ? 'On' : 'Off' : String(value);
  const field = (label: string, before: unknown, after: unknown) => {
    if (JSON.stringify(before) !== JSON.stringify(after)) changes.push({ label, before: format(before), after: format(after) });
  };
  const labels: [keyof Omit<AgentConfiguration, 'workspace'>, string][] = [
    ['greeting', 'Welcome'], ['agent_model', 'Model selection'], ['cartesia_voice_id', 'Voice selection'],
    ['voice_idle_timeout_seconds', 'Voice idle seconds'], ['voice_filler', 'Progress acknowledgement'],
    ['turn_end_grace_ms', 'Turn grace ms'], ['turn_end_grace_connector_ms', 'Connector turn grace ms'],
    ['deepgram_eot_threshold', 'Speech end threshold'], ['deepgram_eot_timeout_ms', 'Speech end timeout ms'],
    ['blocked_connectors', 'Turned-off connections'],
  ];
  for (const [key, label] of labels) field(label, current[key], previous[key]);
  const businessLabels: [keyof BusinessDetails, string][] = [
    ['industry', 'Business type'], ['name', 'Business name'], ['use_case', 'Purpose'], ['description', 'Description'],
    ['website', 'Website'], ['phone', 'Phone'], ['email', 'Email'], ['address', 'Public address'], ['hours', 'Public hours'],
    ['knowledge', 'Public knowledge'], ['services', 'Services'],
  ];
  for (const [key, label] of businessLabels) field(label, current.workspace?.[key] ?? null, previous.workspace?.[key] ?? null);
  return changes;
}
