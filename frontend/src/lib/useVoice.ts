"use client";

// Voice over LiveKit: publish the mic into the session's room, play the agent's voice track, and
// receive the backend's data messages (live partial transcript, final caller text, assistant reply,
// agent speech state) on the same connection. The agent's voice arrives over WebRTC, so the mic's
// echo canceller removes it and the mic stays open: the caller can interrupt (barge-in), and the
// backend stops the agent as soon as it hears them.

import { useEffect, useRef, useState } from "react";
import type { RemoteAudioTrack, RemoteTrack, Room } from "livekit-client";
import {
  ApiError,
  parseMessageResponse,
  startVoice,
  stopVoice,
  type MessageResponse,
} from "./api";

export type VoiceStatus = "off" | "connecting" | "listening" | "stopping";

type Handlers = {
  onUserText: (text: string) => void; // the caller's final utterance, as sent to the assistant
  onReply: (reply: MessageResponse) => void;
  onSpeakFallback: (text: string) => void; // agent voice unavailable: the browser should say it
};

// Data topics published by backend/app/voice/bridge.py; the topic is what identifies them.
const TOPIC = {
  partial: "voice.partial",
  user: "voice.user",
  reply: "voice.reply",
  error: "voice.error",
  tts: "voice.tts", // {state: speaking | done | interrupted | skipped | unavailable, text?}
} as const;

const MIC_BLOCKED =
  "Microphone access is blocked. Allow it in your browser's site settings to talk.";
const NO_MIC = "No microphone was found. Connect one and try again.";
const START_FAILED = "Couldn't start voice input. Please try again.";
const DISCONNECTED = "Voice input stopped. Use the mic button to start again.";
const BAD_DATA = "The assistant sent a voice reply we couldn't read.";

const decoder = new TextDecoder();
const field = (data: unknown, key: string) =>
  typeof data === "object" &&
  data !== null &&
  typeof (data as Record<string, unknown>)[key] === "string"
    ? ((data as Record<string, unknown>)[key] as string)
    : "";

