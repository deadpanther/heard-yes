import { useState } from "react";
import { Icon } from "@/components/Icon";
import type { ConnectionChoice } from "@/lib/agentConfigApi";
import { SetupDialog } from "./SetupDialog";

export function ConnectionsSetup({ connections, blocked, busy, changed }: { connections: ConnectionChoice[]; blocked: string[]; busy: boolean; changed: (ids: string[]) => void }) {
  const [filter, setFilter] = useState("All"), [selected, setSelected] = useState<string | null>(null);
  const categories = ["All", ...new Set(connections.filter((c) => c.supported).map((c) => c.category))];
  const detail = connections.find((c) => c.id === selected);
  const available = connections.filter((c) => c.supported && c.server_configured && !blocked.includes(c.id)).length;
  function toggle(connection: ConnectionChoice) {
    const off = blocked.includes(connection.id);
    changed(off ? blocked.filter((id) => id !== connection.id) : [...blocked, connection.id]);
  }
  return <>
    <section className="admin-card setup-section"><p className="admin-eyebrow">4 · Connections</p><div className="setup-card-heading"><div><h2>Connect the tools your business uses</h2><p>Enable approved channels and see exactly what each one needs.</p></div><span className="setup-pill">{available} available</span></div>
      <p className="setup-scope"><Icon name="shield" /><span>External messages and calls still require consent and staff approval. Calendar connectors mirror approved events; booking availability comes from your record system.</span></p>
      <div className="connection-filters" aria-label="Connection categories">{categories.map((category) => <button key={category} type="button" aria-pressed={filter === category} className={filter === category ? "is-current" : ""} onClick={() => setFilter(category)}>{category}</button>)}</div>
      <div className="connection-grid">{connections.filter((c) => c.supported && (filter === "All" || c.category === filter)).map((connection) => {
        const off = blocked.includes(connection.id);
        const status = off ? "Turned off" : connection.server_configured ? connection.sandbox ? "Local preview" : "Server configured" : "Setup needed";
        return <article key={connection.id} className="connection-card"><div className="connection-card-top"><span className="setup-connection-icon"><Icon name={connection.category === "Calendars" ? "calendar" : connection.category === "Phone" ? "phone" : "chat"} /></span><span className={`setup-status${connection.server_configured && !off ? " is-available" : ""}`}>{status}</span></div>
          <h3>{connection.name}</h3><p>{connection.description}</p><div className="connection-card-actions"><button type="button" className="setup-text-button" onClick={() => setSelected(connection.id)}>{connection.server_configured ? "Details & permissions" : "How to set up"}</button>
            <button type="button" className="admin-secondary" disabled={busy || (off && !connection.server_configured)} onClick={() => toggle(connection)}>{off ? "Turn on" : "Turn off"}</button></div>
        </article>;
      })}</div>
      <p className="admin-help">Save setup to apply connection preferences. Turning a connection off blocks new dispatches, including older approved tasks; it cannot recall a send already in progress. Server configuration is not a delivery or access check.</p>
    </section>
    <details className="admin-card setup-section unavailable-connections"><summary>Unavailable integrations</summary>{connections.filter((c) => !c.supported).map((c) => <div key={c.id}><strong>{c.name}</strong><p>{c.setup_help}</p></div>)}</details>
    {detail && <SetupDialog titleId="connection-title" close={() => setSelected(null)}>
      <div className="setup-card-heading"><div><p className="admin-eyebrow">Connection setup</p><h2 id="connection-title">{detail.name}</h2></div><button className="setup-text-button" type="button" onClick={() => setSelected(null)}>Close</button></div>
      <p className="setup-lead">{detail.setup_help}</p>
      {detail.setup_fields.length > 0 && <><h3>Server settings to provide</h3><p className="admin-help">Your operator adds these values on the server. This panel never reads or displays credential values.</p><ul className="connection-required">{detail.setup_fields.map((field) => <li key={field}><code>{field}</code></li>)}</ul></>}
      <div className="setup-permissions"><h3>Declared permissions</h3><p>{detail.permissions.length ? detail.permissions.join(", ") : "No external capabilities"}</p><h3>Data involved</h3><p>{detail.data_categories.length ? detail.data_categories.map((c) => c.replaceAll("_", " ")).join(", ") : "No external data"}</p><h3>Destinations</h3><p>{detail.destinations.length ? detail.destinations.join(", ") : "Stays within this workspace"}</p></div>
      <div className="setup-dialog-actions"><button type="button" className="admin-primary" onClick={() => setSelected(null)}>Back to connections</button></div>
    </SetupDialog>}
  </>;
}
