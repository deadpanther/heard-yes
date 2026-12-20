export type ProviderOutcome = 'success' | 'missing_settings' | 'rejected_credentials' | 'credit_quota_exhausted' |
  'rate_limited' | 'unavailable_model' | 'timeout_network' | 'unknown_failure';
export type ConfigurationCheck = {
  id: string; label: string; status: 'configured' | 'missing_settings' | 'disabled' | 'scripted' | 'invalid';
  evidence: 'configuration_only'; action: string;
};
export type DiagnosticsView = {
  checked_at: string; revision: number; scope: 'process_local' | 'stored'; process_started_at: string; observation_limit: number;
  checks: ConfigurationCheck[]; observations: {
    provider: 'openai' | 'anthropic'; operation: 'complete' | 'structured'; outcome: ProviderOutcome;
    observed_at: string; matches_current_model: boolean;
  }[]; limitations: string;
};
export class DiagnosticsError extends Error {
  readonly kind: 'unauthorized' | 'forbidden' | 'unavailable';
  constructor(kind: DiagnosticsError['kind'], message: string) { super(message); this.name = 'DiagnosticsError'; this.kind = kind; }
}
const malformed = () => new DiagnosticsError('unavailable', 'Diagnostics could not be read. Reload to try again.');
function isRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}
function row(value: unknown): Record<string, unknown> {
  if (!isRecord(value)) throw malformed(); return value;
}
function text(value: unknown): string { if (typeof value !== 'string') throw malformed(); return value; }
function integer(value: unknown): number {
  if (typeof value !== 'number' || !Number.isSafeInteger(value) || value < 0) throw malformed(); return value;
}
function timestamp(value: unknown): string {
  const v = text(value); if (!Number.isFinite(Date.parse(v))) throw malformed(); return v;
}
function list<T>(value: unknown, parse: (item: unknown) => T): T[] {
  if (!Array.isArray(value) || value.length > 100) throw malformed(); return value.map(parse);
}
function outcome(value: unknown): ProviderOutcome {
  switch (value) {
    case 'success': case 'missing_settings': case 'rejected_credentials': case 'credit_quota_exhausted':
    case 'rate_limited': case 'unavailable_model': case 'timeout_network': case 'unknown_failure': return value;
    default: throw malformed();
  }
}
export function parseDiagnostics(value: unknown): DiagnosticsView {
  const v = row(value);
  if ((v.scope !== 'process_local' && v.scope !== 'stored') || v.observation_limit !== 100) throw malformed();
  return { checked_at: timestamp(v.checked_at), revision: integer(v.revision), scope: v.scope,
    process_started_at: timestamp(v.process_started_at), observation_limit: v.observation_limit, limitations: text(v.limitations),
    checks: list(v.checks, (value): ConfigurationCheck => {
      const c = row(value);
      if (c.evidence !== 'configuration_only' || (c.status !== 'configured' && c.status !== 'missing_settings' && c.status !== 'disabled' && c.status !== 'scripted' && c.status !== 'invalid')) throw malformed();
      return { id: text(c.id), label: text(c.label), status: c.status, evidence: c.evidence, action: text(c.action) };
    }),
    observations: list(v.observations, (value) => {
      const o = row(value);
      if ((o.provider !== 'openai' && o.provider !== 'anthropic') || (o.operation !== 'complete' && o.operation !== 'structured') || typeof o.matches_current_model !== 'boolean') throw malformed();
      return { provider: o.provider, operation: o.operation, outcome: outcome(o.outcome), observed_at: timestamp(o.observed_at), matches_current_model: o.matches_current_model };
    }),
  };
}
export async function getDiagnostics(token: string): Promise<DiagnosticsView> {
  let response: Response;
  try { response = await fetch('/api/staff/diagnostics', { cache: 'no-store', signal: AbortSignal.timeout(15_000), headers: { Authorization: `Bearer ${token}` } }); }
  catch { throw new DiagnosticsError('unavailable', 'We couldn’t reach diagnostics. Reload to try again.'); }
  if (response.status === 401 || response.status === 404) throw new DiagnosticsError('unauthorized', 'That admin credential was not accepted. Sign in again.');
  if (response.status === 403) throw new DiagnosticsError('forbidden', 'Diagnostics require an active personal admin identity.');
  if (!response.ok) throw new DiagnosticsError('unavailable', 'Diagnostics are temporarily unavailable. Reload to try again.');
  try { return parseDiagnostics(await response.json()); } catch { throw malformed(); }
}

export const providerOutcomes = {
  success: { label: 'Call succeeded', action: 'This call succeeded at the time shown. It does not verify future availability.' },
  missing_settings: { label: 'Missing settings', action: 'Ask your operator to complete model-provider settings.' },
  rejected_credentials: { label: 'Credentials rejected', action: 'Ask your operator to review the provider credential and account permissions.' },
  credit_quota_exhausted: { label: 'Credit or quota exhausted', action: 'Review provider billing, available credit and account quota before using live conversations.' },
  rate_limited: { label: 'Rate limited', action: 'Reduce concurrent requests or review the provider rate allowance; try later.' },
  unavailable_model: { label: 'Model unavailable', action: 'Review the selected model and the account’s access to it in Voice & AI.' },
  timeout_network: { label: 'Timeout or network failure', action: 'Ask your operator to inspect provider status and server connectivity.' },
  unknown_failure: { label: 'Unknown provider failure', action: 'Ask your operator to investigate. Provider error details are deliberately excluded.' },
} satisfies Record<ProviderOutcome, { label: string; action: string }>;
