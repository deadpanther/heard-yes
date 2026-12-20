import { Icon } from "@/components/Icon";
import { DEFAULT_CALLBACK_FILTERS, type CallbackFilters as Filters } from "@/lib/staffQueue";

export function CallbackFilters({ value, onChange, first, last, total }: {
  value: Filters;
  onChange: (value: Filters) => void;
  first: number;
  last: number;
  total: number | null;
}) {
  const active = value.query !== "" || value.urgency !== "all" || value.ownership !== "all";
  return <section className="callback-search" aria-label="Find callbacks">
    <div className="callback-search-fields">
      <label className="callback-search-query" htmlFor="callback-search">
        <span>Search callbacks</span>
        <div><Icon name="search" /><input id="callback-search" type="search" value={value.query}
          placeholder="Name, phone, ticket or reason" autoComplete="off" spellCheck={false}
          maxLength={200} onChange={(event) => onChange({ ...value, query: event.target.value })} /></div>
      </label>
      <label htmlFor="callback-priority"><span>Priority</span>
        <select id="callback-priority" value={value.urgency} onChange={(event) => {
          const urgency = event.target.value;
          if (urgency === "all" || urgency === "priority" || urgency === "emergency" || urgency === "urgent" || urgency === "routine")
            onChange({ ...value, urgency });
        }}>
          <option value="all">All priorities</option><option value="priority">Urgent or emergency</option>
          <option value="emergency">Emergency</option><option value="urgent">Urgent</option><option value="routine">Routine</option>
        </select>
      </label>
      <label htmlFor="callback-ownership"><span>Ownership</span>
        <select id="callback-ownership" value={value.ownership} onChange={(event) => {
          const ownership = event.target.value;
          if (ownership === "all" || ownership === "unacknowledged" || ownership === "acknowledged" || ownership === "assigned" || ownership === "unassigned")
            onChange({ ...value, ownership });
        }}>
          <option value="all">Any ownership</option><option value="unacknowledged">Awaiting ownership</option>
          <option value="acknowledged">Acknowledged</option>
          <option value="assigned">Assigned, awaiting acceptance</option>
          <option value="unassigned">Unassigned</option>
        </select>
      </label>
    </div>
    <div className="callback-search-summary">
      <p role="status">{total === null ? 'Searching callbacks…' : `Showing ${first}–${last} of ${total} matching callbacks.`}</p>
      {active && <button type="button" className="staff-link" onClick={() => onChange(DEFAULT_CALLBACK_FILTERS)}>Clear search and filters</button>}
    </div>
    <p className="callback-search-scope">Search covers the full saved history and unsaved requests in this worker, within the selected status. Names and phone numbers stay out of URLs.</p>
  </section>;
}
