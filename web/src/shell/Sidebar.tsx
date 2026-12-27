import { useCallback, useEffect, useState, type ReactNode } from "react";
import { Link, useLocation, useParams } from "react-router";
import { Icon, BrandMark } from "../components/Icon";
import { Dialog } from "../components/Dialog";
import { Keycap } from "../components/States";
import { useAppContext } from "./AppContext";
import type { DocumentKind } from "../api/types";

const X_URL = import.meta.env.VITE_X_URL || "https://x.com/explore";

export function XLink({ className = "icon-btn" }: { className?: string }) {
  return (
    <a
      className={className}
      href={X_URL}
      target="_blank"
      rel="noreferrer noopener"
      aria-label="Open X"
      title="X"
    >
      <svg viewBox="0 0 24 24" width="14" height="14" fill="currentColor" aria-hidden="true" focusable="false">
        <path d="M4.2 3.5h4.9l3.7 5.2 4.3-5.2h2.4l-5.7 6.9 6.1 9.1h-4.9l-4-5.7-4.7 5.7H3.9l6.2-7.4Z" />
      </svg>
    </a>
  );
}

export function Sidebar({
  open,
  onClose,
}: {
  open: boolean;
  onClose: () => void;
}) {
  const { spaceId } = useParams();
  const location = useLocation();
  const { spaces, meta } = useAppContext();
  const [helpOpen, setHelpOpen] = useState(false);
  const space = spaces.find((item) => item.id === spaceId);
  const search = new URLSearchParams(location.search);
  const activeKind = search.get("kind");
  const onMaterials = location.pathname.endsWith("/materials");

  useEffect(() => {
    onClose();
  }, [location.pathname, location.search]);

  useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  const isArchivedView = onMaterials && search.get("view") === "archived";
  const primary: Array<{ to: string; label: string; icon: "search" | "materials" | "research" | "compare" | "runs" | "spaces" | "demo"; active?: boolean }> = spaceId
    ? [
        { to: `/spaces/${spaceId}/research?focus=1`, label: "Search", icon: "search" as const },
        { to: `/spaces/${spaceId}/materials`, label: "Materials", icon: "materials" as const, active: onMaterials },
        { to: `/spaces/${spaceId}/research`, label: "Research", icon: "research" as const },
        { to: `/spaces/${spaceId}/compare`, label: "Compare", icon: "compare" as const },
        { to: `/spaces/${spaceId}/runs`, label: "Runs", icon: "runs" as const },
      ]
    : [
        { to: "/", label: "Spaces", icon: "spaces" as const },
        { to: "/demo", label: "Demo corpus", icon: "demo" as const },
      ];

  const collections: Array<{ kind: DocumentKind; label: string; icon: "materials" | "project" | "resume" }> = [
    { kind: "vacancy", label: "Vacancies", icon: "materials" },
    { kind: "project", label: "Projects", icon: "project" },
    { kind: "resume", label: "Resume", icon: "resume" },
  ];

  const closeHelp = () => setHelpOpen(false);

  return (
    <>
      {open ? <button type="button" className="sidebar-scrim" aria-label="Close navigation" onClick={onClose} /> : null}
      <aside id="app-sidebar" className={open ? "sidebar sidebar-open" : "sidebar"} aria-label="Workspace navigation">
        <div className="sidebar-scroll">
          <div className="workspace-switch-wrap">
            <Link
              className="workspace-switch"
              to={spaceId ? "/" : location.pathname === "/demo" ? "/" : "/"}
              aria-label="Switch workspace"
            >
              <span className="workspace-icon" aria-hidden="true">
                <Icon name={spaceId ? "folder" : "spaces"} size={15} />
              </span>
              <span className="workspace-name">{space ? space.title : location.pathname === "/demo" ? "Demo corpus" : "Workspaces"}</span>
              <Icon name="chevronDown" size={13} />
            </Link>
          </div>
          <nav className="nav-group" aria-label="Primary navigation">
            {primary.map((item) => {
              const active =
                item.active ??
                (location.pathname === item.to ||
                  (item.to.endsWith("/research") && location.pathname.endsWith("/research") && !search.get("focus")));
              return (
                <Link
                  key={item.to}
                  to={item.to}
                  className={active ? "nav-item nav-item-active" : "nav-item"}
                  aria-current={active ? "page" : undefined}
                >
                  <span className="nav-item-icon" aria-hidden="true">
                    <Icon name={item.icon} size={16} />
                  </span>
                  <span className="nav-item-label">{item.label}</span>
                  {item.label === "Search" ? <Keycap>⌘K</Keycap> : null}
                </Link>
              );
            })}
          </nav>
          {spaceId ? (
            <>
              <div className="sidebar-rule" />
              <div className="sidebar-label">Collections</div>
              <nav className="nav-group" aria-label="Collections">
                {collections.map((item) => {
                  const to = `/spaces/${spaceId}/materials?kind=${item.kind}`;
                  return (
                    <Link key={item.kind} to={to} className="nav-item">
                      <span className="nav-item-icon" aria-hidden="true">
                        <Icon name="folder" size={16} />
                      </span>
                      <span className="nav-item-label">{item.label}</span>
                    </Link>
                  );
                })}
              </nav>
              <div className="sidebar-rule" />
              <div className="sidebar-label">Pinned views</div>
              <nav className="nav-group" aria-label="Pinned views">
                <Link
                  className={onMaterials && !activeKind && !isArchivedView ? "nav-item nav-item-active" : "nav-item"}
                  to={`/spaces/${spaceId}/materials`}
                >
                  <span className="nav-item-icon" aria-hidden="true">
                    <Icon name="bookmark" size={15} />
                  </span>
                  <span className="nav-item-label">All sources</span>
                </Link>
                <Link
                  className={isArchivedView ? "nav-item nav-item-active" : "nav-item"}
                  to={`/spaces/${spaceId}/materials?view=archived`}
                >
                  <span className="nav-item-icon" aria-hidden="true">
                    <Icon name="bookmark" size={15} />
                  </span>
                  <span className="nav-item-label">Archived</span>
                </Link>
              </nav>
            </>
          ) : null}
        </div>
        <footer className="sidebar-footer">
          <span className="avatar" aria-hidden="true">
            L
          </span>
          <span className="owner-name">Local owner</span>
          <span className="sidebar-footer-tools">
            <button
              type="button"
              className="icon-btn"
              aria-label="Settings and shortcuts"
              onClick={() => setHelpOpen(true)}
            >
              <Icon name="settings" size={16} />
            </button>
            <XLink className="icon-btn" />
          </span>
        </footer>
      </aside>
      <Dialog open={helpOpen} onClose={closeHelp} title="Settings and shortcuts">
        <div className="help-grid">
          <div>
            <h3>Workspace</h3>
            <p>Mode: {meta ? meta.mode : "loading"}</p>
            <p>Spec revision: {meta ? meta.spec_revision : "—"}</p>
            <p>Corpus revision: {meta ? meta.corpus_revision : "—"}</p>
            <p>{meta ? (meta.demo_available ? "Demo corpus is available" : "Demo corpus is not available in this mode") : ""}</p>
          </div>
          <div>
            <h3>Keyboard</h3>
            <p><Keycap>J</Keycap> next source in Materials</p>
            <p><Keycap>K</Keycap> previous source in Materials</p>
            <p><Keycap>Esc</Keycap> close dialog or panel</p>
            <p><Keycap>⌘K</Keycap> or <Keycap>Ctrl K</Keycap> focus the research question</p>
          </div>
        </div>
      </Dialog>
    </>
  );
}

