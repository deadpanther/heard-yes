export type BusinessDetails = {
  industry: string; name: string; use_case: string; description: string; website: string;
  phone: string; email: string; address: string; hours: string; knowledge: string; services: string[];
};
export type DomainChoice = { id: string; label: string; description: string; booking_scope: string };
export type UseCaseChoice = { id: string; label: string; description: string; available: boolean };
export type ConnectionChoice = {
  id: string; name: string; description: string; sandbox: boolean; permissions: string[];
  data_categories: string[]; destinations: string[]; category: string; supported: boolean;
  setup_fields: string[]; setup_help: string; server_configured: boolean; workspace_enabled: boolean;
};
export type SetupMetadata = {
  domains: DomainChoice[]; use_cases: UseCaseChoice[]; business_defaults: BusinessDetails;
  connectors: ConnectionChoice[]; booking_source: string;
  welcome_template?: string;
};

export type AgentConfiguration = {
  greeting: string | null;
  agent_model: string;
  cartesia_voice_id: string;
  voice_idle_timeout_seconds: number;
  voice_filler: boolean;
  turn_end_grace_ms: number;
  turn_end_grace_connector_ms: number;
  deepgram_eot_threshold: number | null;
  deepgram_eot_timeout_ms: number | null;
  workspace: BusinessDetails | null;
  blocked_connectors: string[];
};

export type AgentConfigView = {
  revision: number;
  configuration: AgentConfiguration;
  business_profile: string;
  updated_by: string | null;
  updated_at: string | null;
  effective_models: { role: string; spec: string; inherited: boolean }[];
  providers: { id: string; configured: boolean }[];
  services: { voice_input: boolean; voice_output: boolean };
  readonly: { deepgram_model: string; cartesia_model: string; agent_effort: string; openai_reasoning_effort: string | null };
  validation_issues: string[];
  history: { revision: number; saved_by: string; saved_at: string }[];
  applies_to: "new_conversations";
  setup?: SetupMetadata;
};

export class AgentConfigError extends Error {
  readonly kind: "unauthorized" | "forbidden" | "unavailable" | "conflict" | "invalid";
  constructor(kind: AgentConfigError["kind"], message: string) {
    super(message);
    this.kind = kind;
    this.name = "AgentConfigError";
  }
}

const malformed = () => new AgentConfigError("unavailable", "The server returned an unreadable configuration.");
function isRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}
function record(value: unknown): Record<string, unknown> {
  if (!isRecord(value)) throw malformed();
  return value;
}
function text(value: unknown): string {
  if (typeof value !== "string") throw malformed();
  return value;
}
function number(value: unknown): number {
  if (typeof value !== "number" || !Number.isFinite(value)) throw malformed();
  return value;
}
function integer(value: unknown): number {
  const n = number(value);
  if (!Number.isSafeInteger(n) || n < 0) throw malformed();
  return n;
}
function boolean(value: unknown): boolean {
  if (typeof value !== "boolean") throw malformed();
  return value;
}
const optionalText = (value: unknown) => value === null ? null : text(value);
const optionalNumber = (value: unknown) => value === null ? null : number(value);
function list<T>(value: unknown, parse: (item: unknown) => T): T[] {
  if (!Array.isArray(value)) throw malformed();
  return value.map(parse);
}

export function parseBusinessDetails(value: unknown): BusinessDetails {
  const row = record(value);
  return { industry: text(row.industry), name: text(row.name), use_case: text(row.use_case),
    description: text(row.description), website: text(row.website), phone: text(row.phone),
    email: text(row.email), address: text(row.address), hours: text(row.hours), knowledge: text(row.knowledge),
    services: list(row.services, text) };
}

function parseSetup(value: unknown): SetupMetadata {
  const row = record(value);
  return {
    domains: list(row.domains, (item) => { const d = record(item); return { id: text(d.id), label: text(d.label), description: text(d.description), booking_scope: text(d.booking_scope) }; }),
    use_cases: list(row.use_cases, (item) => { const c = record(item); return { id: text(c.id), label: text(c.label), description: text(c.description), available: boolean(c.available) }; }),
    business_defaults: parseBusinessDetails(row.business_defaults), booking_source: text(row.booking_source),
    ...(row.welcome_template === undefined ? {} : { welcome_template: text(row.welcome_template) }),
    connectors: list(row.connectors, (item) => { const c = record(item); return {
      id: text(c.id), name: text(c.name), description: text(c.description), sandbox: boolean(c.sandbox),
      permissions: list(c.permissions, text), data_categories: list(c.data_categories, text), destinations: list(c.destinations, text),
      category: text(c.category), supported: boolean(c.supported), setup_fields: list(c.setup_fields, text),
      setup_help: text(c.setup_help), server_configured: boolean(c.server_configured), workspace_enabled: boolean(c.workspace_enabled),
    }; }),
  };
}

