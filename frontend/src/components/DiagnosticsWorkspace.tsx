"use client";
import { useRef, useState } from "react";
import { Diagnostics, type DiagnosticsHandle } from "@/components/Diagnostics";
import { WorkspaceShell, AccessHelp } from "@/components/WorkspaceShell";

export function DiagnosticsWorkspace() {
  const panel = useRef<DiagnosticsHandle>(null);
  const [signedIn, setSignedIn] = useState(false);
  const signOut = () => panel.current?.signOut();
  return <div className="staff-shell"><WorkspaceShell page="diagnostics" admin={signedIn}
    onSignOut={signedIn ? signOut : undefined} onNavigate={signOut}>
    <main className="owner-module"><Diagnostics ref={panel} embedded onSessionChange={setSignedIn} />{!signedIn && <AccessHelp />}</main></WorkspaceShell></div>;
}
