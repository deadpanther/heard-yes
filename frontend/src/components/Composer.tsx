"use client";

import { useRef, type FormEvent, type KeyboardEvent } from "react";
import { MAX_MESSAGE_LENGTH } from "@/lib/api";
import type { VoiceStatus } from "@/lib/useVoice";
import { Icon } from "./Icon";

type VoiceProps = {
  status: VoiceStatus;
  partial: string;
  error: string | null;
  disabled: boolean;
  onToggle: () => void;
};
type Props = {
  value: string;
  onChange: (value: string) => void;
  onSend: (text: string) => void;
  disabled: boolean;
  placeholder: string;
  voice: VoiceProps;
};

export function Composer({
  value,
  onChange,
  onSend,
  disabled,
  placeholder,
  voice,
}: Props) {
  const ref = useRef<HTMLTextAreaElement>(null);
  const text = value.trim();
  const on = voice.status !== "off";
  function submit(e?: FormEvent) {
    e?.preventDefault();
    if (!disabled && text) {
      onSend(text);
      ref.current?.focus();
    }
  }
  function onKeyDown(e: KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      submit();
    }
  }
  return (
    <form onSubmit={submit} className="composer">
      {voice.error && (
        <p role="alert" className="voice-error">
          {voice.error}
        </p>
      )}
      {on && (
        <p role="status" className="voice-status">
          <span
            className={`status-dot ${voice.status === "listening" ? "is-listening" : ""}`}
          />
          {voice.status === "stopping" ? (
            "Stopping your microphone…"
          ) : voice.status === "connecting" ? (
            "Connecting your microphone…"
          ) : voice.partial ? (
            // Shown, not announced: a screen reader re-reading every partial would talk over the caller.
            <span aria-hidden="true">{voice.partial}</span>
          ) : (
            "Listening. Speak naturally, or tap the mic to stop."
          )}
        </p>
      )}
      <div className="composer-field">
        <label htmlFor="composer" className="sr-only">
          Your message
        </label>
        <textarea
          id="composer"
          ref={ref}
          rows={1}
          value={value}
          onChange={(e) => onChange(e.target.value)}
          onKeyDown={onKeyDown}
          readOnly={disabled}
          maxLength={MAX_MESSAGE_LENGTH}
          placeholder={placeholder}
          aria-describedby="composer-hint"
          aria-disabled={disabled}
        />
        <button
          type="button"
          onClick={voice.onToggle}
          disabled={voice.disabled || voice.status === "stopping"}
          aria-pressed={on}
          aria-label={on ? "Stop voice input" : "Start voice input"}
          title={on ? "Stop voice input" : "Talk instead of typing"}
          className={`mic-button ${on ? "mic-active" : ""}`}
        >
          <Icon name="mic" />
        </button>
        <button
          type="submit"
          disabled={disabled || !text}
          className="send-button"
          aria-label="Send message"
        >
          <span>Send</span><Icon name="arrow" />
        </button>
      </div>
      <div className="composer-footer">
        <p id="composer-hint">
          <span className="desktop-hint">
            Enter to send · Shift + Enter for a new line
          </span>
          <span className="mobile-hint">
            Type a message or use your microphone
          </span>
        </p>
        {value.length > MAX_MESSAGE_LENGTH - 200 && (
          <span className="character-count">{MAX_MESSAGE_LENGTH - value.length} characters left</span>
        )}
      </div>
    </form>
  );
}
