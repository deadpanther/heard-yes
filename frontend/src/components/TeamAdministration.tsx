"use client";

import { useEffect, useImperativeHandle, useRef, useState, type FormEvent, type Ref } from "react";
import {
  applyMemberChange, enrollStaff, getTeam, memberControls, parseStaffRole, revokeStaff, rotateStaffToken,
  TeamAdminError, type Enrollment, type IssuedAccess, type MemberChange, type StaffRole, type TeamMember, type TeamView,
} from "@/lib/teamAdminApi";
import "./team-administration.css";

export type TeamAdministrationHandle = { signOut: () => void };
type Access = { kind: "signed-out" } | { kind: "signing-in" } | { kind: "ready"; token: string; view: TeamView };
type Confirmation = { kind: "enroll"; enrollment: Enrollment } | { kind: "revoke" | "rotate"; member: TeamMember };
type IssuedCredential = { staffId: string; token: string };

const ROLE_LABELS: Record<StaffRole, string> = {
  operator: "Front desk / operator", nurse: "Nurse", clinician: "Clinician", admin: "Administrator", auditor: "Auditor",
};
const ROLE_HELP: Record<StaffRole, string> = {
  operator: "Operational front-desk work.", nurse: "Nursing review where enabled.",
  clinician: "Clinical review where enabled.", admin: "Includes business setup and team access management.",
  auditor: "Read and audit access; no team management.",
};
const dateLabel = (value: string) => new Date(value).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });

export function TeamMembers({ view, blocked, onAction }: {
  view: TeamView; blocked: boolean; onAction: (kind: "revoke" | "rotate", member: TeamMember) => void;
}) {
  return <ul className="team-members" aria-label="Staff members">{view.members.map((member) => {
    const controls = memberControls(member, view.members, blocked);
    return <li key={member.id} className="team-member">
      <div className="team-member-heading"><div><h3>{member.id}{member.id === view.actor_id && <small> You</small>}</h3>
        <p>{ROLE_LABELS[member.role]} · {member.auth_method === "local_token" ? "Personal credential" : "Organization sign-in"}</p></div>
        <span className={`team-status${member.active ? "" : " team-status--inactive"}`}>{member.active ? "Active" : "Revoked"}</span></div>
      <p className="team-help">Enrolled {dateLabel(member.created_at)} · Revision {member.revision}</p>
      <div className="team-member-actions"><button type="button" className="team-secondary" disabled={!controls.canRotate}
        aria-label={`Rotate credential for ${member.id}`} onClick={() => onAction("rotate", member)}>Rotate credential</button>
        <button type="button" className="team-secondary team-danger" disabled={!controls.canRevoke}
          aria-label={`Revoke access for ${member.id}`} onClick={() => onAction("revoke", member)}>Revoke access</button></div>
      {controls.lastAdmin && <p className="team-help">Last active admin. Enroll another admin before revoking this access.</p>}
      {member.active && member.auth_method === "oidc" && <p className="team-help">Organization credentials are managed by your identity provider. Access here can still be revoked.</p>}
    </li>;
  })}</ul>;
}

export function TeamEnrollmentForm({ draft, roles, blocked, onChange, onSubmit }: {
  draft: Enrollment; roles: StaffRole[]; blocked: boolean;
  onChange: (draft: Enrollment) => void; onSubmit: (event: FormEvent<HTMLFormElement>) => void;
}) {
  return <form onSubmit={onSubmit} className="team-enrollment">
    <label htmlFor="team-staff-id">Staff identifier</label><input id="team-staff-id" value={draft.staff_id}
      onChange={(event) => onChange({ ...draft, staff_id: event.target.value })} disabled={blocked}
      maxLength={80} pattern="[a-zA-Z0-9][a-zA-Z0-9._\-]*" required autoComplete="off" spellCheck={false}
      aria-describedby="team-id-help" placeholder="e.g. alex-desk" />
    <p className="team-help" id="team-id-help">Use a stable identifier for one person: letters, numbers, dots, underscores or hyphens. An existing identifier cannot be reused.</p>
    <label htmlFor="team-role">Access role</label><select id="team-role" value={draft.role} disabled={blocked}
      aria-describedby="team-role-help" onChange={(event) => onChange({ ...draft, role: parseStaffRole(event.target.value) })}>
      {roles.map((role) => <option value={role} key={role}>{ROLE_LABELS[role]}</option>)}</select>
    <p className="team-help" id="team-role-help">{ROLE_HELP[draft.role]}</p>
    <button className="team-primary" disabled={blocked || !draft.staff_id.trim()}>Review enrollment</button>
    <p className="team-help">You will receive a personal credential once. Share it directly through a secure channel. No email is sent.</p>
  </form>;
}

