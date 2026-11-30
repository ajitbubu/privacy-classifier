/**
 * The app's sidebar (web W73, the canvas's Sentinel "Sidebar · persona nav order"): a 232 px
 * light panel with the persona's role over its sections, each a real link with its icon and
 * name, the current one marked; the persona's home first with a Home pill (web W69); New Scan at
 * the foot. With no persona, the default order. The Scans entry announces the number of active
 * scans (PRD V4). Below 768 px it folds away behind the top bar's menu button and closes after a
 * choice.
 */
import { Plus } from "lucide-react";
import { Link, useLocation } from "react-router-dom";

import { useCan } from "../session/SessionGate";
import { personaOf, usePersona } from "./persona";
import { isCurrent, sectionsFor } from "./sections";

export function Sidebar({ activeCount, open, onNavigate }: {
  activeCount: number; open: boolean; onNavigate: () => void;
}) {
  const { pathname } = useLocation();
  const can = useCan();
  const [persona] = usePersona();
  const chosen = personaOf(persona);
  const sections = sectionsFor(can("admin"), chosen?.order);
  return (
    <nav id="app-sidebar" className="sidebar" aria-label="Primary" data-open={open || undefined}>
      <span className="sidebar-role">{chosen?.role ?? "All sections"}</span>
      <ul className="sidebar-list">
        {sections.map(({ key, label, icon: Icon, to }, index) => (
          <li key={key}>
            <Link to={to} className="sidebar-link" aria-current={isCurrent(to, pathname) ? "page" : undefined}
                  onClick={onNavigate}>
              <Icon aria-hidden="true" />
              <span>{label}</span>
              {chosen && index === 0 && (
                <>
                  <span className="sidebar-home" aria-hidden="true">Home</span>
                  <span className="sr-only">, your home</span>
                </>
              )}
              {key === "scans" && activeCount > 0 && (
                <>
                  <span className="sidebar-count" aria-hidden="true">{activeCount}</span>
                  <span className="sr-only">, {activeCount} active</span>
                </>
              )}
            </Link>
          </li>
        ))}
      </ul>
      {can("reviewer") && (
        <Link to="/scans/new" className="sidebar-new" onClick={onNavigate}><Plus aria-hidden="true" />New Scan</Link>
      )}
      <span className="sidebar-foot">Evidence is always masked. Values are never shown by default.</span>
    </nav>
  );
}
