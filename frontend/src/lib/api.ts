// Typed client for the FastAPI backend. Calls go to /api/*, which next.config.ts
// rewrites to BACKEND_URL (the backend has no CORS).

export type ActiveAgent = string;

export interface StartSessionResponse {
  session_id: string;
  reply: string;
  business_name?: string;
  business_description?: string;
}

export interface MessageResponse {
  session_id: string;
  reply: string;
  business_name?: string;
  business_description?: string;
  // The backend contract allows new agent names without a frontend release.
  active_agent: ActiveAgent;
  caller_details: Record<string, string | null>;
  escalation_ticket: string | null;
}

// POST /chat/sessions/{id}/voice: where and how the browser joins the session's LiveKit room.
export interface VoiceSession {
  livekit_url: string;
  token: string;
  room: string;
}

export const MAX_MESSAGE_LENGTH = 2000;
// Replies run an LLM tool loop; keep below the proxy timeout in next.config.ts.
const REQUEST_TIMEOUT_MS = 110_000;

export type ApiErrorKind =
  | "session_expired"
  | "validation"
  | "turn_outcome_unknown"
  | "unreachable"
  | "bad_response"
  | "voice_unavailable"
  | "server_error"
  | "rate_limited";

export class ApiError extends Error {
  readonly kind: ApiErrorKind;

  constructor(kind: ApiErrorKind, message: string) {
    super(message);
    this.kind = kind;
    this.name = "ApiError";
  }
}

const UNREACHABLE =
  "We couldn't reach the assistant. It may be offline. Please try again in a moment.";
const BAD_RESPONSE =
  "The assistant sent a response we couldn't read. Please try again.";
const VOICE_UNAVAILABLE =
  "Voice input isn't set up on this server yet. You can keep typing.";

async function request(
  method: "POST" | "DELETE",
  path: string,
  body?: unknown,
  timeoutMs = REQUEST_TIMEOUT_MS,
): Promise<unknown> {
  let res: Response;
  try {
    res = await fetch(`/api${path}`, {
      method,
      cache: "no-store",
      headers:
        body === undefined ? undefined : { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: AbortSignal.timeout(timeoutMs),
    });
  } catch {
    throw new ApiError("unreachable", UNREACHABLE);
  }

  if (res.status === 404) {
    throw new ApiError("session_expired", "Your conversation expired.");
  }
  if (res.status === 409) {
    throw new ApiError("turn_outcome_unknown", "We couldn’t recover the reply. If you were confirming a change, ask what’s booked before confirming again.");
  }
  if (res.status === 422) {
    throw new ApiError(
      "validation",
      `That message couldn't be sent. Messages must be 1 to ${MAX_MESSAGE_LENGTH} characters.`,
    );
  }
  if (res.status === 429) {
    const seconds = Number(res.headers.get("Retry-After"));
    const wait =
      Number.isFinite(seconds) && seconds > 0 && seconds <= 3600
        ? ` Please wait ${Math.ceil(seconds)} seconds before trying again.`
        : " Please wait a moment before trying again.";
    throw new ApiError(
      "rate_limited",
      `You're sending requests a little quickly.${wait}`,
    );
  }
  if (res.status === 503 && path.endsWith("/voice")) {
    throw new ApiError("voice_unavailable", VOICE_UNAVAILABLE);
  }
  if (!res.ok) {
    // Server details can contain internal configuration or patient data. Keep them out of the UI
    // and browser console. Backend request IDs and structured logs support operator diagnosis.
    throw new ApiError(
      "server_error",
      res.status === 502 || res.status === 503
        ? UNREACHABLE
        : "The assistant couldn't complete this request. Please try again in a moment.",
    );
  }
  if (res.status === 204) return null;

  try {
    return await res.json();
  } catch {
    throw new ApiError("bad_response", BAD_RESPONSE);
  }
}

const isRecord = (v: unknown): v is Record<string, unknown> =>
  typeof v === "object" && v !== null && !Array.isArray(v);

function requireBase(
  data: unknown,
): Record<string, unknown> & StartSessionResponse {
  if (
    !isRecord(data) ||
    typeof data.session_id !== "string" ||
    !data.session_id.trim() ||
    typeof data.reply !== "string" ||
    !data.reply.trim()
  ) {
    throw new ApiError("bad_response", BAD_RESPONSE);
  }
  return { ...data, session_id: data.session_id, reply: data.reply };
}

export async function startSession(): Promise<StartSessionResponse> {
  const data = requireBase(await request("POST", "/chat/sessions"));
  return { session_id: data.session_id, reply: data.reply, ...publicBusiness(data) };
}

function publicBusiness(data: Record<string, unknown>): Pick<StartSessionResponse, "business_name" | "business_description"> {
  if ((data.business_name !== undefined && (typeof data.business_name !== "string" || data.business_name.length > 120)) ||
      (data.business_description !== undefined && (typeof data.business_description !== "string" || data.business_description.length > 1500))) {
    throw new ApiError("bad_response", BAD_RESPONSE);
  }
  return { ...(typeof data.business_name === "string" ? { business_name: data.business_name } : {}),
    ...(typeof data.business_description === "string" ? { business_description: data.business_description } : {}) };
}

export async function sendMessage(
  sessionId: string,
  message: string,
  turnId?: string,
): Promise<MessageResponse> {
  return parseMessageResponse(
    await request(
      "POST",
      `/chat/sessions/${encodeURIComponent(sessionId)}/messages`,
      { message, turn_id: turnId },
    ),
  );
}

// One turn's result: the /messages response body, and the payload of a "voice.reply" data message.
export function parseMessageResponse(raw: unknown): MessageResponse {
  const data = requireBase(raw);
  const { active_agent, caller_details, escalation_ticket } = data;
  if (
    typeof active_agent !== "string" ||
    !(caller_details === null || isRecord(caller_details)) ||
    !(
      escalation_ticket === null ||
      escalation_ticket === undefined ||
      typeof escalation_ticket === "string"
    )
  ) {
    throw new ApiError("bad_response", BAD_RESPONSE);
  }

  // Keep only string values; anything else (null, numbers, objects) is dropped.
  const details = Object.fromEntries(
    Object.entries(caller_details ?? {}).map(([k, v]) => [
      k,
      typeof v === "string" ? v : null,
    ]),
  );

  return {
    session_id: data.session_id,
    reply: data.reply,
    active_agent,
    caller_details: details,
    escalation_ticket: escalation_ticket ?? null,
    ...publicBusiness(data),
  };
}

export async function startVoice(sessionId: string): Promise<VoiceSession> {
  const data = await request(
    "POST",
    `/chat/sessions/${encodeURIComponent(sessionId)}/voice`,
    undefined,
    20_000,
  );
  if (
    !isRecord(data) ||
    typeof data.livekit_url !== "string" ||
    typeof data.token !== "string" ||
    typeof data.room !== "string"
  ) {
    throw new ApiError("bad_response", BAD_RESPONSE);
  }
  return { livekit_url: data.livekit_url, token: data.token, room: data.room };
}

export async function stopVoice(sessionId: string): Promise<void> {
  await request(
    "DELETE",
    `/chat/sessions/${encodeURIComponent(sessionId)}/voice`,
    undefined,
    20_000,
  );
}
