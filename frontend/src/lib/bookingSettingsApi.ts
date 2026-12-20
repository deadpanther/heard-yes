export const weekdays = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"] as const;
export type Weekday = typeof weekdays[number];
export type BookingWindow = { start: string; end: string; location: string };
export type WeeklyWindow = BookingWindow & { day: Weekday };
export type BookingException =
  | { kind: "closed"; date: string }
  | { kind: "hours"; date: string; windows: BookingWindow[] }
  | { kind: "time_off"; date: string; start: string; end: string };
export type BookingPolicy = {
  timezone: string;
  duration_minutes: number;
  buffer_before_minutes: number;
  buffer_after_minutes: number;
  weekly_windows: WeeklyWindow[];
  exceptions: BookingException[];
};
export type BookingProvider = { id: string; name: string; service: string; locations: string[] };
export type BookingCatalog =
  | { kind: "unsupported"; source: "fhir"; message: string }
  | { kind: "local"; source: "sqlite"; timezone: string; providers: BookingProvider[] };
export type BookingSettingsView = {
  provider: BookingProvider; revision: number; policy: BookingPolicy; runtime_timezone: string;
  timezone_matches: boolean; updated_by: string | null; updated_at: string | null;
  openings?: { start: string; duration_minutes: number; location: string }[];
  history: { revision: number; saved_by: string; saved_at: string }[];
};
export type SaveBookingSettings = { base_revision: number; policy: BookingPolicy };

export class BookingSettingsError extends Error {
  readonly kind: "unauthorized" | "forbidden" | "missing" | "unsupported" | "conflict" | "invalid" | "unavailable";
  constructor(kind: BookingSettingsError["kind"], message: string) {
    super(message);
    this.name = "BookingSettingsError";
    this.kind = kind;
  }
}

const unreadable = () => new BookingSettingsError("unavailable", "Booking settings could not be read. Reload before saving.");
function record(value: unknown): Record<string, unknown> {
  if (value === null || typeof value !== "object" || Array.isArray(value)) throw unreadable();
  return Object.fromEntries(Object.entries(value));
}
function text(value: unknown): string {
  if (typeof value !== "string") throw unreadable();
  return value;
}
function integer(value: unknown, min: number, max = Number.MAX_SAFE_INTEGER): number {
  if (typeof value !== "number" || !Number.isSafeInteger(value) || value < min || value > max) throw unreadable();
  return value;
}
function boolean(value: unknown): boolean {
  if (typeof value !== "boolean") throw unreadable();
  return value;
}
function list<T>(value: unknown, parse: (item: unknown) => T): T[] {
  if (!Array.isArray(value)) throw unreadable();
  return value.map(parse);
}
function clock(value: unknown): string {
  const result = text(value);
  if (!/^(?:[01]\d|2[0-3]):[0-5]\d$/.test(result)) throw unreadable();
  return result;
}
function calendarDate(value: unknown): string {
  const result = text(value);
  if (!/^\d{4}-\d{2}-\d{2}$/.test(result) || Number.isNaN(Date.parse(result)) || new Date(result).toISOString().slice(0, 10) !== result) throw unreadable();
  return result;
}
function interval(row: Record<string, unknown>) {
  const start = clock(row.start), end = clock(row.end);
  if (end <= start) throw unreadable();
  return { start, end };
}
function window(value: unknown): BookingWindow {
  const row = record(value);
  return { ...interval(row), location: text(row.location) };
}
function weekday(value: unknown): Weekday {
  switch (value) {
    case "mon": case "tue": case "wed": case "thu": case "fri": case "sat": case "sun": return value;
    default: throw unreadable();
  }
}
function exception(value: unknown): BookingException {
  const row = record(value), date = calendarDate(row.date);
  switch (row.kind) {
    case "closed": return { kind: "closed", date };
    case "hours": {
      const windows = list(row.windows, window);
      if (!windows.length) throw unreadable();
      return { kind: "hours", date, windows };
    }
    case "time_off": return { kind: "time_off", date, ...interval(row) };
    default: throw unreadable();
  }
}
function provider(value: unknown): BookingProvider {
  const row = record(value);
  return { id: text(row.id), name: text(row.name), service: text(row.service), locations: list(row.locations, text) };
}
export function parseBookingPolicy(value: unknown): BookingPolicy {
  const row = record(value);
  return {
    timezone: text(row.timezone), duration_minutes: integer(row.duration_minutes, 1, 480),
    buffer_before_minutes: integer(row.buffer_before_minutes, 0, 240), buffer_after_minutes: integer(row.buffer_after_minutes, 0, 240),
    weekly_windows: list(row.weekly_windows, (item) => ({ ...window(item), day: weekday(record(item).day) })),
    exceptions: list(row.exceptions, exception),
  };
}
export function parseBookingCatalog(value: unknown): BookingCatalog {
  const row = record(value);
  if (row.kind === "unsupported" && row.source === "fhir") return { kind: "unsupported", source: "fhir", message: text(row.message) };
  if (row.kind !== "local" || row.source !== "sqlite") throw unreadable();
  return { kind: "local", source: "sqlite", timezone: text(row.timezone), providers: list(row.providers, provider) };
}
export function parseBookingSettings(value: unknown): BookingSettingsView {
  const row = record(value);
  return {
    provider: provider(row.provider), revision: integer(row.revision, 0), policy: parseBookingPolicy(row.policy),
    runtime_timezone: text(row.runtime_timezone), timezone_matches: boolean(row.timezone_matches),
    updated_by: row.updated_by === null ? null : text(row.updated_by), updated_at: row.updated_at === null ? null : text(row.updated_at),
    ...(row.openings === undefined ? {} : { openings: list(row.openings, (item) => {
      const opening = record(item);
      const start = text(opening.start);
      if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(start)) throw unreadable();
      calendarDate(start.slice(0, 10));
      clock(start.slice(11));
      return { start, duration_minutes: integer(opening.duration_minutes, 1, 480), location: text(opening.location) };
    }).slice(0, 5) }),
    history: list(row.history, (item) => {
      const r = record(item);
      return { revision: integer(r.revision, 1), saved_by: text(r.saved_by), saved_at: text(r.saved_at) };
    }),
  };
}

