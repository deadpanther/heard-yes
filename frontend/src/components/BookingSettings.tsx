"use client";

import { type FormEvent, type Ref, useEffect, useId, useImperativeHandle, useRef, useState } from "react";
import {
  type BookingCatalog, type BookingEditor, type BookingEditorAction, type BookingException, type BookingPolicy,
  type BookingProvider, type BookingSettingsView, type BookingWindow, type Weekday,
  BookingSettingsError, bookingDirty, bookingEditor, getBookingCatalog, getBookingSettings,
  saveBookingSettings, updateBookingEditor, weekdays,
} from "@/lib/bookingSettingsApi";

type Access = { kind: "signed-out" } | { kind: "loading" } | { kind: "ready"; token: string; catalog: BookingCatalog };
const dayLabels: Record<Weekday, string> = { mon: "Monday", tue: "Tuesday", wed: "Wednesday", thu: "Thursday", fri: "Friday", sat: "Saturday", sun: "Sunday" };
const clockLabel = (timezone: string) => timezone === "server-local" ? "Server local time (CLINIC_TIMEZONE is unset)" : timezone;
const defaultWindow = (provider: BookingProvider): BookingWindow => ({ start: "09:00", end: "17:00", location: provider.locations[0] ?? "" });

function WindowFields({ value, provider, label, change }: {
  value: BookingWindow; provider: BookingProvider; label: string; change: (value: BookingWindow) => void;
}) {
  const id = useId();
  return <div className="booking-window-fields">
    <label htmlFor={`${id}-start`}>{label} start<input id={`${id}-start`} type="time" step={60} required value={value.start} onChange={(e) => change({ ...value, start: e.target.value })} /></label>
    <label htmlFor={`${id}-end`}>{label} end<input id={`${id}-end`} type="time" step={60} required value={value.end} onChange={(e) => change({ ...value, end: e.target.value })} /></label>
    <label htmlFor={`${id}-location`}>{label} location<select id={`${id}-location`} required value={value.location} onChange={(e) => change({ ...value, location: e.target.value })}>
      {!provider.locations.length && <option value="">No source locations</option>}
      {provider.locations.map((location) => <option key={location} value={location}>{location}</option>)}
    </select></label>
  </div>;
}

function exceptionOfKind(kind: string, date: string, provider: BookingProvider): BookingException {
  if (kind === "hours") return { kind, date, windows: [defaultWindow(provider)] };
  if (kind === "time_off") return { kind, date, start: "12:00", end: "13:00" };
  return { kind: "closed", date };
}