export function useVoice(sessionId: string | null, handlers: Handlers) {
  const [status, setStatus] = useState<VoiceStatus>("off");
  const [partial, setPartial] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [awaiting, setAwaiting] = useState(0); // utterances sent, reply not back yet
  const [agentSpeaking, setAgentSpeaking] = useState(false);
  const agentAudio = useRef(new Set<HTMLMediaElement>()); // the agent's voice, attached to the page
  const agentTracks = useRef(new Set<RemoteAudioTrack>());
  const agentAudioOn = useRef(true);
  const active = useRef<{ room: Room; sessionId: string } | null>(null);
  const handlersRef = useRef(handlers);
  const generation = useRef(0);
  const starting = useRef<Promise<void> | null>(null);
  const stopping = useRef<Promise<void> | null>(null);

  useEffect(() => {
    handlersRef.current = handlers;
  });

  // Leave the room on unmount; the backend also closes it once the caller is gone.
  useEffect(
    () => () => {
      generation.current += 1;
      void teardown();
    },
    [],
  );

  function reset() {
    setStatus("off");
    setPartial("");
    setAwaiting(0);
    setAgentSpeaking(false);
  }

  // Volume, not el.muted: room.startAudio() unmutes every attached element, while a track's volume
  // persists (LiveKit re-applies it on attach), so "Sound off" stays silent.
  function attachAgentVoice(track: RemoteTrack) {
    const audio = track as RemoteAudioTrack;
    audio.setVolume(agentAudioOn.current ? 1 : 0);
    agentTracks.current.add(audio);
    const el = track.attach();
    agentAudio.current.add(el);
    document.body.appendChild(el);
  }

  function detachAgentVoice(track: RemoteTrack) {
    agentTracks.current.delete(track as RemoteAudioTrack);
    for (const el of track.detach()) {
      agentAudio.current.delete(el);
      el.remove();
    }
  }

  // Disconnect first (so our own Disconnected event is ignored), then tell the backend.
  async function teardown() {
    const current = active.current;
    active.current = null;
    if (!current) return;
    for (const el of agentAudio.current) el.remove();
    agentAudio.current.clear();
    agentTracks.current.clear();
    await current.room.disconnect().catch(() => undefined);
    await stopVoice(current.sessionId).catch(() => undefined);
  }

  function onData(payload: Uint8Array, topic?: string) {
    let data: unknown;
    try {
      data = JSON.parse(decoder.decode(payload));
    } catch {
      return;
    }
    switch (topic) {
      case TOPIC.partial:
        setPartial(field(data, "text"));
        break;
      case TOPIC.user:
        setPartial("");
        setAwaiting((n) => n + 1);
        handlersRef.current.onUserText(field(data, "text"));
        break;
      case TOPIC.reply:
        setAwaiting((n) => Math.max(0, n - 1));
        try {
          handlersRef.current.onReply(parseMessageResponse(data));
        } catch {
          setError(BAD_DATA);
        }
        break;
      case TOPIC.tts: {
        const state = field(data, "state");
        setAgentSpeaking(state === "speaking");
        if (state === "unavailable")
          handlersRef.current.onSpeakFallback(field(data, "text"));
        break;
      }
      case TOPIC.error:
        setAwaiting((n) => Math.max(0, n - 1));
        setError(field(data, "message") || START_FAILED);
        break;
    }
  }

  async function start() {
    if (!sessionId || active.current || starting.current || stopping.current)
      return;
    const attempt = ++generation.current;
    const pending = connect(sessionId, attempt);
    starting.current = pending;
    try {
      await pending;
    } finally {
      if (starting.current === pending) starting.current = null;
    }
  }

  async function connect(id: string, attempt: number) {
    const cancelled = () => attempt !== generation.current;
    setError(null);
    setStatus("connecting");
    try {
      const { Room, RoomEvent, Track } = await import("livekit-client");
      if (cancelled()) return;
      const voice = await startVoice(id);
      if (cancelled()) {
        await stopVoice(id).catch(() => undefined);
        return;
      }
      const room = new Room();
      let connected = false;
      active.current = { room, sessionId: id };
      room
        .on(RoomEvent.DataReceived, (payload, _participant, _kind, topic) => {
          if (active.current?.room === room && !cancelled())
            onData(payload, topic); // ignore late packets after stop
        })
        .on(RoomEvent.TrackSubscribed, (track) => {
          if (track.kind === Track.Kind.Audio && active.current?.room === room)
            attachAgentVoice(track);
        })
        .on(RoomEvent.TrackUnsubscribed, (track) => {
          if (track.kind === Track.Kind.Audio) detachAgentVoice(track);
        })
        .on(RoomEvent.Disconnected, () => {
          if (!connected || active.current?.room !== room) return; // a failed connect throws below; or we left
          generation.current += 1;
          void teardown();
          reset();
          setError((current) => current ?? DISCONNECTED);
        });
      await room.connect(voice.livekit_url, voice.token);
      connected = true;
      if (cancelled()) return;
      // Still inside the mic click, so the agent's voice may autoplay. If the browser blocks it anyway,
      // voice input still works and every reply is shown on screen.
      await room.startAudio().catch(() => undefined);
      if (cancelled()) return;
      await room.localParticipant.setMicrophoneEnabled(true);
      if (cancelled()) {
        await room.localParticipant
          .setMicrophoneEnabled(false)
          .catch(() => undefined);
        await room.disconnect().catch(() => undefined);
        await teardown();
        return;
      }
      setStatus("listening");
    } catch (err) {
      if (!cancelled()) {
        const message = await startErrorMessage(err);
        if (!cancelled()) setError(message);
      }
      await teardown();
      if (!cancelled()) reset();
    }
  }

  async function stop() {
    if (stopping.current) return stopping.current;
    generation.current += 1;
    setError(null);
    setStatus("stopping");
    const cleanup = (async () => {
      await teardown();
      await starting.current;
      await teardown();
      reset();
    })();
    stopping.current = cleanup;
    try {
      await cleanup;
    } finally {
      if (stopping.current === cleanup) stopping.current = null;
    }
  }

  // Only for speech played outside WebRTC (typed replies, browser fallback voice): echo cancellation
  // doesn't cover it, so the mic is muted while it plays. The agent's WebRTC voice never mutes it.
  async function setMuted(muted: boolean) {
    const current = active.current;
    if (!current) return;
    await current.room.localParticipant
      .setMicrophoneEnabled(!muted)
      .catch(() =>
        setError(
          "Couldn’t change the microphone state. Stop voice input and try again.",
        ),
      );
  }

  // Follows the "Voice on/off" preference for the agent's WebRTC voice.
  function setAgentAudioEnabled(on: boolean) {
    agentAudioOn.current = on;
    for (const track of agentTracks.current) track.setVolume(on ? 1 : 0);
  }

  return {
    status,
    partial,
    error,
    awaiting,
    agentSpeaking,
    start,
    stop,
    setMuted,
    setAgentAudioEnabled,
  };
}

async function startErrorMessage(err: unknown): Promise<string> {
  if (err instanceof ApiError) {
    return err.kind === "session_expired"
      ? "Your conversation expired. Start a new one to use voice."
      : err.message;
  }
  const { MediaDeviceFailure } = await import("livekit-client");
  const failure = MediaDeviceFailure.getFailure(err);
  if (failure === MediaDeviceFailure.PermissionDenied) return MIC_BLOCKED;
  if (failure === MediaDeviceFailure.NotFound) return NO_MIC;
  return START_FAILED;
}
