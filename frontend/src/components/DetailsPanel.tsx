import type { ActiveAgent } from "@/lib/api";
import { brand } from "@/lib/brand";
import { Icon } from "./Icon";

type Props = {
  activeAgent: ActiveAgent | null;
  callerDetails: Record<string, string | null>;
  escalationTicket: string | null;
};
const humanize = (key: string) => {
  const text = key.replace(/[_-]+/g, " ").trim();
  return text.charAt(0).toUpperCase() + text.slice(1);
};

export function DetailsPanel({
  activeAgent,
  callerDetails,
  escalationTicket,
}: Props) {
  const details = Object.entries(callerDetails).filter(
    (entry): entry is [string, string] => entry[1] !== null && entry[1] !== "",
  );
  return (
    <aside className="care-sidebar" aria-label="Conversation help and details">
      <section className="care-guide">
        <span className="eyebrow">HOW IT WORKS</span>
        <h2>A clear next step.</h2>
        <p>A little help with the planning. We’ll read back appointment changes before you confirm.</p>
        <ol className="care-steps">
          <li>
            <span>01</span>
            <div>
              <h3>Tell us what you need</h3>
              <p>Ask a question or tell us about the visit you have in mind.</p>
            </div>
          </li>
          <li>
            <span>02</span>
            <div>
              <h3>Check the details</h3>
              <p>We’ll read back the plan so you can make sure it’s right.</p>
            </div>
          </li>
          <li>
            <span>03</span>
            <div>
              <h3>Confirm when you’re ready</h3>
              <p>Changes need your confirmation. You can ask for something different.</p>
            </div>
          </li>
        </ol>
        <div className="guide-flower" aria-hidden="true">
          <Icon name="plus" />
        </div>
      </section>
      <details className="session-details">
        <summary>
          <span>
            <Icon name="chat" />
            Conversation details
          </span>
          <Icon name="chevron" />
        </summary>
        <div className="details-content">
          <p className="detail-label">Helping you with</p>
          <p>
            {activeAgent === "scheduling"
              ? "Appointment scheduling"
              : "Front-desk assistance"}
          </p>
          <p className="detail-label">Information shared in this chat</p>
          {details.length ? (
            <dl>
              {details.map(([key, value]) => (
                <div key={key}>
                  <dt>{humanize(key)}</dt>
                  <dd>{value}</dd>
                </div>
              ))}
            </dl>
          ) : (
            <p className="muted">Details will appear here as you share them.</p>
          )}
        </div>
      </details>
      {escalationTicket && (
        <section className="ticket-notice" role="status">
          <h2>Follow-up request recorded</h2>
          <p>
            Reference <strong>{escalationTicket}</strong>. Staff must review this
            request. A ticket does not confirm a callback or alert delivery.{" "}
            {brand.followUp}
          </p>
        </section>
      )}
      <div className="privacy-note">
        <Icon name="shield" />
        <p>
          Reply sound is off by default; you can turn it on above. Only turn on
          your microphone when you’re ready to speak.
        </p>
      </div>
    </aside>
  );
}