export function AppFrame({
  centerTitle,
  centerTools,
  breadcrumb,
  detailTools,
  listPane,
  children,
  mobileBack,
  mobileDetailOpen = false,
  onRefresh,
}: {
  centerTitle: ReactNode;
  centerTools?: ReactNode;
  breadcrumb: ReactNode;
  detailTools?: ReactNode;
  listPane?: ReactNode;
  children: ReactNode;
  mobileBack?: ReactNode;
  mobileDetailOpen?: boolean;
  onRefresh?: () => void;
}) {
  const [drawerOpen, setDrawerOpen] = useState(false);
  const closeDrawer = useCallback(() => setDrawerOpen(false), []);
  const { meta } = useAppContext();
  const hasList = Boolean(listPane);

  return (
    <div
      className={`app-shell ${hasList ? "mode-materials" : "mode-single"}${hasList && mobileDetailOpen ? " has-selection" : ""}`}
    >
      <header className="topbar">
        <div className="topbar-brand">
          <button
            type="button"
            className="icon-btn burger"
            aria-label="Open navigation"
            aria-expanded={drawerOpen}
            aria-controls="app-sidebar"
            onClick={() => setDrawerOpen((value) => !value)}
          >
            <Icon name="menu" size={18} />
          </button>
          <Link to="/" className="brand" aria-label="OpenScout home">
            <BrandMark size={20} />
            <span>OpenScout</span>
          </Link>
          {meta && meta.mode === "live" ? <span className="mode-tag">Live mode</span> : null}
        </div>
        <div className="topbar-center">
          <div className="pane-heading">{centerTitle}</div>
          {centerTools ? <div className="pane-tools">{centerTools}</div> : null}
        </div>
        <div className="topbar-detail">
          {mobileBack ? <div className="mobile-back">{mobileBack}</div> : null}
          <div className="breadcrumb">{breadcrumb}</div>
          <div className="topbar-tools">
            {onRefresh ? (
              <button type="button" className="icon-btn" aria-label="Refresh" title="Refresh" onClick={onRefresh}>
                <Icon name="refresh" size={15} />
              </button>
            ) : null}
            {detailTools}
            <XLink className="icon-btn" />
          </div>
        </div>
      </header>
      <Sidebar open={drawerOpen} onClose={closeDrawer} />
      {hasList ? <section className="pane-list" aria-label="Source list">{listPane}</section> : null}
      <main className={hasList ? "pane-detail" : "pane-main"}>{children}</main>
      <footer className="mobile-footer" aria-label="Application footer">
        <span>OpenScout</span>
        <XLink className="icon-btn" />
      </footer>
    </div>
  );
}
