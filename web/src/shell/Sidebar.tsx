/**
 * The app's sidebar (web W52; replaces the Rail): the product, then every section as a real link,
 * the current one marked. The Scans entry announces the number of active scans (PRD V4). Below
 * 768 px it folds away behind the top bar's menu button and closes after a choice.
 */
import { ShieldCheck } from "lucide-react";
import { Link, useLocation } from "react-router-dom";

import { useCan } from "../session/SessionGate";
import { isCurrent, sectionsFor } from "./sections";

export function Sidebar({ activeCount, open, onNavigate }: {
  activeCount: number; open: boolean; onNavigate: () => void;
}) {
  const { pathname } = useLocation();
  const can = useCan();
  return (
    <nav id="app-sidebar" className="sidebar" aria-label="Main" data-open={open || undefined}>
      <div className="sidebar-brand">
        <ShieldCheck aria-hidden="true" />
        <span className="sidebar-brand-text">
          <span className="sidebar-brand-name">ID-PRIVACY®</span>
          <span className="sidebar-brand-product">AI Data Discovery</span>
        </span>
      </div>
      <ul className="sidebar-list">
        {sectionsFor(can("admin")).map(({ key, label, icon: Icon, to }) => {
          const current = isCurrent(to, pathname);
          return (
            <li key={key}>
              <Link to={to} className="sidebar-link" aria-current={current ? "page" : undefined}
                    onClick={onNavigate}>
                <Icon aria-hidden="true" />
                <span>{label}</span>
                {key === "scans" && activeCount > 0 && (
                  <>
                    <span className="sidebar-count" aria-hidden="true">{activeCount}</span>
                    <span className="sr-only">, {activeCount} active</span>
                  </>
                )}
              </Link>
            </li>
          );
        })}
      </ul>
    </nav>
  );
}