export function TeamConfirmationContent({ confirmation, self, busy, close, confirm }: {
  confirmation: Confirmation; self: boolean; busy: boolean; close: () => void; confirm: () => void;
}) {
  const title = confirmation.kind === "enroll" ? "Enroll this staff member?" : confirmation.kind === "revoke" ? "Revoke this access?" : "Rotate this credential?";
  return <><h2 id="team-confirm-title">{title}</h2>
    {confirmation.kind === "enroll" ? <><p><strong>{confirmation.enrollment.staff_id}</strong> will receive {ROLE_LABELS[confirmation.enrollment.role].toLowerCase()} access to this business.</p>
      {confirmation.enrollment.role === "admin" && <p className="team-warning">Administrators can enroll and revoke staff and change business setup.</p>}
      <p>A new credential will be shown once. No email will be sent.</p></> : <><p><strong>{confirmation.member.id}</strong> · {ROLE_LABELS[confirmation.member.role]}</p>
        <p>{confirmation.kind === "revoke" ? "Their access to this business will stop immediately. Their history remains available." : "Their current personal credential will stop working immediately. Give the replacement to the correct person securely."}</p>
        {self && <p className="team-warning">{confirmation.kind === "revoke" ? "This is your access. You will be signed out." : "This is your credential. This page will use the replacement; other sessions using the old credential will lose access."}</p>}</>}
    <div className="team-dialog-actions"><button type="button" className="team-secondary" onClick={close} disabled={busy}>Cancel</button>
      <button type="button" className={confirmation.kind === "revoke" ? "team-primary team-revoke" : "team-primary"} onClick={confirm} disabled={busy}>
        {busy ? "Confirming…" : confirmation.kind === "enroll" ? "Enroll staff member" : confirmation.kind === "revoke" ? "Confirm revocation" : "Confirm rotation"}</button></div>
  </>;
}

function ConfirmationDialog(props: Parameters<typeof TeamConfirmationContent>[0]) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => { const current = dialog.current; current?.showModal(); return () => current?.close(); }, []);
  return <dialog ref={dialog} className="team-dialog team-card" aria-labelledby="team-confirm-title" aria-busy={props.busy}
    onCancel={(event) => { event.preventDefault(); if (!props.busy) props.close(); }}><TeamConfirmationContent {...props} /></dialog>;
}

export function TeamIssuedCredential({ issued, revealed, reveal, dismiss }: {
  issued: IssuedCredential; revealed: boolean; reveal: () => void; dismiss: () => void;
}) {
  return <section className="team-card team-issued" aria-labelledby="team-issued-title">
    <p className="team-eyebrow">Credential issued · shown once</p><h2 id="team-issued-title">Access for {issued.staffId}</h2>
    <p>Store this credential securely and share it directly with this person. You cannot retrieve it after dismissal. If it is lost, deliberately rotate it again.</p>
    <label htmlFor="team-issued-token">New personal credential</label><input id="team-issued-token" type={revealed ? "text" : "password"}
      value={issued.token} readOnly autoComplete="off" spellCheck={false} onFocus={(event) => event.target.select()} />
    <div className="team-actions"><button type="button" className="team-secondary" onClick={reveal}>{revealed ? "Hide credential" : "Show credential"}</button>
      <button type="button" className="team-primary" onClick={dismiss}>I have saved it · dismiss</button></div>
  </section>;
}