/** Pure controlled form, also used by synthetic render/interaction checks. Parent owns save/auth. */
export function BookingPolicyForm({ view, draft, busy, change }: {
  view: BookingSettingsView; draft: BookingPolicy; busy: boolean; change: (policy: BookingPolicy) => void;
}) {
  const id = useId(), provider = view.provider;
  const exceptionChanged = (index: number, rule: BookingException) => change({ ...draft, exceptions: draft.exceptions.map((item, i) => i === index ? rule : item) });
  return <fieldset disabled={busy} className="booking-policy-fields">
    <section className="booking-card">
      <div className="booking-section-heading"><div><h3>{provider.service}</h3><p>One service and duration per provider. Locations come from the source directory.</p></div><span className="booking-revision">Revision {view.revision}</span></div>
      <p className="booking-clock">Clinic clock: <strong>{clockLabel(view.runtime_timezone)}</strong>. Times use this clock without offsets or overnight windows.</p>
      {draft.timezone !== view.runtime_timezone && <div className="booking-alert" role="alert"><p>The saved timezone is {draft.timezone}. Scheduling is blocked until these hours are reviewed in the current clinic clock.</p>
        <button type="button" className="booking-secondary" onClick={() => change({ ...draft, timezone: view.runtime_timezone })}>Review using runtime timezone</button></div>}
      <div className="booking-duration-fields">{[
        { key: "duration_minutes", label: "Service duration (minutes)", min: 1, max: 480 },
        { key: "buffer_before_minutes", label: "Before buffer (minutes)", min: 0, max: 240 },
        { key: "buffer_after_minutes", label: "After buffer (minutes)", min: 0, max: 240 },
      ].map(({ key, label, min, max }) => <label key={key} htmlFor={`${id}-${key}`}>{label}
        <input id={`${id}-${key}`} type="number" required min={min} max={max} step={1}
          value={key === "duration_minutes" ? draft.duration_minutes : key === "buffer_before_minutes" ? draft.buffer_before_minutes : draft.buffer_after_minutes}
          onChange={(e) => change({ ...draft, [key]: Number(e.target.value) })} /></label>)}</div>
      <p className="booking-help">Both buffers must fit inside a bookable window and clear other appointments and time off. Existing appointments keep their actual times.</p>
    </section>
    <section className="booking-card"><h3>Weekly bookable windows</h3><p>Use separate windows for breaks. No weekly windows means normally closed. Overlaps across locations are not allowed.</p>
      <div className="booking-rule-list">{draft.weekly_windows.map((window, index) => <div className="booking-rule" key={index}>
        <div className="booking-rule-heading"><label htmlFor={`${id}-weekday-${index}`}>Window {index + 1} day<select id={`${id}-weekday-${index}`} value={window.day}
          onChange={(e) => { const day = weekdays.find((d) => d === e.target.value); if (day) change({ ...draft, weekly_windows: draft.weekly_windows.map((item, i) => i === index ? { ...item, day } : item) }); }}>
          {weekdays.map((day) => <option key={day} value={day}>{dayLabels[day]}</option>)}</select></label>
          <button type="button" className="booking-text-button" aria-label={`Remove weekly window ${index + 1}`} onClick={() => change({ ...draft, weekly_windows: draft.weekly_windows.filter((_, i) => i !== index) })}>Remove</button></div>
        <WindowFields value={window} provider={provider} label={`Window ${index + 1}`} change={(value) => change({ ...draft, weekly_windows: draft.weekly_windows.map((item, i) => i === index ? { ...value, day: item.day } : item) })} />
      </div>)}</div>
      <button type="button" className="booking-secondary" disabled={!provider.locations.length || draft.weekly_windows.length >= 168} onClick={() => change({ ...draft, weekly_windows: [...draft.weekly_windows, { ...defaultWindow(provider), day: "mon" }] })}>Add weekly window</button>
    </section>
    <section className="booking-card"><h3>Closed days, special hours and time off</h3><p>Special hours replace the entire date’s normal windows. Closed days override normal hours; time off blocks every location. Use one hours or closed-day override per date.</p>
      <div className="booking-rule-list">{draft.exceptions.map((rule, index) => <div className="booking-rule" key={index}>
        <div className="booking-rule-heading"><strong>Exception {index + 1}</strong><button type="button" className="booking-text-button" aria-label={`Remove exception ${index + 1}`} onClick={() => change({ ...draft, exceptions: draft.exceptions.filter((_, i) => i !== index) })}>Remove</button></div>
        <div className="booking-exception-fields"><label htmlFor={`${id}-date-${index}`}>Exception {index + 1} date<input id={`${id}-date-${index}`} type="date" required value={rule.date} onChange={(e) => exceptionChanged(index, { ...rule, date: e.target.value })} /></label>
          <label htmlFor={`${id}-kind-${index}`}>Exception {index + 1} type<select id={`${id}-kind-${index}`} value={rule.kind} onChange={(e) => exceptionChanged(index, exceptionOfKind(e.target.value, rule.date, provider))}>
            <option value="closed">Closed day</option><option value="hours">Special hours</option><option value="time_off">Time off</option></select></label></div>
        {rule.kind === "hours" && <><div className="booking-rule-list">{rule.windows.map((window, wi) => <div key={wi}>
          <WindowFields value={window} provider={provider} label={`Exception ${index + 1} window ${wi + 1}`} change={(value) => exceptionChanged(index, { ...rule, windows: rule.windows.map((item, i) => i === wi ? value : item) })} />
          <button type="button" className="booking-text-button" disabled={rule.windows.length === 1} aria-label={`Remove exception ${index + 1} window ${wi + 1}`} onClick={() => exceptionChanged(index, { ...rule, windows: rule.windows.filter((_, i) => i !== wi) })}>Remove window</button>
        </div>)}</div><button type="button" className="booking-secondary" disabled={!provider.locations.length || rule.windows.length >= 24} onClick={() => exceptionChanged(index, { ...rule, windows: [...rule.windows, defaultWindow(provider)] })}>Add special-hours window</button></>}
        {rule.kind === "time_off" && <div className="booking-exception-fields">
          <label htmlFor={`${id}-off-start-${index}`}>Time off {index + 1} start<input id={`${id}-off-start-${index}`} type="time" step={60} required value={rule.start} onChange={(e) => exceptionChanged(index, { ...rule, start: e.target.value })} /></label>
          <label htmlFor={`${id}-off-end-${index}`}>Time off {index + 1} end<input id={`${id}-off-end-${index}`} type="time" step={60} required value={rule.end} onChange={(e) => exceptionChanged(index, { ...rule, end: e.target.value })} /></label>
        </div>}
      </div>)}</div>
      <button type="button" className="booking-secondary" disabled={draft.exceptions.length >= 366} onClick={() => change({ ...draft, exceptions: [...draft.exceptions, { kind: "closed", date: "" }] })}>Add date exception</button>
    </section>
  </fieldset>;
}

