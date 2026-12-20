"use client";

// Adapted from ObsidianUI's MIT-licensed Dashboard Shell. See LICENSE and README.md here.
import Link from "next/link";
import { useCallback, useEffect, useId, useRef, useState, type ComponentProps, type KeyboardEvent, type MouseEvent, type PointerEvent, type ReactNode } from "react";
import "./dashboard-shell.css";

export type DashboardNavigationItem = { id: string; href: string; label: string; icon: ReactNode };
export type DashboardNavigationSection = { id: string; title: string; items: readonly DashboardNavigationItem[] };

export function DashboardButton({ className = "", type = "button", ...props }: ComponentProps<"button">) {
  return <button type={type} className={`dashboard-button ${className}`} {...props} />;
}

type Props = {
  brand: ReactNode;
  navigation: readonly DashboardNavigationSection[];
  activeItemId: string;
  title: string;
  headerActions?: ReactNode;
  sidebarFooter?: ReactNode;
  notice?: ReactNode;
  children: ReactNode;
  onNavigate: (event: MouseEvent<HTMLAnchorElement>, id: string) => void;
};

/** Keep keyboard focus in the drawer while the page content is inert. */
function keepFocusInside(event: KeyboardEvent<HTMLElement>) {
  if (event.key !== "Tab") return;
  const focusable = [...event.currentTarget.querySelectorAll<HTMLElement>('a[href], button:not([disabled]), [tabindex]:not([tabindex="-1"])')];
  const first = focusable[0], last = focusable.at(-1);
  if (!first || !last) return;
  if (event.shiftKey && document.activeElement === first) {
    event.preventDefault(); last.focus();
  } else if (!event.shiftKey && document.activeElement === last) {
    event.preventDefault(); first.focus();
  }
}

const DEFAULT_WIDTH = 244, MIN_WIDTH = 220, MAX_WIDTH = 300, DOCKED_WIDTH = 960;

