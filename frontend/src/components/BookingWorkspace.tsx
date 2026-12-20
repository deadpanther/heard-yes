"use client";
import { useRef, useState } from "react";
import { BookingSettings, type BookingSettingsHandle } from "@/components/BookingSettings";
import { WorkspaceShell, AccessHelp } from "@/components/WorkspaceShell";

export function BookingWorkspace() {
  const panel = useRef<BookingSettingsHandle>(null);
  const [signedIn, setSignedIn] = useState(false);
  return <div className="staff-shell"><WorkspaceShell page="booking" admin={signedIn}
    onSignOut={signedIn ? () => { panel.current?.signOut(); } : undefined}
    onNavigate={(event) => { if (panel.current?.signOut() === false) event.preventDefault(); }}>
    <main className="owner-module"><h1 className="sr-only">Booking rules</h1><BookingSettings ref={panel} embedded onSessionChange={setSignedIn} />{!signedIn && <AccessHelp />}</main></WorkspaceShell></div>;
}
