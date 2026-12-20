import { AgentConfigError, type AgentConfiguration, type AgentConfigView, type BusinessDetails } from "./agentConfigApi.ts";

type Tuning = Omit<AgentConfiguration, "workspace" | "blocked_connectors">;
export type AgentDraft = { [K in keyof Tuning]: K extends "voice_filler" ? boolean : string } & {
  workspace: BusinessDetails; servicesText: string; blocked_connectors: string[];
};

export function draftFor(view: AgentConfigView): AgentDraft {
  const value = view.configuration;
  const mismatched = value.workspace !== null && value.workspace.industry !== view.business_profile;
  const workspace = mismatched ? view.setup?.business_defaults : value.workspace ?? view.setup?.business_defaults;
  if (!workspace) throw new AgentConfigError("unavailable", "Business setup is unavailable on this server. Reload after updating the backend.");
  const available = view.setup?.use_cases.find((c) => c.id === workspace.use_case)?.available;
  const useCase = available === false ? "front_desk" : workspace.use_case;
  return { greeting: mismatched ? "" : value.greeting ?? "", agent_model: value.agent_model, cartesia_voice_id: value.cartesia_voice_id,
    voice_filler: value.voice_filler, voice_idle_timeout_seconds: String(value.voice_idle_timeout_seconds),
    turn_end_grace_ms: String(value.turn_end_grace_ms), turn_end_grace_connector_ms: String(value.turn_end_grace_connector_ms),
    deepgram_eot_threshold: value.deepgram_eot_threshold === null ? "" : String(value.deepgram_eot_threshold),
    deepgram_eot_timeout_ms: value.deepgram_eot_timeout_ms === null ? "" : String(value.deepgram_eot_timeout_ms),
    workspace: { ...workspace, use_case: useCase, services: [...workspace.services] }, servicesText: workspace.services.join("\n"),
    blocked_connectors: [...value.blocked_connectors] };
}

function numeric(value: string): number {
  if (!value.trim() || !Number.isFinite(Number(value))) throw new AgentConfigError("invalid", "Review the numbers in Voice & AI before saving.");
  return Number(value);
}

export function configurationFor(value: AgentDraft): AgentConfiguration {
  if (!value.workspace.name.trim()) throw new AgentConfigError("invalid", "Enter your business name in Business details.");
  let website = value.workspace.website.trim();
  if (website && !/^https?:\/\//i.test(website)) website = "https://" + website;
  if (website) {
    try { const parsed = new URL(website); if (parsed.username || parsed.password || parsed.search || parsed.hash) throw new Error(); }
    catch { throw new AgentConfigError("invalid", "Enter a public website without account details or query parameters."); }
  }
  const services = [...new Set(value.servicesText.split("\n").map((s) => s.trim()).filter(Boolean))];
  if (services.length > 12 || services.some((s) => s.length > 80)) throw new AgentConfigError("invalid", "Add up to 12 services, each under 80 characters.");
  return { greeting: value.greeting.trim() || null, agent_model: value.agent_model.trim(),
    cartesia_voice_id: value.cartesia_voice_id.trim(), voice_filler: value.voice_filler,
    voice_idle_timeout_seconds: numeric(value.voice_idle_timeout_seconds), turn_end_grace_ms: numeric(value.turn_end_grace_ms),
    turn_end_grace_connector_ms: numeric(value.turn_end_grace_connector_ms),
    deepgram_eot_threshold: value.deepgram_eot_threshold === "" ? null : numeric(value.deepgram_eot_threshold),
    deepgram_eot_timeout_ms: value.deepgram_eot_timeout_ms === "" ? null : numeric(value.deepgram_eot_timeout_ms),
    workspace: { ...value.workspace, name: value.workspace.name.trim(), website, services },
    blocked_connectors: [...new Set(value.blocked_connectors)].sort() };
}

export function dirtyDraft(draft: AgentDraft, view: AgentConfigView): boolean {
  const saved = view.configuration.workspace;
  const resetNeeded = saved !== null && (saved.industry !== view.business_profile || view.setup?.use_cases.some((c) => c.id === saved.use_case && !c.available));
  return saved === null || Boolean(resetNeeded) || JSON.stringify(draft) !== JSON.stringify(draftFor(view));
}
