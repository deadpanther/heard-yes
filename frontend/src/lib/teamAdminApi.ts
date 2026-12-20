export type StaffRole = "operator" | "nurse" | "clinician" | "admin" | "auditor";
export type TeamMember = {
  id: string; role: StaffRole; active: boolean; auth_method: "local_token" | "oidc";
  revision: number; created_at: string;
};
export type IdentityEvent = {
  id: number; staff_id: string; actor_id: string | null;
  action: "created" | "revoked" | "token_rotated"; created_at: string;
};
export type TeamView = {
  clinic_id: string; actor_id: string; allowed_roles: StaffRole[];
  members: TeamMember[]; history: IdentityEvent[]; history_limit: number;
};
export type MemberChange = { member: TeamMember; event: IdentityEvent };
export type IssuedAccess = MemberChange & { issued_token: string };
export type MemberTarget = Pick<TeamMember, "revision"> & { staff_id: string };
export type Enrollment = { staff_id: string; role: StaffRole };

export class TeamAdminError extends Error {
  readonly kind: "unauthorized" | "forbidden" | "not_found" | "conflict" | "invalid" | "rate_limited" | "unavailable";
  constructor(kind: TeamAdminError["kind"], message: string) {
    super(message); this.kind = kind; this.name = "TeamAdminError";
  }
}

const unreadable = () => new TeamAdminError("unavailable", "The team result could not be read. Reload before making another change.");
function isRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}
function record(value: unknown): Record<string, unknown> {
  if (!isRecord(value)) throw unreadable();
  return value;
}
function text(value: unknown): string {
  if (typeof value !== "string" || !value.trim() || value.length > 200) throw unreadable();
  return value;
}
function integer(value: unknown): number {
  if (typeof value !== "number" || !Number.isSafeInteger(value) || value < 1) throw unreadable();
  return value;
}
function timestamp(value: unknown): string {
  const result = text(value);
  if (!Number.isFinite(Date.parse(result))) throw unreadable();
  return result;
}
function list<T>(value: unknown, parse: (item: unknown) => T): T[] {
  if (!Array.isArray(value)) throw unreadable();
  return value.map(parse);
}
export function parseStaffRole(value: unknown): StaffRole {
  switch (value) {
    case "operator": case "nurse": case "clinician": case "admin": case "auditor": return value;
    default: throw unreadable();
  }
}
export function parseTeamMember(value: unknown): TeamMember {
  const row = record(value);
  if (typeof row.active !== "boolean" || (row.auth_method !== "local_token" && row.auth_method !== "oidc")) throw unreadable();
  return { id: text(row.id), role: parseStaffRole(row.role), active: row.active, auth_method: row.auth_method,
    revision: integer(row.revision), created_at: timestamp(row.created_at) };
}
function parseEvent(value: unknown): IdentityEvent {
  const row = record(value);
  if (row.action !== "created" && row.action !== "revoked" && row.action !== "token_rotated") throw unreadable();
  return { id: integer(row.id), staff_id: text(row.staff_id), actor_id: row.actor_id === null ? null : text(row.actor_id),
    action: row.action, created_at: timestamp(row.created_at) };
}
export function parseTeamView(value: unknown): TeamView {
  const row = record(value);
  const view = { clinic_id: text(row.clinic_id), actor_id: text(row.actor_id),
    allowed_roles: list(row.allowed_roles, parseStaffRole), members: list(row.members, parseTeamMember),
    history: list(row.history, parseEvent), history_limit: integer(row.history_limit) };
  if (!view.allowed_roles.length || new Set(view.allowed_roles).size !== view.allowed_roles.length ||
      new Set(view.members.map((member) => member.id)).size !== view.members.length ||
      view.history.length > view.history_limit ||
      !view.members.some((member) => member.id === view.actor_id && member.active && member.role === "admin")) throw unreadable();
  return view;
}
export function parseMemberChange(value: unknown): MemberChange {
  const row = record(value), member = parseTeamMember(row.member), event = parseEvent(row.event);
  if (member.id !== event.staff_id) throw unreadable();
  return { member, event };
}
export function parseIssuedAccess(value: unknown): IssuedAccess {
  const row = record(value), result = parseMemberChange(value);
  if (typeof row.issued_token !== "string" || !/^staff_[A-Za-z0-9_-]{64}$/.test(row.issued_token) ||
      !result.member.active || result.member.auth_method !== "local_token") throw unreadable();
  return { ...result, issued_token: row.issued_token };
}

