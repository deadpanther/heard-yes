"use client";

import { type FormEvent, useCallback, useEffect, useRef, useState } from "react";
import { WorkspaceShell, AccessHelp } from "@/components/WorkspaceShell";
import { CallbackFilters } from "@/components/CallbackFilters";
import { Icon } from "@/components/Icon";
import { focusedCallback } from "@/lib/workspaceLinks";
import {
  CallbackRequestGate, DEFAULT_CALLBACK_FILTERS, DEFAULT_CALLBACK_VIEW,
  callbackPermissions, changeCallbackView, type CallbackFilters as Filters, type CallbackView,
} from "@/lib/staffQueue";
import {
  getTicket, searchTickets, getRoster, resolveTicket, acknowledgeTicket, handoverTicket, StaffApiError,
  type StaffTicket, type StaffTicketDetail, type TicketFilter, type Urgency, type StaffRoster,
  type StaffMember, type TicketSearchResult,
} from "@/lib/staffApi";

const FILTERS: { value: TicketFilter; label: string }[] = [
  { value: "open", label: "Open" }, { value: "resolved", label: "Resolved" }, { value: "all", label: "All" },
];
const URGENCY_LABEL: Record<Urgency, string> = { emergency: "Emergency", urgent: "Urgent", routine: "Routine" };
const CALLER_FIELDS: [string, string][] = [
  ["dob", "Date of birth"], ["phone", "Phone"], ["callback_number", "Called from (caller ID, unverified)"],
  ["specialty", "Specialty"], ["reason", "Visit reason"],
];
const PAGE_SIZE = 25;
const when = (iso: string | null) => {
  const date = iso ? new Date(iso) : null;
  return date && !Number.isNaN(date.getTime()) ? date.toLocaleString([], { dateStyle: "medium", timeStyle: "short" }) : (iso ?? "");
};
const callerName = (caller: Record<string, string>) => [caller.first_name, caller.last_name].filter(Boolean).join(" ") || "Name not given";
type CallbackAction = { kind: 'accept' } | { kind: 'resolve' } |
  { kind: 'handover'; revision: number; assignee_id: string; reason: string };