export function TeamAdministration({ ref, onSessionChange, embedded = false }: {
  ref?: Ref<TeamAdministrationHandle>; onSessionChange?: (signedIn: boolean) => void; embedded?: boolean;
}) {
  const [access, setAccess] = useState<Access>({ kind: "signed-out" });
  const [credential, setCredential] = useState("");
  const [draft, setDraft] = useState<Enrollment>({ staff_id: "", role: "operator" });
  const [confirmation, setConfirmation] = useState<Confirmation | null>(null);
  const [issued, setIssued] = useState<IssuedCredential | null>(null), [revealed, setRevealed] = useState(false);
  const [error, setError] = useState<string | null>(null), [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false), [mustReload, setMustReload] = useState(false);
  const epoch = useRef(0), pending = useRef(false), title = useRef<HTMLHeadingElement>(null);

  useEffect(() => () => { epoch.current += 1; }, []);
  useEffect(() => { onSessionChange?.(access.kind === "ready"); }, [access.kind, onSessionChange]);

  function signOut() {
    epoch.current += 1; pending.current = false;
    setAccess({ kind: "signed-out" }); setCredential(""); setDraft({ staff_id: "", role: "operator" });
    setConfirmation(null); setIssued(null); setRevealed(false); setBusy(false); setMustReload(false);
    setError(null); setNotice(null);
  }
  useImperativeHandle(ref, () => ({ signOut }));

  function failed(reason: unknown) {
    if (reason instanceof TeamAdminError && (reason.kind === "unauthorized" || reason.kind === "forbidden")) signOut();
    setError(reason instanceof TeamAdminError ? reason.message : "The action could not be confirmed. Reload the team before trying again.");
    if (!(reason instanceof TeamAdminError) || ["conflict", "unavailable", "not_found"].includes(reason.kind)) setMustReload(true);
  }
  async function signIn(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); const token = credential.trim(); if (!token || pending.current) return;
    const at = ++epoch.current; pending.current = true;
    setAccess({ kind: "signing-in" }); setCredential(""); setError(null); setNotice(null);
    try {
      const view = await getTeam(token);
      if (at === epoch.current) {
        setAccess({ kind: "ready", token, view }); setMustReload(false);
        setDraft({ staff_id: "", role: view.allowed_roles.includes("operator") ? "operator" : view.allowed_roles[0] });
        title.current?.focus();
      }
    } catch (reason) {
      if (at === epoch.current) { setAccess({ kind: "signed-out" }); failed(reason); }
    } finally { if (at === epoch.current) pending.current = false; }
  }
  async function reload() {
    if (access.kind !== "ready" || pending.current || issued) return;
    const at = epoch.current; pending.current = true; setBusy(true); setError(null); setNotice(null);
    try {
      const view = await getTeam(access.token);
      if (at === epoch.current) { setAccess({ ...access, view }); setMustReload(false); }
    } catch (reason) { if (at === epoch.current) failed(reason); }
    finally { if (at === epoch.current) { pending.current = false; setBusy(false); } }
  }
  async function confirmChange() {
    if (access.kind !== "ready" || !confirmation || pending.current || mustReload || issued) return;
    const at = epoch.current; pending.current = true; setBusy(true); setError(null); setNotice(null);
    try {
      const result: { kind: "issued"; value: IssuedAccess } | { kind: "revoked"; value: MemberChange } =
        confirmation.kind === "enroll" ? { kind: "issued", value: await enrollStaff(access.token, confirmation.enrollment) } :
        confirmation.kind === "rotate" ? { kind: "issued", value: await rotateStaffToken(access.token, { staff_id: confirmation.member.id, revision: confirmation.member.revision }) } :
        { kind: "revoked", value: await revokeStaff(access.token, { staff_id: confirmation.member.id, revision: confirmation.member.revision }) };
      if (at !== epoch.current) return;
      const change = result.value, replacement = result.kind === "issued" ? result.value : null;
      if (!change.member.active && change.member.id === access.view.actor_id) {
        signOut(); setNotice("Your access was revoked. You have been signed out."); return;
      }
      setAccess({ ...access, view: applyMemberChange(access.view, change),
        token: replacement && replacement.member.id === access.view.actor_id ? replacement.issued_token : access.token });
      if (replacement) { setIssued({ staffId: replacement.member.id, token: replacement.issued_token }); setRevealed(false); }
      setConfirmation(null); setDraft({ ...draft, staff_id: "" });
      setNotice(confirmation.kind === "revoke" ? "Access revoked. Previous credentials no longer grant access." : null);
    } catch (reason) { if (at === epoch.current) { setConfirmation(null); failed(reason); } }
    finally { if (at === epoch.current) { pending.current = false; setBusy(false); } }
  }

  const ready = access.kind === "ready" ? access : null;
  const blocked = busy || mustReload || issued !== null || confirmation !== null;
  return <section className="team-administration" aria-label="Team administration">
    <header className="team-heading"><div><p className="team-eyebrow">Open Front Desk · Team access</p>
      <h1 ref={title} tabIndex={-1}>The right access for each person.</h1><p>Manage individual staff access for this business.</p></div>
      {!embedded && access.kind !== "signed-out" && <button type="button" className="team-secondary" onClick={signOut}>Sign out</button>}</header>
    {error && <div className="team-alert team-warning" role="alert">{error}</div>}
    {notice && <div className="team-alert" role="status">{notice}</div>}
    {!ready ? <section className="team-card team-login"><p className="team-eyebrow">Personal administrator</p><h2>Sign in to manage your team</h2>
      <p>Use your personal admin credential or an enrolled organization token. Shared operator access does not grant team administration.</p>
      <form onSubmit={signIn}><label htmlFor="team-credential">Admin credential</label>
        <input id="team-credential" type="password" value={credential} onChange={(event) => setCredential(event.target.value)}
          autoComplete="off" spellCheck={false} disabled={access.kind === "signing-in"} required />
        <button className="team-primary" disabled={access.kind === "signing-in" || !credential.trim()}>{access.kind === "signing-in" ? "Checking access…" : "Continue to team access"}</button></form>
      <p className="team-help">Credentials stay in this page’s memory and clear when you sign out or leave. Ask your operator to enroll the first admin or recover access through the local CLI.</p>
    </section> : <>
      <div className="team-session"><p>Business <strong>{ready.view.clinic_id}</strong> · Signed in as <strong>{ready.view.actor_id}</strong></p>
        <button type="button" className="team-secondary" onClick={reload} disabled={busy || issued !== null || confirmation !== null}>{busy ? "Updating…" : "Reload team"}</button></div>
      {mustReload && <p className="team-warning team-alert" role="status">Reload required before another change. If a credential response was lost, reload and deliberately rotate that member’s credential to issue a replacement.</p>}
      {issued && <TeamIssuedCredential issued={issued} revealed={revealed} reveal={() => setRevealed(!revealed)} dismiss={() => { setIssued(null); setRevealed(false); }} />}
      <div className="team-layout" aria-busy={busy}><section className="team-card"><h2>Staff access</h2><p className="team-help">Active and revoked personal memberships. At least one active admin must remain.</p>
        <TeamMembers view={ready.view} blocked={blocked} onAction={(kind, member) => setConfirmation({ kind, member })} /></section>
        <aside className="team-card"><h2>Enroll a staff member</h2><p className="team-help">Choose an existing role and issue access for one person.</p>
          <TeamEnrollmentForm draft={draft} roles={ready.view.allowed_roles} blocked={blocked} onChange={setDraft} onSubmit={(event) => {
            event.preventDefault(); if (!blocked) setConfirmation({ kind: "enroll", enrollment: { ...draft } });
          }} /></aside></div>
      <section className="team-card team-history"><h2>Recent access history</h2><p className="team-help">Newest {ready.view.history_limit} events at most. Older and operator recovery events may not have a personal acting identity.</p>
        {ready.view.history.length ? <ol>{ready.view.history.map((item) => <li key={item.id}><div><strong>{item.staff_id}</strong><span>{item.action === "created" ? "Enrolled" : item.action === "revoked" ? "Access revoked" : "Credential rotated"} · {item.actor_id ? `by ${item.actor_id}` : "Operator / older event"}</span></div>
          <time dateTime={item.created_at}>{dateLabel(item.created_at)}</time></li>)}</ol> : <p className="team-help">No access events are available.</p>}</section>
      {confirmation && <ConfirmationDialog confirmation={confirmation} self={confirmation.kind !== "enroll" && confirmation.member.id === ready.view.actor_id}
        busy={busy} close={() => setConfirmation(null)} confirm={confirmChange} />}
    </>}
  </section>;
}
