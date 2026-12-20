// Staff tokens stay in tab memory and Authorization headers. Private search terms travel in JSON.
export type Urgency = "routine" | "urgent" | "emergency";
export type TicketFilter = "open" | "resolved" | "all";
export type OperationalRole = "operator" | "nurse" | "clinician" | "admin";
export type OwnershipFilter = "all" | "unacknowledged" | "acknowledged" | "assigned" | "unassigned";
export type TicketSearch = {
  status: TicketFilter;
  urgency: "all" | "priority" | Urgency;
  ownership: OwnershipFilter;
  query: string;
  page: number;
  page_size: number;
};

export interface StaffTicket {
  ticket_id: string;
  status: "open" | "resolved";
  urgency: Urgency;
  callback_eta: string;
  reason: string;
  caller: Record<string, string>;
  verified_patient_id: string | null;
  requested_action: string | null;
  created_at: string;
  resolved_at: string | null;
  acknowledged_at: string | null;
  acknowledged_by: string | null;
  revision: number;
  assigned_to: string | null;
  assigned_at: string | null;
  assigned_by: string | null;
}
export type TicketSearchResult = {
  tickets: StaffTicket[];
  total: number;
  page: number;
  page_size: number;
  pages: number;
  has_previous: boolean;
  has_next: boolean;
};
export type StaffMember = { id: string; role: OperationalRole };
export type StaffRoster = { actor: StaffMember & { personal: boolean }; members: StaffMember[] };
export interface TranscriptLine { speaker: string; text: string }
export interface StaffTicketDetail extends StaffTicket { transcript: TranscriptLine[] }
export type StaffErrorKind = "unauthorized" | "forbidden" | "disabled" | "not_found" | "conflict" |
  "invalid" | "rate_limited" | "unreachable" | "failed";

export class StaffApiError extends Error {
  readonly kind: StaffErrorKind;
  constructor(kind: StaffErrorKind, message: string) {
    super(message);
    this.kind = kind;
    this.name = "StaffApiError";
  }
}

const FAILED = "The staff queue couldn't load. Please try again in a moment.";
async function staffRequest(token: string, method: "GET" | "POST", path: string, body?: object): Promise<unknown> {
  let res: Response;
  try {
    res = await fetch(`/api/staff${path}`, {
      method, cache: "no-store",
      headers: { Authorization: `Bearer ${token}`, ...(body ? { "Content-Type": "application/json" } : {}) },
      ...(body ? { body: JSON.stringify(body) } : {}),
      signal: AbortSignal.timeout(15_000),
    });
  } catch {
    throw new StaffApiError("unreachable", "We couldn't reach the server. Please try again in a moment.");
  }
  if (res.status === 401) throw new StaffApiError("unauthorized", "That staff token wasn't accepted.");
  if (res.status === 403) throw new StaffApiError("forbidden", "Your current staff access does not permit this action. Refresh or sign in again.");
  if (res.status === 404) {
    throw path === "/tickets/search" || path === "/roster" || path === "/tickets" || path.startsWith("/tickets?")
      ? new StaffApiError("disabled", "The staff queue is unavailable or no staff access has been configured.")
      : new StaffApiError("not_found", "That ticket no longer exists.");
  }
  if (res.status === 409) throw new StaffApiError("conflict", "This callback changed. Its latest state is being loaded; review it before trying again.");
  if (res.status === 422) throw new StaffApiError("invalid", "Check the filters, assignee and handover reason. Choose an active team member and refresh if needed.");
  if (res.status === 429) throw new StaffApiError("rate_limited", "Too many requests. Please wait a minute and try again.");
  if (!res.ok) throw new StaffApiError("failed", FAILED);
  try { return await res.json(); } catch { throw new StaffApiError("failed", FAILED); }
}

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);
const str = (value: unknown): string | null => typeof value === "string" ? value : null;
const isUrgency = (value: unknown): value is Urgency => value === "routine" || value === "urgent" || value === "emergency";
const isRole = (value: unknown): value is OperationalRole =>
  value === "operator" || value === "nurse" || value === "clinician" || value === "admin";
const isCount = (value: unknown): value is number => typeof value === "number" && Number.isSafeInteger(value) && value >= 0;