export function StaffQueue() {
  const [draft, setDraft] = useState("");
  const [token, setToken] = useState<string | null>(null);
  const [view, setView] = useState(DEFAULT_CALLBACK_VIEW);
  const [result, setResult] = useState<TicketSearchResult | null>(null);
  const [roster, setRoster] = useState<StaffRoster | null>(null);
  const [detail, setDetail] = useState<StaffTicketDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [updatedAt, setUpdatedAt] = useState<Date | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [reloads, setReloads] = useState(0);
  const heading = useRef<HTMLHeadingElement>(null);
  const gate = useRef(new CallbackRequestGate());

  const clearView = useCallback(() => {
    gate.current.invalidate();
    setResult(null);
    setDetail(null);
    setUpdatedAt(null);
    setBusy(null);
  }, []);
  const signOut = useCallback(() => {
    clearView();
    setToken(null);
    setDraft("");
    setRoster(null);
    setView(DEFAULT_CALLBACK_VIEW);
  }, [clearView]);
  const fail = useCallback((problem: unknown) => {
    setError(problem instanceof StaffApiError ? problem.message : "Something went wrong. Please try again.");
    if (problem instanceof StaffApiError && ['unauthorized', 'disabled', 'forbidden'].includes(problem.kind)) signOut();
  }, [signOut]);

  useEffect(() => {
    if (!token) return;
    let live = true;
    const currentView = gate.current.start('view');
    const refresh = async () => {
      if (!live || !currentView()) return;
      const current = gate.current.start('list');
      try {
        const [found, team] = await Promise.all([
          searchTickets(token, { ...view, page_size: PAGE_SIZE }), getRoster(token),
        ]);
        if (!live || !current()) return;
        if (view.page > Math.max(1, found.pages)) {
          clearView();
          setView({ ...view, page: Math.max(1, found.pages) });
          return;
        }
        setResult(found);
        setRoster(team);
        setUpdatedAt(new Date());
      } catch (problem) { if (live && current()) fail(problem); }
    };
    // Debounce typing; every view change has already invalidated old requests synchronously.
    const initial = setTimeout(() => void refresh(), view.query ? 200 : 0);
    const timer = setInterval(() => { if (document.visibilityState === 'visible') void refresh(); }, 30_000);
    return () => { live = false; clearTimeout(initial); clearInterval(timer); };
  }, [token, view, reloads, clearView, fail]);

  function changeView(next: CallbackView) {
    clearView();
    setError(null);
    setView(next);
  }
  function changeFilters(filters: Filters) { changeView(changeCallbackView(view, filters)); }
  function signIn(event: FormEvent) {
    event.preventDefault();
    if (!draft.trim()) return;
    clearView();
    const focus = focusedCallback(window.location.hash);
    if (focus) setView({ ...DEFAULT_CALLBACK_VIEW, status: "all", query: focus });
    setToken(draft.trim());
    setDraft("");
    setError(null);
    heading.current?.focus();
  }
  async function toggle(ticketId: string) {
    if (!token) return;
    const current = gate.current.start('detail');
    if (detail?.ticket_id === ticketId) return setDetail(null);
    setDetail(null);
    try {
      const loaded = await getTicket(token, ticketId);
      if (current()) setDetail(loaded);
    } catch (problem) { if (current()) fail(problem); }
  }
  async function act(ticket: StaffTicket, action: CallbackAction) {
    if (!token || busy) return;
    const current = gate.current.start('action');
    setBusy(ticket.ticket_id);
    setError(null);
    try {
      if (action.kind === 'accept') await acknowledgeTicket(token, ticket.ticket_id, ticket.revision);
      else if (action.kind === 'resolve') await resolveTicket(token, ticket.ticket_id, ticket.revision);
      else await handoverTicket(token, ticket.ticket_id, {
        revision: action.revision, assignee_id: action.assignee_id, reason: action.reason,
      });
      if (!current()) return;
      clearView();
      heading.current?.focus();
      setReloads((value) => value + 1);
    } catch (problem) {
      if (!current()) return;
      setBusy(null);
      fail(problem);
      if (problem instanceof StaffApiError && ['conflict', 'invalid', 'not_found'].includes(problem.kind)) {
        clearView();
        setReloads((value) => value + 1);
      }
    }
  }

  const tickets = result?.tickets ?? [];
  return <div className="staff-shell">
    <WorkspaceShell page="callbacks" admin={roster?.actor.role === 'admin'}
      onSignOut={token ? () => { signOut(); setError(null); heading.current?.focus(); } : undefined}>
    <main className="staff-main">
      <p className="eyebrow">STAFF WORKSPACE</p>
      <h1 ref={heading} tabIndex={-1}>Keep the conversation moving.</h1>
      <p className="staff-intro">Calls the assistant handed to staff. Open requests come first, then emergencies, urgent calls and the oldest calls.</p>
      {error && <p className="staff-error" role="alert">{error}</p>}
        {!token ? (
          <div className="staff-access-layout">
            <section className="staff-access-story" aria-labelledby="staff-access-heading">
              <span className="staff-access-icon"><Icon name="chat" /></span>
              <h2 id="staff-access-heading">A thoughtful handoff starts here.</h2>
              <p>See why someone needs a person, read the conversation, and take ownership of the next step.</p>
              <ol><li><span>01</span><div><strong>Read the context</strong><p>Urgent calls appear first, with the details shared so far.</p></div></li>
                <li><span>02</span><div><strong>Acknowledge ownership</strong><p>Let the team know who is following up.</p></div></li>
                <li><span>03</span><div><strong>Record the outcome</strong><p>Resolve the request after the follow-up is complete.</p></div></li></ol>
            </section>
          <form className="staff-signin" onSubmit={signIn}>
            <p className="eyebrow">AUTHORIZED STAFF</p><h2>Open the callback queue</h2>
            <label htmlFor="staff-token">Staff token</label>
            <input
              id="staff-token"
              type="password"
              autoComplete="off"
              spellCheck={false}
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
            />
            <button
              type="submit"
              className="primary-button"
              disabled={!draft.trim()}
            >
              Open queue
            </button>
            <p>
              The token is kept in this tab only. Reloading or closing the page
              signs you out.
            </p>
            <AccessHelp />
          </form>
          </div>
        ) : <>
          <div className="staff-overview" role="group" aria-label="Search total and current page">
            <div><span>Matching callbacks</span><strong>{result?.total ?? '—'}</strong></div>
            <div><span>Awaiting ownership on this page</span><strong>{result ? tickets.filter((ticket) => ticket.status === 'open' && !ticket.acknowledged_at).length : '—'}</strong></div>
            <div><span>Priority follow-ups on this page</span><strong>{result ? tickets.filter((ticket) => ticket.status === 'open' && ticket.urgency !== 'routine').length : '—'}</strong></div>
          </div>
          <div className="staff-toolbar">
            <div className="staff-filters" role="group" aria-label="Show">
              {FILTERS.map((filter) => <button key={filter.value} type="button" aria-pressed={view.status === filter.value}
                onClick={() => { if (view.status !== filter.value) changeView(changeCallbackView(view, { status: filter.value })); }}>{filter.label}</button>)}
            </div>
            <span className="staff-updated">{updatedAt ? `Updated ${updatedAt.toLocaleTimeString([], { timeStyle: 'short' })}` : 'Loading…'}</span>
            <button type="button" className="staff-link" onClick={() => { clearView(); setError(null); setReloads((value) => value + 1); }}><Icon name="refresh" /> Refresh</button>
          </div>
          <CallbackFilters value={view} onChange={changeFilters} total={result?.total ?? null}
            first={tickets.length ? (view.page - 1) * PAGE_SIZE + 1 : 0} last={tickets.length ? (view.page - 1) * PAGE_SIZE + tickets.length : 0} />
          {!result ? <div className="staff-empty" role="status"><Icon name={error ? 'refresh' : 'clock'} />
            <h2>{error ? 'Callbacks could not be loaded' : 'Searching callbacks'}</h2>
            <p>{error ? 'Use Refresh to try again. No request has been changed.' : 'Checking the full history for your team.'}</p></div>
            : tickets.length === 0 ? <div className="staff-empty"><Icon name="search" /><h2>No matching callbacks</h2>
              <p>Try another name, phone number or ticket, or clear your search and filters. The selected status stays the same.</p>
              <button type="button" className="staff-link" onClick={() => changeFilters(DEFAULT_CALLBACK_FILTERS)}>Clear search and filters</button></div>
              : <ul className="staff-list">{tickets.map((ticket) => <TicketCard key={ticket.ticket_id} ticket={ticket}
                detail={detail?.ticket_id === ticket.ticket_id ? detail : null} roster={roster} busy={busy !== null}
                onToggle={() => void toggle(ticket.ticket_id)} onAction={(action) => void act(ticket, action)} />)}</ul>}
          {result && <nav className="callback-pagination" aria-label="Callback pages">
            <button type="button" className="staff-link" disabled={!result.has_previous || busy !== null}
              onClick={() => changeView({ ...view, page: view.page - 1 })}>Previous</button>
            <p role="status">Page {result.pages ? result.page : 1} of {Math.max(1, result.pages)} · {result.total} matching callbacks</p>
            <button type="button" className="staff-link" disabled={!result.has_next || busy !== null}
              onClick={() => changeView({ ...view, page: view.page + 1 })}>Next</button>
          </nav>}
        </>}
    </main>
  </WorkspaceShell></div>;
}

