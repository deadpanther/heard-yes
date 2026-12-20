import { brand } from "@/lib/brand";
import { Icon } from "./Icon";

export type ChatMessage = {
  id: number;
  role: "assistant" | "user" | "notice";
  text: string;
};

export function MessageBubble({ message }: { message: ChatMessage }) {
  if (message.role === "notice")
    return (
      <li className="conversation-notice">
        <p>{message.text}</p>
      </li>
    );
  const isUser = message.role === "user";
  return (
    <li
      className={`message-row ${isUser ? "message-user" : "message-assistant"}`}
    >
      {!isUser && (
        <span className="assistant-avatar">
          <Icon name={brand.clinical ? "plus" : "chat"} />
        </span>
      )}
      <div className="message-content">
        <span className="message-author">
          {isUser ? "You" : "Front-desk assistant"}
        </span>
        <div className="message-bubble">{message.text}</div>
      </div>
    </li>
  );
}

export function TypingIndicator() {
  return (
    <li className="message-row">
      <span className="assistant-avatar">
        <Icon name={brand.clinical ? "plus" : "chat"} />
      </span>
      <div className="typing-indicator">
        <span className="sr-only">Assistant is thinking</span>
        {[0, 150, 300].map((delay) => (
          <span
            key={delay}
            aria-hidden="true"
            style={{ animationDelay: `${delay}ms` }}
          />
        ))}
      </div>
    </li>
  );
}