export type BookingSettingsHandle = { signOut: () => boolean };
export function BookingSettings({ ref, onSessionChange, embedded = false }: {
  ref?: Ref<BookingSettingsHandle>; onSessionChange?: (signedIn: boolean) => void; embedded?: boolean;
} = {}) {
  const id = useId();
  const [access, setAccess] = useState<Access>({ kind: "signed-out" });
  const [credential, setCredential] = useState("");
  const [editor, setEditor] = useState<BookingEditor | null>(null);
  const [selected, setSelected] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const epoch = useRef(0);
  useEffect(() => () => { epoch.current += 1; }, []);
  useEffect(() => { onSessionChange?.(access.kind === "ready"); }, [access.kind, onSessionChange]);
  useEffect(() => {
    if (!editor || !bookingDirty(editor)) return;
    const beforeUnload = (event: BeforeUnloadEvent) => { event.preventDefault(); };
    window.addEventListener("beforeunload", beforeUnload);
    return () => window.removeEventListener("beforeunload", beforeUnload);
  }, [editor]);
  const dispatch = (action: BookingEditorAction) => setEditor((current) => current ? updateBookingEditor(current, action) : current);
  function signOut() {
    epoch.current += 1;
    setAccess({ kind: "signed-out" }); setCredential(""); setEditor(null); setSelected(""); setBusy(false); setError(null); setNotice(null);
  }
  useImperativeHandle(ref, () => ({ signOut: () => {
    if (editor && bookingDirty(editor) && !window.confirm("Discard unpublished booking changes and leave this workspace?")) return false;
    signOut(); return true;
  } }));
  function failed(reason: unknown, saving = false) {
    const failure = reason instanceof BookingSettingsError ? reason : new BookingSettingsError("unavailable", "Booking settings could not be confirmed. Load the latest revision before saving.");
    if (failure.kind === "unauthorized" || failure.kind === "forbidden") signOut();
    if (saving && (failure.kind === "conflict" || failure.kind === "unavailable")) dispatch({ kind: "require-reload" });
    if (failure.kind === "unsupported") {
      setAccess((current) => current.kind === "ready" ? { ...current, catalog: { kind: "unsupported", source: "fhir", message: failure.message } } : current);
      setEditor(null);
    }
    setError(failure.message);
  }
  async function signIn(event: FormEvent) {
    event.preventDefault();
    const token = credential.trim(), at = ++epoch.current;
    if (!token) return;
    setCredential(""); setAccess({ kind: "loading" }); setBusy(true); setError(null); setNotice(null);
    try {
      const catalog = await getBookingCatalog(token);
      if (at !== epoch.current) return;
      setAccess({ kind: "ready", token, catalog });
      if (catalog.kind === "local" && catalog.providers[0]) {
        const provider = catalog.providers[0];
        setSelected(provider.id);
        const view = await getBookingSettings(token, provider.id);
        if (at === epoch.current) setEditor(bookingEditor(view));
      }
    } catch (reason) {
      if (at === epoch.current) { setAccess((current) => current.kind === "loading" ? { kind: "signed-out" } : current); failed(reason); }
    } finally { if (at === epoch.current) setBusy(false); }
  }
  async function loadProvider(providerId: string, reload = false) {
    if (access.kind !== "ready" || !providerId) return;
    if (!reload && editor && bookingDirty(editor) && !window.confirm("Discard unpublished booking changes and switch provider?")) return;
    const at = ++epoch.current;
    setBusy(true); setError(null); setNotice(null);
    if (!reload) { setEditor(null); setSelected(providerId); }
    try {
      const view = await getBookingSettings(access.token, providerId);
      if (at === epoch.current) {
        if (reload) dispatch({ kind: "loaded-latest", view });
        else setEditor(bookingEditor(view));
      }
    } catch (reason) { if (at === epoch.current) failed(reason); }
    finally { if (at === epoch.current) setBusy(false); }
  }
  async function save(event: FormEvent) {
    event.preventDefault();
    if (access.kind !== "ready" || !editor || editor.recovery.kind !== "current" || busy) return;
    const at = ++epoch.current;
    setBusy(true); setError(null); setNotice(null);
    try {
      const view = await saveBookingSettings(access.token, editor.view.provider.id, { base_revision: editor.view.revision, policy: editor.draft });
      if (at === epoch.current) { dispatch({ kind: "saved", view }); setNotice(`Booking settings saved as revision ${view.revision}. New availability uses these rules; existing appointments remain intact.`); }
    } catch (reason) { if (at === epoch.current) failed(reason, true); }
    finally { if (at === epoch.current) setBusy(false); }
  }
  const ready = access.kind === "ready" ? access : null;
  const dirty = editor ? bookingDirty(editor) : false;
  return <section className="booking-settings" aria-labelledby={`${id}-title`}>
    <div className="booking-heading"><div><p className="booking-eyebrow">Booking administration</p><h2 id={`${id}-title`}>Control bookable time.</h2><p>Service duration, preparation, cleanup and date exceptions for the local booking source.</p></div>
      {!embedded && access.kind !== "signed-out" && <button type="button" className="booking-secondary" onClick={() => { if (!dirty || window.confirm("Discard unpublished booking changes and sign out?")) signOut(); }}>Sign out of booking settings</button>}</div>
    {error && <div className="booking-alert booking-alert--error" role="alert">{error}</div>}
    {notice && <div className="booking-alert" role="status">{notice}</div>}
    {!ready ? <section className="booking-card booking-login"><h3>Sign in as a personal admin</h3><p>Use your enrolled admin credential. It stays in this page’s memory and clears on sign-out.</p>
      <form onSubmit={signIn}><label htmlFor={`${id}-credential`}>Admin credential<input id={`${id}-credential`} type="password" autoComplete="off" spellCheck={false} value={credential} required disabled={access.kind === "loading"} onChange={(e) => setCredential(e.target.value)} /></label>
        <button className="booking-primary" disabled={access.kind === "loading" || !credential.trim()}>{access.kind === "loading" ? "Checking access…" : "Load booking settings"}</button></form></section>
      : ready.catalog.kind === "unsupported" ? <section className="booking-card" role="status"><h3>Schedules are managed in your EHR</h3><p>{ready.catalog.message}</p></section>
        : <><div className="booking-card booking-provider"><label htmlFor={`${id}-provider`}>Provider<select id={`${id}-provider`} disabled={busy} value={selected} onChange={(e) => { void loadProvider(e.target.value); }}>
          {!selected && <option value="">Choose a provider</option>}{ready.catalog.providers.map((provider) => <option key={provider.id} value={provider.id}>{provider.name} · {provider.service}</option>)}</select></label>
          <p className="booking-help">Public opening-hours text is separate from these scheduling rules. The local source supports one service per provider.</p>
          {!ready.catalog.providers.length && <p role="status">No providers exist in the local source.</p>}
          {!editor && selected && !busy && <button className="booking-secondary" type="button" onClick={() => { void loadProvider(selected); }}>Retry loading provider</button>}</div>
          {busy && !editor && <p role="status">Loading provider settings…</p>}
          {editor?.view.openings && <section className="booking-card">
            <h3>Upcoming openings</h3>
            <p>Up to five openings in the next seven days ({editor.view.runtime_timezone}), when these rules were loaded or saved. Temporary holds and caller eligibility can affect what a caller is offered.</p>
            {editor.view.openings.length === 0 ? <p>No openings found in this window.</p>
              : <ul>{editor.view.openings.map(({ start, location, duration_minutes }) => <li key={`${start}:${location}`}>
                <time dateTime={start}>{start.replace("T", " at ")}</time> · {duration_minutes} min · {location}
              </li>)}</ul>}
          </section>}
          {editor && <form onSubmit={save} aria-busy={busy}>
            {editor.view.revision === 0 && <p className="booking-help">Source defaults · No booking policy has been saved for this provider. Save to activate these controls.</p>}
            <BookingPolicyForm view={editor.view} draft={editor.draft} busy={busy} change={(draft) => { dispatch({ kind: "change", draft }); setNotice(null); }} />
            {editor.recovery.kind === "compare" && <div className="booking-card booking-recovery" role="status"><h3>Review the latest revision</h3><p>Your draft started at revision {editor.view.revision}. The source is now revision {editor.recovery.latest.revision}. Choose which values to review before saving.</p>
              <div className="booking-actions"><button type="button" className="booking-secondary" onClick={() => { dispatch({ kind: "use-latest" }); setError(null); }}>Use latest values</button>
                <button type="button" className="booking-secondary" onClick={() => { dispatch({ kind: "keep-draft" }); setError(null); setNotice("Draft kept against the latest revision. Review all fields before saving; this replaces that provider’s current policy."); }}>Keep draft for review</button></div></div>}
            <div className="booking-save-bar"><div><strong>{editor.recovery.kind !== "current" ? "Review required" : dirty ? "Unpublished changes" : editor.view.revision === 0 ? "Source defaults" : "Settings saved"}</strong><p>{editor.recovery.kind !== "current" ? "Load the latest revision and choose values before saving." : "Changes apply to new availability and final booking checks."}</p></div>
              <div className="booking-actions"><button type="button" className="booking-secondary" disabled={busy} onClick={() => { void loadProvider(editor.view.provider.id, true); }}>Load latest revision</button>
                <button className="booking-primary" disabled={busy || (!dirty && editor.view.revision > 0) || editor.recovery.kind !== "current" || editor.draft.timezone !== editor.view.runtime_timezone}>{busy ? "Saving…" : "Save booking settings"}</button></div></div>
            <p className="booking-help">{editor.view.updated_by ? `Last saved by ${editor.view.updated_by} · ${editor.view.updated_at}` : "No saved revision."}</p>
          </form>}</>}
  </section>;
}