export function parseTicket(raw: unknown): StaffTicket {
  if (!isRecord(raw) || typeof raw.ticket_id !== "string" ||
    (raw.status !== "open" && raw.status !== "resolved") || !isUrgency(raw.urgency) ||
    typeof raw.reason !== "string" || typeof raw.created_at !== "string" || !isCount(raw.revision) || raw.revision < 1) {
    throw new StaffApiError("failed", FAILED);
  }
  const caller = isRecord(raw.caller) ? Object.fromEntries(Object.entries(raw.caller)
    .filter((entry): entry is [string, string] => typeof entry[1] === "string" && entry[0] !== "session_id")) : {};
  return {
    ticket_id: raw.ticket_id, status: raw.status, urgency: raw.urgency, reason: raw.reason, caller,
    callback_eta: str(raw.callback_eta) ?? "", created_at: raw.created_at,
    verified_patient_id: str(raw.verified_patient_id), requested_action: str(raw.requested_action),
    resolved_at: str(raw.resolved_at), acknowledged_at: str(raw.acknowledged_at), acknowledged_by: str(raw.acknowledged_by),
    revision: raw.revision, assigned_to: str(raw.assigned_to), assigned_at: str(raw.assigned_at), assigned_by: str(raw.assigned_by),
  };
}

export function parseSearchResult(raw: unknown): TicketSearchResult {
  if (!isRecord(raw) || !Array.isArray(raw.tickets) || !isCount(raw.total) || !isCount(raw.page) || raw.page < 1 ||
    !isCount(raw.page_size) || raw.page_size < 1 || raw.page_size > 100 || !isCount(raw.pages) ||
    raw.pages !== Math.ceil(raw.total / raw.page_size) || typeof raw.has_previous !== "boolean" ||
    raw.has_previous !== (raw.page > 1) || typeof raw.has_next !== "boolean" || raw.has_next !== (raw.page < raw.pages) ||
    raw.tickets.length > raw.page_size || raw.tickets.length !== Math.min(raw.page_size, Math.max(0, raw.total - (raw.page - 1) * raw.page_size))) {
    throw new StaffApiError("failed", FAILED);
  }
  return { tickets: raw.tickets.map(parseTicket), total: raw.total, page: raw.page, page_size: raw.page_size,
    pages: raw.pages, has_previous: raw.has_previous, has_next: raw.has_next };
}

export async function searchTickets(token: string, search: TicketSearch): Promise<TicketSearchResult> {
  const result = parseSearchResult(await staffRequest(token, "POST", "/tickets/search", search));
  if (result.page !== search.page || result.page_size !== search.page_size) throw new StaffApiError("failed", FAILED);
  return result;
}
// Bounded compatibility reader for scripts. The callback UI uses searchTickets.
export async function listTickets(token: string, filter: TicketFilter): Promise<StaffTicket[]> {
  const data = await staffRequest(token, "GET", `/tickets?status=${filter}`);
  if (!isRecord(data) || !Array.isArray(data.tickets)) throw new StaffApiError("failed", FAILED);
  return data.tickets.map(parseTicket);
}
export async function getTicket(token: string, ticketId: string): Promise<StaffTicketDetail> {
  const data = await staffRequest(token, "GET", `/tickets/${encodeURIComponent(ticketId)}`);
  const transcript = isRecord(data) && Array.isArray(data.transcript) ? data.transcript.flatMap((line) =>
    isRecord(line) && typeof line.speaker === "string" && typeof line.text === "string"
      ? [{ speaker: line.speaker, text: line.text }] : []) : [];
  return { ...parseTicket(data), transcript };
}
export async function acknowledgeTicket(token: string, ticketId: string, revision: number): Promise<StaffTicket> {
  return parseTicket(await staffRequest(token, "POST", `/tickets/${encodeURIComponent(ticketId)}/acknowledge`, { revision }));
}
export async function resolveTicket(token: string, ticketId: string, revision: number): Promise<StaffTicket> {
  return parseTicket(await staffRequest(token, "POST", `/tickets/${encodeURIComponent(ticketId)}/resolve`, { revision }));
}
export async function handoverTicket(token: string, ticketId: string, handover: {
  revision: number; assignee_id: string; reason: string;
}): Promise<StaffTicket> {
  return parseTicket(await staffRequest(token, "POST", `/tickets/${encodeURIComponent(ticketId)}/handover`, handover));
}
function parseMember(raw: unknown): StaffMember {
  if (!isRecord(raw) || typeof raw.id !== "string" || !isRole(raw.role)) throw new StaffApiError("failed", FAILED);
  return { id: raw.id, role: raw.role };
}
export async function getRoster(token: string): Promise<StaffRoster> {
  const raw = await staffRequest(token, "GET", "/roster");
  if (!isRecord(raw) || !isRecord(raw.actor) || typeof raw.actor.personal !== "boolean" || !Array.isArray(raw.members))
    throw new StaffApiError("failed", FAILED);
  return { actor: { ...parseMember(raw.actor), personal: raw.actor.personal }, members: raw.members.map(parseMember) };
}
