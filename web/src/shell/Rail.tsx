/**
 * The canvas's 108 px navy rail, as the design system's Sidebar (handoff spec,
 * "App shell and routes"). Items without a screen in this release are shown but
 * are not links: a link that goes nowhere would mislead keyboard and
 * screen-reader users. The Scans badge is the real number of active scans.
 */
import {
  Database, EyeOff, FileChartColumn, FileSearch, LayoutDashboard, ScanSearch, ShieldCheck,
  type LucideIcon,
} from "lucide-react";
import type { MouseEvent } from "react";
import { useLocation, useNavigate } from "react-router-dom";

import { Badge, Sidebar } from "../ds";
import { useSession } from "../session/SessionGate";

interface Item { key: string; label: string; icon: LucideIcon; to?: string }

const ITEMS: Item[] = [
  { key: "overview", label: "Overview", icon: LayoutDashboard, to: "/" },
  { key: "sources", label: "Sources", icon: Database, to: "/sources" },
  { key: "scans", label: "Scans", icon: ScanSearch, to: "/scans" },
  { key: "findings", label: "Findings", icon: FileSearch, to: "/findings" },
  { key: "policies", label: "Policies", icon: ShieldCheck, to: "/policies" },
  { key: "redaction", label: "Redaction", icon: EyeOff, to: "/redaction" },
  { key: "reports", label: "Reports", icon: FileChartColumn, to: "/reports" },
];

const isCurrent = (to: string, path: string) => (to === "/" ? path === "/" : path.startsWith(to));

// PRD V4: active scan count in the menu
export function Rail({ activeCount }: { activeCount: number }) {
  const { session, signOut } = useSession();
  const { pathname } = useLocation();
  const navigate = useNavigate();

  // The Sidebar renders plain <a href>; keep them real links (open in a new
  // tab, copy address) but route an ordinary click inside the app.
  function onClick(event: MouseEvent<HTMLElement>) {
    const link = (event.target as HTMLElement).closest("a[href]");
    const to = link?.getAttribute("href");
    if (!to?.startsWith("/") || event.defaultPrevented || event.button !== 0
        || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    navigate(to);
  }

  const items = ITEMS.map(({ key, label, icon: Icon, to }) => ({
    key, href: to, disabled: !to, active: to ? isCurrent(to, pathname) : false,
    icon: <Icon aria-hidden="true" />,
    label: !to ? <span>{label}<span className="sr-only">, not available in this release</span></span>
      : key === "scans" && activeCount > 0 ? (
        <span className="rail-scans">
          {label}
          <Badge variant="default" aria-hidden="true">{activeCount}</Badge>
          <span className="sr-only">, {activeCount} active</span>
        </span>
      ) : label,
  }));

  return (
    <Sidebar
      className="rail" aria-label="AI Data Discovery" items={items} onClick={onClick}
      logo={(
        <span className="rail-logo">
          <ShieldCheck aria-hidden="true" />
          <span className="rail-brand">ID-PRIVACY®</span>
        </span>
      )}
      footer={(
        <>
          {session?.signed_in_with === "session" && (
            <div className="rail-user">
              <span className="rail-user-name"><span className="sr-only">Signed in as </span>{session.actor}</span>
              <button type="button" className="rail-signout" onClick={() => void signOut()}>Sign Out</button>
            </div>
          )}
          <span className="rail-product">AI Data<br />Discovery</span>
        </>
      )}
    />
  );
}