async function request<T>(token: string, path: string, parse: (value: unknown) => T, body?: SaveBookingSettings): Promise<T> {
  let response: Response;
  try {
    response = await fetch('/api/staff/booking-settings' + path, {
      method: body ? "POST" : "GET", cache: "no-store", signal: AbortSignal.timeout(15_000),
      headers: { Authorization: `Bearer ${token}`, ...(body ? { "Content-Type": "application/json" } : {}) },
      ...(body ? { body: JSON.stringify(body) } : {}),
    });
  } catch {
    throw new BookingSettingsError("unavailable", body
      ? "The save result could not be confirmed. Reload the latest revision before trying again."
      : "Booking settings are unavailable. Try loading them again.");
  }
  if (response.status === 401) throw new BookingSettingsError("unauthorized", "That credential was not accepted. Sign in again.");
  if (response.status === 403) throw new BookingSettingsError("forbidden", "Booking settings require an active personal admin identity.");
  if (response.status === 404) throw new BookingSettingsError("missing", "Booking settings or this provider are unavailable for this business.");
  // Only allow known validation/refusal text; never display arbitrary provider or proxy bodies.
  if (response.status === 409) {
    let detail: unknown;
    try { detail = record(await response.json()).detail; } catch { /* Use the safe conflict message. */ }
    if (detail === "Local booking settings are read-only for FHIR. Manage schedules in the authoritative EHR.") {
      throw new BookingSettingsError("unsupported", detail);
    }
    throw new BookingSettingsError("conflict", "Another admin saved a newer revision. Your draft is still here. Load the latest revision before saving.");
  }
  if (response.status === 422) throw new BookingSettingsError("invalid", "Review duration (1–480 min), buffers (0–240), dates and locations. Use non-overlapping windows that fit the service and both buffers, and one hours or closed-day override per date.");
  if (!response.ok) throw new BookingSettingsError("unavailable", body
    ? "The save result could not be confirmed. Reload the latest revision before trying again."
    : "Booking settings are unavailable. Try loading them again.");
  try { return parse(await response.json()); } catch { throw unreadable(); }
}

export const getBookingCatalog = (token: string) => request(token, '', parseBookingCatalog);
export const getBookingSettings = (token: string, providerId: string) => request(token, '/' + encodeURIComponent(providerId), parseBookingSettings);
export const saveBookingSettings = (token: string, providerId: string, body: SaveBookingSettings) => request(token, '/' + encodeURIComponent(providerId), parseBookingSettings, body);

export type BookingEditor = {
  view: BookingSettingsView;
  draft: BookingPolicy;
  recovery: { kind: "current" } | { kind: "reload-required" } | { kind: "compare"; latest: BookingSettingsView };
};
export type BookingEditorAction =
  | { kind: "change"; draft: BookingPolicy }
  | { kind: "saved"; view: BookingSettingsView }
  | { kind: "require-reload" }
  | { kind: "loaded-latest"; view: BookingSettingsView }
  | { kind: "use-latest" }
  | { kind: "keep-draft" };

export function bookingEditor(view: BookingSettingsView): BookingEditor {
  return { view, draft: view.policy, recovery: { kind: "current" } };
}
export const bookingDirty = (editor: BookingEditor) => JSON.stringify(editor.draft) !== JSON.stringify(editor.view.policy);
export function updateBookingEditor(editor: BookingEditor, action: BookingEditorAction): BookingEditor {
  switch (action.kind) {
    case "change": return { ...editor, draft: action.draft };
    case "saved": return bookingEditor(action.view);
    case "require-reload": return { ...editor, recovery: { kind: "reload-required" } };
    case "loaded-latest": return bookingDirty(editor) || editor.recovery.kind !== "current"
      ? { ...editor, recovery: { kind: "compare", latest: action.view } } : bookingEditor(action.view);
    case "use-latest": return editor.recovery.kind === "compare" ? bookingEditor(editor.recovery.latest) : editor;
    case "keep-draft": return editor.recovery.kind === "compare"
      ? { ...editor, view: editor.recovery.latest, recovery: { kind: "current" } } : editor;
    default: { const exhaustive: never = action; return exhaustive; }
  }
}