export function TicketCard({ ticket, detail, roster, busy, onToggle, onAction }: {
  ticket: StaffTicket; detail: StaffTicketDetail | null; roster: StaffRoster | null; busy: boolean;
  onToggle: () => void; onAction: (action: CallbackAction) => void;
}) {
  const [handingOver, setHandingOver] = useState(false);
  const permissions = roster ? callbackPermissions(ticket, roster) : null;
  return <li className={`staff-ticket urgency-${ticket.urgency}`}>
    <div className="staff-ticket-head"><span className={`staff-badge badge-${ticket.urgency}`}>{URGENCY_LABEL[ticket.urgency]}</span>
      <h2>{callerName(ticket.caller)}</h2><span className="staff-meta">{ticket.ticket_id} · {when(ticket.created_at)}</span></div>
    <p className="staff-reason">{ticket.reason}</p>
    <dl className="staff-facts">
      {CALLER_FIELDS.filter(([key]) => ticket.caller[key]).map(([key, label]) => <div key={key}><dt>{label}</dt><dd>{ticket.caller[key]}</dd></div>)}
      <div><dt>Identity</dt><dd>{ticket.verified_patient_id ? `Verified (${ticket.verified_patient_id})` : 'Not verified'}</dd></div>
      <div><dt>{ticket.status === 'resolved' ? 'Resolved' : 'Call back'}</dt><dd>{ticket.status === 'resolved' ? when(ticket.resolved_at) : ticket.callback_eta}</dd></div>
      {ticket.requested_action && <div className="staff-wide"><dt>Was in the middle of</dt><dd>{ticket.requested_action}</dd></div>}
    </dl>
    <div className="callback-ownership" role="status">
      {ticket.acknowledged_at ? <p>Accepted by <strong>{ticket.acknowledged_by}</strong> · {when(ticket.acknowledged_at)}</p>
        : ticket.assigned_to ? <p>Assigned to <strong>{ticket.assigned_to}</strong> · <strong>Awaiting acceptance</strong></p>
          : <p>{ticket.status === 'open' ? 'Unassigned · awaiting ownership' : 'No ownership was accepted'}</p>}
      {ticket.assigned_to && <p className="callback-assignment-meta">Assigned by {ticket.assigned_by} · {when(ticket.assigned_at)}</p>}
    </div>
    <div className="staff-actions">
      {permissions?.accept && <button type="button" className="primary-button" disabled={busy}
        onClick={() => onAction({ kind: 'accept' })}>{ticket.assigned_to ? 'Accept handover' : 'Acknowledge ownership'}</button>}
      {permissions?.handover && <button type="button" className="staff-link" disabled={busy} aria-expanded={handingOver}
        onClick={() => setHandingOver(!handingOver)}>{handingOver ? 'Close handover' : ticket.assigned_to || ticket.acknowledged_by ? 'Hand over' : 'Assign callback'}</button>}
      <button type="button" className="staff-link" aria-expanded={detail !== null} onClick={onToggle}>{detail ? 'Hide call' : 'View call'}</button>
      {permissions?.resolve && <button type="button" className="primary-button" disabled={busy}
        onClick={() => onAction({ kind: 'resolve' })}><Icon name="check" /> Mark resolved</button>}
    </div>
    {handingOver && permissions?.handover && roster && <CallbackHandoverForm ticket={ticket} members={roster.members} busy={busy}
      onCancel={() => setHandingOver(false)} onSubmit={(handover) => onAction({ kind: 'handover', ...handover })} />}
    {detail && <ol className="staff-transcript" aria-label="Call transcript">
      {detail.transcript.length === 0 ? <li>No transcript was saved for this call.</li> : detail.transcript.map((line, index) =>
        <li key={index} className={line.speaker === 'caller' ? 'from-caller' : ''}><strong>{line.speaker === 'caller' ? 'Caller' : 'Assistant'}</strong>{line.text}</li>)}
    </ol>}
  </li>;
}

