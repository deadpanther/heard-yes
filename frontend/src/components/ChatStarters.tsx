import { brand } from "@/lib/brand";
import { Icon } from "@/components/Icon";

const STARTERS = [
  { icon: "calendar", label: brand.clinical ? "Book an appointment" : "Plan a visit",
    description: "Find a time that works for you", text: "I'd like to book an appointment." },
  { icon: "refresh", label: "Reschedule a visit", description: "Find a different day or time",
    text: "I'd like to reschedule an appointment." },
  { icon: "clock", label: "Manage an appointment", description: "Check the details of a booking",
    text: "I'd like help with an existing appointment." },
  { icon: "pin", label: "Hours and locations", description: "Plan ahead before you arrive", text: brand.hoursPrompt },
] satisfies { icon: "calendar" | "refresh" | "clock" | "pin"; label: string; description: string; text: string }[];

export function ChatStarters({ disabled, onSelect }: { disabled: boolean; onSelect: (text: string) => void }) {
  return <div className="starter-section">
    <p>A good place to start</p>
    <div className="starter-options">{STARTERS.map((starter) =>
      <button key={starter.label} type="button" disabled={disabled} onClick={() => onSelect(starter.text)}>
        <Icon name={starter.icon} /><span><strong>{starter.label}</strong><small>{starter.description}</small></span><Icon name="arrow" />
      </button>)}</div>
  </div>;
}
