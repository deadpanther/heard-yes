"use client";

import Link from "next/link";
import type { MouseEvent, ReactNode } from "react";
import { DashboardShell, DashboardButton, type DashboardNavigationSection } from "@/components/obsidian/DashboardShell";
import { Icon } from "@/components/Icon";
import { brand } from "@/lib/brand";
import "./workspace-shell.css";

export type WorkspacePage = "getting-started" | "overview" | "callbacks" | "workbench" | "admin" | "booking" | "team" | "diagnostics";
const TITLES: Record<WorkspacePage, string> = {
  "getting-started": "Getting started", overview: "Overview", callbacks: "Callbacks", workbench: "Request review",
  admin: "Business setup", booking: "Booking rules", team: "Team access", diagnostics: "Connections & diagnostics",
};
const NAVIGATION = [
  { id: "start", title: "Start here", items: [{ id: "getting-started", href: "/getting-started", label: "Getting started", icon: <Icon name="plus" /> }] },
  { id: "daily", title: "Daily work", items: [
    { id: "overview", href: "/overview", label: "Overview", icon: <Icon name="calendar" /> },
    { id: "callbacks", href: "/staff", label: "Callbacks", icon: <Icon name="phone" /> },
    { id: "workbench", href: "/workbench", label: "Request review", icon: <Icon name="shield" /> },
  ] },
  { id: "manage", title: "Manage your front desk", items: [
    { id: "admin", href: "/admin", label: "Business setup", icon: <Icon name="pin" /> },
    { id: "booking", href: "/booking", label: "Booking rules", icon: <Icon name="clock" /> },
    { id: "team", href: "/team", label: "Team access", icon: <Icon name="plus" /> },
    { id: "diagnostics", href: "/diagnostics", label: "Connections & diagnostics", icon: <Icon name="refresh" /> },
  ] },
] satisfies DashboardNavigationSection[];

export function WorkspaceShell({ page, children, onSignOut, onNavigate, admin = false, businessName }: {
  page: WorkspacePage;
  children: ReactNode;
  onSignOut?: () => void;
  onNavigate?: (event: MouseEvent<HTMLAnchorElement>) => void;
  admin?: boolean;
  businessName?: string;
}) {
  const showManagement = !onSignOut || admin || ["admin", "booking", "team", "diagnostics"].some((item) => item === page);
  function navigate(event: MouseEvent<HTMLAnchorElement>, destination: string) {
    if (destination === page) return;
    if (onNavigate) onNavigate(event); else onSignOut?.();
  }
  return <DashboardShell title={TITLES[page]} activeItemId={page} navigation={NAVIGATION.filter((section) => section.id !== "manage" || showManagement)}
    onNavigate={navigate}
    brand={<Link href="/overview" prefetch={false} className="brand" onClick={(event) => navigate(event, "overview")} aria-label="Front desk workspace home">
      <span className="brand-mark"><Icon name={brand.clinical ? "plus" : "chat"} /></span>
      <span>Open Front Desk<span className={`brand-subtitle${businessName ? " dashboard-business-name" : ""}`} title={businessName}>{businessName || "STAFF WORKSPACE"}</span></span>
    </Link>}
    headerActions={<><Link className="dashboard-action-link" href="/client" prefetch={false} onClick={(event) => navigate(event, "caller")} aria-label="Try caller view">
      <Icon name="chat" /><span className="dashboard-preview-label">Try caller view</span><Icon name="arrow" />
    </Link>{onSignOut && <DashboardButton onClick={onSignOut}>Sign out</DashboardButton>}</>}
    sidebarFooter={<><strong>One step at a time.</strong><p>Set up your business, try a conversation, then bring your team on board.</p></>}
    notice={onSignOut ? <><Icon name="shield" /><span>Switching workspaces clears this page’s sign-in. You’ll sign in again on the next staff page.</span></> : undefined}>
    {children}
  </DashboardShell>;
}

export function AccessHelp() {
  return <p className="workspace-access-help">Need access? Ask your administrator for a personal credential. <Link href="/getting-started#access" prefetch={false}>First-time setup guide <Icon name="arrow" /></Link></p>;
}