export function DashboardShell({ brand, navigation, activeItemId, title, headerActions, sidebarFooter, notice, children, onNavigate }: Props) {
  const uid = useId();
  const sidebarId = `${uid}-sidebar`, drawerId = `${uid}-drawer`, titleId = `${uid}-title`;
  const root = useRef<HTMLDivElement>(null);
  const menuButton = useRef<HTMLButtonElement>(null), closeButton = useRef<HTMLButtonElement>(null);
  const content = useRef<HTMLElement>(null);
  const restoreFocus = useRef<"menu" | "content" | null>(null);
  const drag = useRef<{ startX: number; startWidth: number } | null>(null);
  const [width, setWidth] = useState(DEFAULT_WIDTH), [drawerOpen, setDrawerOpen] = useState(false);

  const closeDrawer = useCallback(() => { restoreFocus.current = "menu"; setDrawerOpen(false); }, []);
  useEffect(() => {
    if (drawerOpen) closeButton.current?.focus();
    else if (restoreFocus.current) {
      if (restoreFocus.current === "menu") menuButton.current?.focus(); else content.current?.focus();
      restoreFocus.current = null;
    }
  }, [drawerOpen]);

  // A wider viewport must not leave the now-hidden drawer trapping the workspace.
  useEffect(() => {
    if (!drawerOpen || !root.current) return;
    const observer = new ResizeObserver(([entry]) => {
      if (entry.contentRect.width >= DOCKED_WIDTH) {
        restoreFocus.current = "content";
        setDrawerOpen(false);
      }
    });
    observer.observe(root.current);
    return () => observer.disconnect();
  }, [drawerOpen]);

  function navigate(event: MouseEvent<HTMLAnchorElement>, id: string) {
    onNavigate(event, id);
    // A page's unsaved-changes dialog owns focus when navigation is prevented.
    restoreFocus.current = null;
    setDrawerOpen(false);
  }
  const clamp = (next: number) => Math.round(Math.min(MAX_WIDTH, Math.max(MIN_WIDTH, next)));
  function resizeStart(event: PointerEvent<HTMLDivElement>) {
    if (event.button !== 0) return;
    event.preventDefault(); event.currentTarget.setPointerCapture(event.pointerId);
    drag.current = { startX: event.clientX, startWidth: width };
  }
  function resizeEnd(event: PointerEvent<HTMLDivElement>) {
    drag.current = null;
    if (event.currentTarget.hasPointerCapture(event.pointerId)) event.currentTarget.releasePointerCapture(event.pointerId);
  }
  function resizeKey(event: KeyboardEvent<HTMLDivElement>) {
    const next = { ArrowLeft: width - 10, ArrowRight: width + 10, Home: MIN_WIDTH, End: MAX_WIDTH };
    if (event.key === "ArrowLeft" || event.key === "ArrowRight" || event.key === "Home" || event.key === "End") {
      event.preventDefault(); setWidth(clamp(next[event.key]));
    }
  }
  const sidebar = (mobile: boolean) => <>
    <div className="dashboard-brand">{brand}{mobile && <DashboardButton ref={closeButton} className="dashboard-icon-button" aria-label="Close navigation" onClick={closeDrawer}>
      <svg aria-hidden="true" viewBox="0 0 24 24"><path d="m6 6 12 12M18 6 6 18" /></svg>
    </DashboardButton>}</div>
    <nav className="dashboard-navigation" aria-label="Workspace navigation">
      {navigation.map((section) => <div className="dashboard-nav-group" key={section.id}>
        <p id={`${uid}-${mobile ? 'mobile' : 'desktop'}-${section.id}`}>{section.title}</p>
        <ul aria-labelledby={`${uid}-${mobile ? 'mobile' : 'desktop'}-${section.id}`}>{section.items.map((item) => <li key={item.id}>
          <Link href={item.href} prefetch={false} aria-current={item.id === activeItemId ? "page" : undefined}
            onClick={(event) => navigate(event, item.id)}>{item.icon}<span>{item.label}</span>
            {item.id === activeItemId && <span className="dashboard-current-marker" aria-hidden="true" />}
          </Link>
        </li>)}</ul>
      </div>)}
    </nav>
    {sidebarFooter && <div className="dashboard-sidebar-footer">{sidebarFooter}</div>}
  </>;

  return <div className="obsidian-dashboard-shell" ref={root}>
    <a className="skip-link" href="#workspace-content">Skip to workspace content</a>
    <aside className="dashboard-sidebar" id={sidebarId} style={{ width }}>
      {sidebar(false)}
      <div role="separator" aria-orientation="vertical" aria-label="Resize sidebar" aria-controls={sidebarId}
        aria-valuemin={MIN_WIDTH} aria-valuemax={MAX_WIDTH} aria-valuenow={width} tabIndex={0}
        className="dashboard-resize" onPointerDown={resizeStart} onPointerMove={(event) => {
          if (drag.current) setWidth(clamp(drag.current.startWidth + event.clientX - drag.current.startX));
        }} onPointerUp={resizeEnd} onPointerCancel={resizeEnd} onKeyDown={resizeKey} onDoubleClick={() => setWidth(DEFAULT_WIDTH)} />
    </aside>
    <section className="dashboard-body" aria-labelledby={titleId} inert={drawerOpen} ref={content} tabIndex={-1}>
      <header className="dashboard-header">
        <div className="dashboard-breadcrumb"><DashboardButton ref={menuButton} className="dashboard-icon-button dashboard-menu-button"
          aria-label="Open navigation" aria-expanded={drawerOpen} aria-controls={drawerOpen ? drawerId : undefined} onClick={() => setDrawerOpen(true)}>
          <svg aria-hidden="true" viewBox="0 0 24 24"><path d="M4 6h16M4 12h16M4 18h16" /></svg>
        </DashboardButton><span className="dashboard-breadcrumb-root">Workspace <span aria-hidden="true">/</span></span><p id={titleId}>{title}</p></div>
        <div className="dashboard-header-actions">{headerActions}</div>
      </header>
      {notice && <div className="dashboard-session-note">{notice}</div>}
      <div className="dashboard-content" id="workspace-content" tabIndex={-1}>{children}</div>
    </section>
    {drawerOpen && <div className="dashboard-drawer-layer">
      <div className="dashboard-scrim" onClick={closeDrawer} aria-hidden="true" />
      <aside id={drawerId} role="dialog" aria-modal="true" aria-label="Workspace navigation" className="dashboard-drawer"
        onKeyDown={(event) => { if (event.key === "Escape") { event.stopPropagation(); closeDrawer(); } else keepFocusInside(event); }}>
        {sidebar(true)}
      </aside>
    </div>}
  </div>;
}