async function request(token: string, path: "" | "/members" | "/revoke" | "/rotate-token", body?: Enrollment | MemberTarget): Promise<unknown> {
  let response: Response;
  try {
    response = await fetch(`/api/staff/team${path}`, {
      method: body ? "POST" : "GET", cache: "no-store", redirect: "error", credentials: "omit",
      headers: { Authorization: `Bearer ${token}`, ...(body ? { "Content-Type": "application/json" } : {}) },
      ...(body ? { body: JSON.stringify(body) } : {}), signal: AbortSignal.timeout(15_000),
    });
  } catch {
    throw new TeamAdminError("unavailable", "The request could not be confirmed. Reload the team before trying again.");
  }
  switch (response.status) {
    case 401: throw new TeamAdminError("unauthorized", "That personal credential was not accepted. Sign in again.");
    case 403: throw new TeamAdminError("forbidden", "Team administration requires an active personal admin identity.");
    case 404: throw new TeamAdminError("not_found", "Team access or that active member is unavailable in this business. Reload or sign in again.");
    case 409: throw new TeamAdminError("conflict", "Access changed or this action is protected. Reload the team; keep at least one active admin and rotate only local credentials.");
    case 422: throw new TeamAdminError("invalid", "Review the staff identifier and select an allowed role.");
    case 429: throw new TeamAdminError("rate_limited", "Too many requests. Wait a minute, then try again.");
  }
  if (!response.ok) throw new TeamAdminError("unavailable", "The request could not be confirmed. Reload the team before trying again.");
  try { return await response.json(); } catch { throw unreadable(); }
}

export async function getTeam(token: string): Promise<TeamView> {
  return parseTeamView(await request(token, ""));
}
export async function enrollStaff(token: string, body: Enrollment): Promise<IssuedAccess> {
  const result = parseIssuedAccess(await request(token, "/members", body));
  if (result.member.id !== body.staff_id || result.member.role !== body.role || result.event.action !== "created") throw unreadable();
  return result;
}
export async function revokeStaff(token: string, body: MemberTarget): Promise<MemberChange> {
  const result = parseMemberChange(await request(token, "/revoke", body));
  if (result.member.id !== body.staff_id || result.member.active || result.member.revision !== body.revision + 1 || result.event.action !== "revoked") throw unreadable();
  return result;
}
export async function rotateStaffToken(token: string, body: MemberTarget): Promise<IssuedAccess> {
  const result = parseIssuedAccess(await request(token, "/rotate-token", body));
  if (result.member.id !== body.staff_id || result.member.revision !== body.revision + 1 || result.event.action !== "token_rotated") throw unreadable();
  return result;
}

export function applyMemberChange(view: TeamView, change: MemberChange): TeamView {
  return { ...view, members: [...view.members.filter((member) => member.id !== change.member.id), change.member]
    .sort((a, b) => a.id.localeCompare(b.id)),
    history: [change.event, ...view.history.filter((event) => event.id !== change.event.id)].slice(0, view.history_limit) };
}

export function memberControls(member: TeamMember, members: TeamMember[], blocked: boolean) {
  const lastAdmin = member.active && member.role === "admin" && members.filter((item) => item.active && item.role === "admin").length <= 1;
  return { lastAdmin, canRevoke: member.active && !lastAdmin && !blocked,
    canRotate: member.active && member.auth_method === "local_token" && !blocked };
}