export function parseAgentConfig(value: unknown): AgentConfigView {
  const root = record(value), fixed = record(root.readonly), services = record(root.services);
  if (root.applies_to !== "new_conversations") throw malformed();
  return {
    revision: integer(root.revision), business_profile: text(root.business_profile),
    updated_by: optionalText(root.updated_by), updated_at: optionalText(root.updated_at),
    configuration: parseAgentConfiguration(root.configuration),
    effective_models: list(root.effective_models, (item) => {
      const row = record(item);
      return { role: text(row.role), spec: text(row.spec), inherited: boolean(row.inherited) };
    }),
    providers: Object.entries(record(root.providers)).map(([id, configured]) => ({ id, configured: boolean(configured) })),
    services: { voice_input: boolean(services.voice_input), voice_output: boolean(services.voice_output) },
    readonly: { deepgram_model: text(fixed.deepgram_model), cartesia_model: text(fixed.cartesia_model),
      agent_effort: text(fixed.agent_effort), openai_reasoning_effort: optionalText(fixed.openai_reasoning_effort) },
    validation_issues: list(root.validation_issues, text),
    history: list(root.history, (item) => {
      const row = record(item);
      return { revision: integer(row.revision), saved_by: text(row.saved_by), saved_at: text(row.saved_at) };
    }),
    applies_to: "new_conversations",
    ...(root.setup === undefined ? {} : { setup: parseSetup(root.setup) }),
  };
}

export function parseAgentConfiguration(value: unknown): AgentConfiguration {
  const config = record(value);
  return {
    greeting: optionalText(config.greeting), agent_model: text(config.agent_model),
    cartesia_voice_id: text(config.cartesia_voice_id), voice_idle_timeout_seconds: number(config.voice_idle_timeout_seconds),
    voice_filler: boolean(config.voice_filler), turn_end_grace_ms: integer(config.turn_end_grace_ms),
    turn_end_grace_connector_ms: integer(config.turn_end_grace_connector_ms),
    deepgram_eot_threshold: optionalNumber(config.deepgram_eot_threshold),
    deepgram_eot_timeout_ms: optionalNumber(config.deepgram_eot_timeout_ms),
    workspace: config.workspace === null || config.workspace === undefined ? null : parseBusinessDetails(config.workspace),
    blocked_connectors: config.blocked_connectors === undefined ? [] : list(config.blocked_connectors, text),
  };
}

export type CandidateConfiguration = { base_revision: number; configuration: AgentConfiguration };
export type RestoreConfiguration = { base_revision: number; source_revision: number };

export async function configurationResponse(token: string, path: string, body?: CandidateConfiguration | RestoreConfiguration): Promise<Response> {
  const preview = path.endsWith('/preview');
  let response: Response;
  try {
    response = await fetch(path, {
      method: body ? "POST" : "GET", cache: "no-store", signal: AbortSignal.timeout(15_000),
      headers: { Authorization: `Bearer ${token}`, ...(body ? { "Content-Type": "application/json" } : {}) },
      ...(body ? { body: JSON.stringify(body) } : {}),
    });
  } catch {
    throw new AgentConfigError("unavailable", preview ? "We couldn’t reach synthetic preview. No setup was published." : "We couldn’t reach the server. Your changes have not been confirmed.");
  }
  if (response.status === 401) throw new AgentConfigError("unauthorized", "That admin credential was not accepted. Sign in again.");
  if (response.status === 404) throw new AgentConfigError(path.includes('/revisions/') ? "invalid" : "unauthorized", path.includes('/revisions/') ? "That revision is unavailable. Reload configuration history." : "Admin access is unavailable for this business.");
  if (response.status === 403) throw new AgentConfigError("forbidden", "This view requires an active admin identity.");
  if (response.status === 409) throw new AgentConfigError("conflict", "Another admin saved a newer revision. Your edits are still here; reload the latest values before previewing, saving or restoring.");
  if (response.status === 422) throw new AgentConfigError("invalid", preview ? "Review the guided business details and Voice & AI fields before previewing. The draft must match this workspace’s business type." : "Check the field values and make sure the selected model provider is configured on the server.");
  if (!response.ok) throw new AgentConfigError("unavailable", preview ? "Synthetic preview could not finish. No setup was published. Ask your operator to inspect the preview runtime, then reload to try again." : body ? "The save result could not be confirmed. Reload to verify the current revision before trying again." : "Configuration is unavailable. Reload before trying again.");
  return response;
}

async function request(token: string, body?: { base_revision: number; configuration: AgentConfiguration }): Promise<AgentConfigView> {
  const response = await configurationResponse(token, '/api/staff/agent-config', body);
  try { return parseAgentConfig(await response.json()); }
  catch { throw malformed(); }
}

export const getAgentConfig = (token: string) => request(token);
export const saveAgentConfig = (token: string, body: { base_revision: number; configuration: AgentConfiguration }) => request(token, body);

export async function downloadBusinessPlan(token: string, value: { industry: string; name: string; hostname: string; timezone: string }): Promise<Blob> {
  const query = new URLSearchParams(value);
  const response = await configurationResponse(token, '/api/staff/agent-config/deployment?' + query.toString());
  if (!response.headers.get('content-type')?.includes('application/zip')) throw malformed();
  return response.blob();
}
