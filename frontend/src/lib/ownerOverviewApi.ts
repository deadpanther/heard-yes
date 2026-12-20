import { StaffApiError } from "./staffApi.ts";

export type OwnerRole = "operator" | "nurse" | "clinician" | "admin";
export type AttentionItem = { id: string; label: string; status: string; href: string };
export type OverviewPanel = {
  status: "ready"; checked_at: string; action: string; href: string;
  metrics: { label: string; value: number }[]; items: AttentionItem[];
} | { status: "disabled" | "unavailable"; checked_at: string; action: string; href: string; message: string };
export type OwnerOverview = {
  actor: { id: string; role: OwnerRole; clinic_id: string }; automation_enabled: boolean;
  callbacks: OverviewPanel; workflows: OverviewPanel; delivery: OverviewPanel;
};
const bad = () => new StaffApiError("failed", "The overview response could not be read. Refresh to try again.");
const record = (v: unknown): v is Record<string, unknown> => typeof v === "object" && v !== null && !Array.isArray(v);
function text(v: unknown): string { if (typeof v !== "string" || !v.trim() || v.length > 1000) throw bad(); return v; }
function link(v: unknown): string {
  const path = text(v);
  if (!/^(\/staff(?:#callback=ESC-(?:M)?\d{1,9})?|\/workbench(?:#request=[a-zA-Z0-9_.:-]{1,200})?)$/.test(path)) throw bad();
  return path;
}
function parsePanel(v: unknown): OverviewPanel {
  if (!record(v)) throw bad();
  const checked_at = text(v.checked_at), action = text(v.action), href = link(v.href);
  if (Number.isNaN(Date.parse(checked_at))) throw bad();
  if (v.status === "disabled" || v.status === "unavailable")
    return { status: v.status, checked_at, action, href, message: text(v.message) };
  if (v.status !== "ready" || !Array.isArray(v.metrics) || !Array.isArray(v.items) || v.metrics.length > 10 || v.items.length > 5) throw bad();
  const metrics = v.metrics.map((m) => {
    if (!record(m) || typeof m.value !== "number" || !Number.isSafeInteger(m.value) || m.value < 0) throw bad();
    return { label: text(m.label), value: m.value };
  });
  const items = v.items.map((i) => {
    if (!record(i)) throw bad();
    return { id: text(i.id), label: text(i.label), status: text(i.status), href: link(i.href) };
  });
  return { status: "ready", checked_at, action, href, metrics, items };
}
export function parseOwnerOverview(v: unknown): OwnerOverview {
  if (!record(v) || !record(v.actor) || typeof v.automation_enabled !== "boolean") throw bad();
  const role = v.actor.role;
  if (role !== "operator" && role !== "nurse" && role !== "clinician" && role !== "admin") throw bad();
  return { actor: { id: text(v.actor.id), role, clinic_id: text(v.actor.clinic_id) },
    automation_enabled: v.automation_enabled, callbacks: parsePanel(v.callbacks), workflows: parsePanel(v.workflows), delivery: parsePanel(v.delivery) };
}
export async function getOwnerOverview(token: string): Promise<OwnerOverview> {
  let response: Response;
  try {
    response = await fetch('/api/staff/overview', { cache: 'no-store', redirect: 'error', credentials: 'omit',
      headers: { Authorization: `Bearer ${token}` }, signal: AbortSignal.timeout(20_000) });
  } catch { throw new StaffApiError('unreachable', 'The overview could not reach the server. Refresh to try again.'); }
  if (response.status === 401) throw new StaffApiError('unauthorized', 'Your staff credential was not accepted. Sign in again.');
  if (response.status === 403) throw new StaffApiError('forbidden', 'An operational staff role is required for this overview.');
  if (!response.ok) throw new StaffApiError('failed', 'The overview is unavailable. Refresh to try again.');
  try { return parseOwnerOverview(await response.json()); } catch { throw bad(); }
}