export function CallbackHandoverForm({ ticket, members, busy, onSubmit, onCancel }: {
  ticket: StaffTicket; members: StaffMember[]; busy: boolean;
  onSubmit: (handover: { revision: number; assignee_id: string; reason: string }) => void; onCancel: () => void;
}) {
  const [revision] = useState(ticket.revision);
  const [assignee, setAssignee] = useState('');
  const [reason, setReason] = useState('');
  const candidates = members.filter((member) => member.id !== (ticket.assigned_to ?? ticket.acknowledged_by));
  const stale = revision !== ticket.revision;
  return <form className="callback-handover" aria-label={`Hand over ${ticket.ticket_id}`} onSubmit={(event) => {
    event.preventDefault();
    if (!stale && !busy && reason.trim() && candidates.some((member) => member.id === assignee))
      onSubmit({ revision, assignee_id: assignee, reason: reason.trim() });
  }}>
    <h3>Choose who follows up next</h3>
    <p>Assignment asks a teammate to take this request. They must accept it themselves.</p>
    {stale && <p role="alert">This callback changed while you were writing. Close this form and review the latest ownership before trying again.</p>}
    <label htmlFor={`assignee-${ticket.ticket_id}`}>Assign to</label>
    <select id={`assignee-${ticket.ticket_id}`} value={assignee} required disabled={busy || stale}
      onChange={(event) => setAssignee(event.target.value)}><option value="">Choose an active team member</option>
      {candidates.map((member) => <option key={member.id} value={member.id}>{member.id} · {member.role}</option>)}</select>
    {candidates.length === 0 && <p>No other active team member is available. Ask an owner to enroll a teammate.</p>}
    <label htmlFor={`handover-reason-${ticket.ticket_id}`}>Handover reason</label>
    <textarea id={`handover-reason-${ticket.ticket_id}`} value={reason} required maxLength={1000} rows={3} disabled={busy || stale}
      onChange={(event) => setReason(event.target.value)} placeholder="What should your teammate do next?" />
    <div className="callback-handover-actions"><button type="submit" className="primary-button"
      disabled={busy || stale || !reason.trim() || !candidates.some((member) => member.id === assignee)}>Assign · awaiting acceptance</button>
      <button type="button" className="staff-link" onClick={onCancel}>Cancel</button></div>
  </form>;
}
