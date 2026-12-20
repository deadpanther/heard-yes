"use client";

import Link from "next/link";
import { flushSync } from "react-dom";

import { useEffect, useRef, useState } from "react";
import { WorkspaceHeader } from "@/components/WorkspaceHeader";
import {
  ApiError,
  sendMessage,
  startSession,
  type ActiveAgent,
  type MessageResponse,
} from "@/lib/api";
import { useSpeaker } from "@/lib/useSpeaker";
import { useVoice } from "@/lib/useVoice";
import { brand } from "@/lib/brand";
import { Icon } from "./Icon";
import { Composer } from "./Composer";
import { ChatStarters } from "@/components/ChatStarters";
import { DetailsPanel } from "./DetailsPanel";
import {
  MessageBubble,
  TypingIndicator,
  type ChatMessage,
} from "./MessageBubble";

type Retry = { kind: "start" } | { kind: "send"; text: string; turnId: string };
type ChatError = { message: string; retry: Retry | null; checkBooking?: boolean };

const EXPIRED_NOTICE =
  "Your previous conversation expired. If you were confirming a change, check what’s booked in this new conversation before confirming again.";

const errorMessage = (err: unknown) =>
  err instanceof ApiError
    ? err.message
    : "Something went wrong. Please try again.";

export function ChatWindow() {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [businessName, setBusinessName] = useState<string | undefined>(undefined);
  const [businessDescription, setBusinessDescription] = useState<string | undefined>(undefined);
  useEffect(() => { document.title = businessName ? `${businessName} – Virtual Front Desk` : brand.title; }, [businessName]);
  const [pending, setPending] = useState(true); // true: a session is started on mount
  const [error, setError] = useState<ChatError | null>(null);
  const [draft, setDraft] = useState("");
  const [activeAgent, setActiveAgent] = useState<ActiveAgent | null>(null);
  const [callerDetails, setCallerDetails] = useState<
    Record<string, string | null>
  >({});
  const [escalationTicket, setEscalationTicket] = useState<string | null>(null);

  const speaker = useSpeaker();
  const nextId = useRef(0);
  const started = useRef(false);
  const mounted = useRef(true);
  const resetDialog = useRef<HTMLDialogElement>(null);
  const busy = useRef(true);
  const nearBottom = useRef(true);
  const [unread, setUnread] = useState(false);
  const scrollRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  function append(role: ChatMessage["role"], text: string) {
    const id = ++nextId.current;
    setMessages((prev) => [...prev, { id, role, text }]);
  }

  // Text replies and voice replies carry the same payload. Voice replies are spoken by the agent's
  // WebRTC voice (interruptible), so only typed replies are spoken here.
  function applyReply(res: MessageResponse, speak = true) {
    append("assistant", res.reply);
    setSessionId(res.session_id);
    setActiveAgent(res.active_agent);
    setCallerDetails(res.caller_details);
    setEscalationTicket(res.escalation_ticket);
    if (speak) void speaker.speak(res.session_id, res.reply);
  }

  const voice = useVoice(sessionId, {
    onUserText: (text) => {
      speaker.stop(); // the caller spoke: stop talking over them
      append("user", text);
    },
    onReply: (res) => applyReply(res, false),
    // Agent voice unavailable (e.g. TTS down): the browser reads it; the mic mutes meanwhile.
    onSpeakFallback: (text) => {
      if (sessionId) void speaker.speak(sessionId, text, { browserOnly: true });
    },
  });

  useEffect(() => {
    voice.setAgentAudioEnabled(speaker.enabled);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- follow the preference only
  }, [speaker.enabled]);

  // Speech played outside WebRTC (typed replies, browser fallback) isn't echo-cancelled: mute the
  // mic while it plays. The agent's WebRTC voice never mutes the mic, so the caller can interrupt it.
  useEffect(() => {
    void voice.setMuted(speaker.speaking);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- react to these two only
  }, [speaker.speaking, voice.status]);

  function resetSessionState() {
    setBusinessName(undefined);
    setBusinessDescription(undefined);
    setSessionId(null);
    setActiveAgent(null);
    setCallerDetails({});
    setEscalationTicket(null);
  }

  // Callers set `pending` and clear `error` first; this only updates state after awaiting.
  async function runStart(notice?: string) {
    try {
      const res = await startSession();
      if (!mounted.current) return;
      setSessionId(res.session_id);
      setBusinessName(res.business_name);
      setBusinessDescription(res.business_description);
      if (notice) append("notice", notice);
      append("assistant", res.reply);
      void speaker.speak(res.session_id, res.reply); // may be blocked until the first click
    } catch (err) {
      if (!mounted.current) return;
      // No automatic retry here, so a failing start can't loop.
      setError({ message: errorMessage(err), retry: { kind: "start" } });
    } finally {
      if (mounted.current) {
        busy.current = false;
        setPending(false);
      }
    }
  }

  async function runSend(text: string, turnId: string) {
    if (!sessionId) return;
    try {
      const res = await sendMessage(sessionId, text, turnId);
      if (!mounted.current) return;
      applyReply(res);
      busy.current = false;
      setPending(false);
    } catch (err) {
      if (!mounted.current) return;
      if (err instanceof ApiError && err.kind === "session_expired") {
        await voice.stop();
        if (!mounted.current) return;
        resetSessionState();
        setDraft("");
        await runStart(EXPIRED_NOTICE);
        return;
      }
      if (err instanceof ApiError && err.kind === "validation") setDraft(text);
      const maybeDelivered =
        err instanceof ApiError &&
        (err.kind === "unreachable" || err.kind === "server_error" || err.kind === "bad_response");
      const outcomeUnknown = err instanceof ApiError && err.kind === "turn_outcome_unknown";
      setError({
        checkBooking: maybeDelivered || outcomeUnknown,
        message: maybeDelivered
          ? `${errorMessage(err)} Recover the reply to check what happened to your last message.`
          : errorMessage(err),
        retry:
          err instanceof ApiError && (err.kind === "validation" || err.kind === "turn_outcome_unknown")
            ? null
            : { kind: "send", text, turnId },
      });
      busy.current = false;
      setPending(false);
    }
  }

  function begin(action: () => Promise<void>) {
    busy.current = true;
    setPending(true);
    setError(null);
    void action();
  }

  function handleSend(text: string) {
    if (busy.current || !sessionId || error || voice.awaiting > 0) return;
    nearBottom.current = true;
    speaker.stop();
    append("user", text);
    setDraft("");
    const turnId = Array.from(crypto.getRandomValues(new Uint8Array(16)), (byte) => byte.toString(16).padStart(2, "0")).join("");
    begin(() => runSend(text, turnId));
  }

  function resumeTyping(question?: string) {
    flushSync(() => {
      if (question !== undefined) setDraft(question);
      setError(null);
    });
    document.getElementById("composer")?.focus();
  }

  function handleRetry(retry: Retry) {
    if (busy.current) return;
    // Resend without adding the user's bubble again.
    begin(() => (retry.kind === "start" ? runStart() : runSend(retry.text, retry.turnId)));
  }

  async function handleNewConversation() {
    resetDialog.current?.close();
    scrollRef.current?.focus(); // "New chat" is about to be disabled, so don't return focus there
    nearBottom.current = true;
    setUnread(false);
    speaker.stop();
    busy.current = true;
    setPending(true);
    await voice.stop();
    if (!mounted.current) return;
    setMessages([]);
    setDraft("");
    resetSessionState();
    begin(() => runStart());
  }

  useEffect(() => {
    // Guard against React StrictMode running the effect twice in dev (two sessions).
    if (started.current) return;
    started.current = true;
    void runStart();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- run once on mount
  }, []);

  useEffect(() => {
    const el = scrollRef.current;
    if (el && nearBottom.current) el.scrollTop = el.scrollHeight;
    else if (el) setUnread(true);
  }, [messages, pending, error]);

  const waiting = pending || voice.awaiting > 0;
  const retry = error?.retry;
  const hasUserMessages = messages.some((message) => message.role === "user");


  return (
    <div className="app-shell">
      <a className="skip-link" href="#composer">
        Skip to message input
      </a>
      <WorkspaceHeader page="front-desk" businessName={businessName} />

      <main className="workspace" id="main-content">
        <section className="page-intro" aria-labelledby="page-title">
          <div>
            <p className="eyebrow">YOUR VIRTUAL FRONT DESK</p>
            <h1 id="page-title">
              {businessName ?? (brand.clinical ? "Your care, at your pace" : "Your next visit starts here")}<span>.</span>
            </h1>
            <p className={businessDescription ? "business-description" : undefined}>{businessDescription || "Make plans, ask a question, or find your next step. We’ll help with the details."}</p>
          </div>
          <div className="intro-note">
            <Icon name="shield" />
            <span>
              A conversation, then a confirmation.
              <br />
              <strong>You have the final say.</strong>
            </span>
          </div>
        </section>

        <div className="workspace-grid">
          <section className="chat-card" aria-label="Virtual front desk">
            <header className="chat-header">
              <div className="chat-identity">
                <span className="assistant-avatar">
                  <Icon name={brand.clinical ? "plus" : "chat"} />
                </span>
                <div>
                  <h2>Your front-desk assistant</h2>
                  <p role="status">
                    <span
                      className={`status-dot ${error ? "status-error" : !sessionId ? "status-waiting" : ""}`}
                    />
                    {error
                      ? "Connection needs attention"
                      : !sessionId
                        ? "Connecting to your assistant"
                        : waiting
                          ? "Working on your request"
                          : "Conversation started"}
                  </p>
                </div>
              </div>
              <div className="chat-actions">
                <button
                  type="button"
                  className="quiet-button"
                  onClick={() => speaker.setEnabled(!speaker.enabled)}
                  aria-pressed={speaker.enabled}
                  aria-label={
                    speaker.enabled
                      ? "Turn reply sound off"
                      : "Turn reply sound on"
                  }
                  title={
                    speaker.enabled
                      ? "Turn reply sound off"
                      : "Turn reply sound on"
                  }
                >
                  <Icon name={speaker.enabled ? "volume" : "muted"} />
                  <span>
                    {speaker.enabled
                      ? speaker.speaking || voice.agentSpeaking
                        ? "Speaking…"
                        : "Sound on"
                      : "Sound off"}
                  </span>
                </button>
                <span className="action-divider" />
                <button
                  type="button"
                  className="quiet-button"
                  onClick={() => resetDialog.current?.showModal()}
                  disabled={pending || !sessionId}
                  title="Start a new conversation"
                  aria-label="Start a new conversation"
                >
                  <Icon name="plus" />
                  <span>New chat</span>
                </button>
              </div>
            </header>

            <div className="conversation-area">
            <div
              className="conversation-scroll"
              ref={scrollRef}
              tabIndex={0} // keyboard users can scroll back through the conversation
              aria-label="Conversation history"
              onScroll={() => {
                const el = scrollRef.current;
                if (!el) return;
                nearBottom.current =
                  el.scrollHeight - el.scrollTop - el.clientHeight < 80;
                if (nearBottom.current) setUnread(false);
              }}
            >
              <div className="conversation-start">
                <span>YOUR CONVERSATION</span>
              </div>
              <div
                role="log"
                aria-live="polite"
                aria-relevant="additions"
                aria-label="Conversation"
              >
                <ul className="message-list">
                  {messages.map((message) => (
                    <MessageBubble key={message.id} message={message} />
                  ))}
                  {waiting && <TypingIndicator />}
                </ul>
              </div>
              {!hasUserMessages && sessionId && !error && (
                <ChatStarters disabled={waiting || voice.status !== "off"} onSelect={handleSend} />
              )}
              {error && (
                <div className="chat-error" role="alert">
                  <div>
                    <strong>{error.checkBooking ? "Your last reply is unavailable" : retry?.kind === "start" ? "Couldn’t start the conversation" : "Message needs attention"}</strong>
                    <p>{error.message}</p>
                  </div>
                  {retry ? (
                    <button
                      type="button"
                      className="primary-button"
                      onClick={() => handleRetry(retry)}
                    >
                      {retry.kind === "send" ? "Recover reply" : "Try again"}
                      <Icon name="refresh" />
                    </button>
                  ) : (
                    <button
                      type="button"
                      className="primary-button"
                      onClick={() => resumeTyping()}
                    >
                      Return to message
                      <Icon name="arrow" />
                    </button>
                  )}
                  {error.checkBooking && (
                    <button type="button" className="quiet-button" onClick={() => resumeTyping("What appointments do I have?")}>Draft a booking-status question</button>
                  )}
                </div>
              )}
            </div>
            {unread && (
              <button
                type="button"
                className="new-message-button"
                onClick={() => {
                  const el = scrollRef.current;
                  if (el) el.scrollTop = el.scrollHeight;
                  nearBottom.current = true;
                  setUnread(false);
                }}
              >
                Latest messages ↓
              </button>
            )}
            </div>
            <Composer
              value={draft}
              onChange={setDraft}
              onSend={handleSend}
              disabled={
                waiting ||
                !sessionId ||
                !!error ||
                voice.status === "connecting" ||
                voice.status === "stopping"
              }
              placeholder={
                pending
                  ? "Your assistant will be with you in a moment…"
                  : !sessionId || error
                    ? "Reconnect above to continue…"
                    : "How can we help you today?"
              }
              voice={{
                status: voice.status,
                partial: voice.partial,
                error: voice.error,
                disabled:
                  voice.status === "off" && (!sessionId || waiting || !!error),
                onToggle: () =>
                  void (voice.status === "off" ? voice.start() : voice.stop()),
              }}
            />
          </section>
          <DetailsPanel
            activeAgent={activeAgent}
            callerDetails={callerDetails}
            escalationTicket={escalationTicket}
          />
        </div>
        <footer className="page-footer">
          <span>{brand.tagline}</span>
          <Link href="/getting-started" prefetch={false} className="workspace-entry-link">Business owner or staff? Open your workspace <Icon name="arrow" /></Link>
          <p>{brand.disclaimer}</p>
        </footer>
      </main>
      <dialog
        ref={resetDialog}
        className="reset-dialog"
        aria-labelledby="reset-title"
        aria-describedby="reset-description"
      >
        <form method="dialog">
          <span className="dialog-icon">
            <Icon name="refresh" />
          </span>
          <h2 id="reset-title">Start a fresh conversation?</h2>
          <p id="reset-description">
            This clears the conversation from this screen and stops your
            microphone. It doesn’t cancel appointments or delete{" "}
            {brand.records}.
          </p>
          <div className="dialog-actions">
            <button className="quiet-button" autoFocus>
              Keep chatting
            </button>
            <button
              type="button"
              className="primary-button"
              onClick={handleNewConversation}
            >
              Start new chat
              <Icon name="arrow" />
            </button>
          </div>
        </form>
      </dialog>
    </div>
  );
}
