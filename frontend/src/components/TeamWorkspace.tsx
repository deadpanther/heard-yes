"use client";
import { useRef, useState } from "react";
import { TeamAdministration, type TeamAdministrationHandle } from "@/components/TeamAdministration";
import { WorkspaceShell, AccessHelp } from "@/components/WorkspaceShell";

export function TeamWorkspace() {
  const panel = useRef<TeamAdministrationHandle>(null);
  const [signedIn, setSignedIn] = useState(false);
  const signOut = () => panel.current?.signOut();
  return <div className="staff-shell"><WorkspaceShell page="team" admin={signedIn}
    onSignOut={signedIn ? signOut : undefined} onNavigate={signOut}>
    <main className="owner-module"><TeamAdministration ref={panel} embedded onSessionChange={setSignedIn} />{!signedIn && <AccessHelp />}</main></WorkspaceShell></div>;
}
