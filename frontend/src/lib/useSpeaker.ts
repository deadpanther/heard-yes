"use client";

// Speaks assistant replies out loud. First choice: Cartesia audio from the backend
// (POST /chat/sessions/{id}/tts voices the session's latest reply). If that's unavailable
// (not configured, network error, autoplay blocked), the browser's built-in speech reads the
// reply instead, so the assistant is always heard. One reply plays at a time; a newer reply
// or stop() interrupts the current one.

import { useEffect, useRef, useState, useSyncExternalStore } from "react";

const STORAGE_KEY = "assistant-voice-enabled";

type Playing = { audio: HTMLAudioElement; url: string } | null;

const hasBrowserSpeech = () =>
  typeof window !== "undefined" && "speechSynthesis" in window;

// "Read replies aloud" preference: localStorage-backed (in-memory if storage is blocked), read via
// useSyncExternalStore so the server render and first client render agree (default: off).
const listeners = new Set<() => void>();
let memoryPreference: boolean | null = null;

function readPreference(): boolean {
  if (memoryPreference !== null) return memoryPreference;
  try {
    return localStorage.getItem(STORAGE_KEY) === "1";
  } catch {
    return false;
  }
}

function writePreference(value: boolean) {
  try {
    localStorage.setItem(STORAGE_KEY, value ? "1" : "0");
  } catch {
    memoryPreference = value; // storage blocked: remember for this page only
  }
  listeners.forEach((notify) => notify());
}

function subscribe(notify: () => void) {
  listeners.add(notify);
  return () => listeners.delete(notify);
}

export function useSpeaker() {
  const enabled = useSyncExternalStore(subscribe, readPreference, () => false);
  const [speaking, setSpeaking] = useState(false);
  const generation = useRef(0); // bumps on every speak/stop; stale playbacks check it and bail
  const playing = useRef<Playing>(null);
  const enabledRef = useRef(enabled);

  useEffect(() => {
    enabledRef.current = enabled;
  }, [enabled]);

  // Stop any playback when the chat unmounts.
  // eslint-disable-next-line react-hooks/exhaustive-deps -- unmount only
  useEffect(() => () => halt(), []);

  function release() {
    const current = playing.current;
    playing.current = null;
    if (current) {
      current.audio.pause();
      URL.revokeObjectURL(current.url);
    }
    if (hasBrowserSpeech()) window.speechSynthesis.cancel();
  }

  function halt() {
    generation.current += 1;
    release();
  }

  function stop() {
    halt();
    setSpeaking(false);
  }

  function finish(gen: number) {
    if (gen !== generation.current) return; // a newer reply took over
    release();
    setSpeaking(false);
  }

  function speakWithBrowser(gen: number, text: string) {
    if (!hasBrowserSpeech()) return finish(gen); // reply stays readable on screen
    const utterance = new SpeechSynthesisUtterance(text);
    utterance.lang = "en-US";
    utterance.onend = () => finish(gen);
    utterance.onerror = () => finish(gen);
    window.speechSynthesis.speak(utterance);
  }

  // browserOnly: skip the backend (it already told us its voice is unavailable).
  async function speak(
    sessionId: string,
    text: string,
    options: { browserOnly?: boolean } = {},
  ) {
    if (!enabledRef.current || !text.trim()) return;
    halt();
    const gen = generation.current;
    setSpeaking(true);
    if (options.browserOnly) return speakWithBrowser(gen, text);
    try {
      const res = await fetch(
        `/api/chat/sessions/${encodeURIComponent(sessionId)}/tts`,
        {
          method: "POST",
          cache: "no-store",
          signal: AbortSignal.timeout(20_000),
        },
      );
      if (!res.ok) throw new Error(`TTS returned ${res.status}`);
      const blob = await res.blob();
      if (gen !== generation.current) return;
      const url = URL.createObjectURL(blob);
      const audio = new Audio(url);
      playing.current = { audio, url };
      audio.onended = () => finish(gen);
      audio.onerror = () => finish(gen);
      await audio.play();
    } catch (err) {
      if (gen !== generation.current) return;
      console.warn(
        "Cartesia speech unavailable; using the browser's voice",
        err,
      );
      release();
      speakWithBrowser(gen, text);
    }
  }

  function setEnabled(value: boolean) {
    enabledRef.current = value;
    writePreference(value);
    if (!value) stop();
  }

  return { enabled, setEnabled, speaking, speak, stop };
}
