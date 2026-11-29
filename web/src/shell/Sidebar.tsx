/**
 * The app's sidebar (web W52; replaces the Rail): the product, then every section as a real link,
 * the current one marked; detection and redaction each under a heading (web W64). The Scans entry announces the number of active scans (PRD V4). Below
 * 768 px it folds away behind the top bar's menu button and closes after a choice.
 */
import { ShieldCheck } from "lucide-react";
import { Link, useLocation } from "react-router-dom";

import { useCan } from "../session/SessionGate";
import { PersonaSwitch } from "./PersonaSwitch";
import { GROUP_LABELS, isCurrent, type Section, sectionRuns, sectionsFor } from "./sections";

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
        {sectionRuns(sectionsFor(can("admin"))).map(({ group, items }) => {
          const links = items.map((section) => (
            <SidebarItem key={section.key} section={section} pathname={pathname}
                         activeCount={activeCount} onNavigate={onNavigate} />));
          if (!group) return links;
          // web W64: a heading per group, the group's links in their own list under it
          return (
            <li key={group} className="sidebar-group">
              <span className="sidebar-group-label" id={`sidebar-group-${group}`}>{GROUP_LABELS[group]}</span>
              <ul className="sidebar-list" aria-labelledby={`sidebar-group-${group}`}>{links}</ul>
            </li>
          );
        })}
      </ul>
      <PersonaSwitch className="persona-switch--side" />{/* web W67: a phone's top bar has no room */}
    </nav>
  );
}

function SidebarItem({ section: { key, label, icon: Icon, to }, pathname, activeCount, onNavigate }: {
  section: Section; pathname: string; activeCount: number; onNavigate: () => void;
}) {
  const current = isCurrent(to, pathname);
  return (
    <li>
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
}
