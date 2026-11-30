/**
 * The app's sidebar (web W68, the Original Design canvas): the design system's 108 px navy rail,
 * every section a real link with its icon over its name, the current one marked. The persona
 * (web W69) sets the order and marks its home; with none, the default order. The Scans entry
 * announces the number of active scans (PRD V4). Below 768 px it folds away behind the top bar's
 * menu button and closes after a choice.
 */
import { ShieldCheck } from "lucide-react";
import type { MouseEvent } from "react";
import { useLocation, useNavigate } from "react-router-dom";

import { Badge, Sidebar as Rail } from "../ds";
import { useCan } from "../session/SessionGate";
import { personaOf, usePersona } from "./persona";
import { isCurrent, sectionsFor } from "./sections";

export function Sidebar({ activeCount, open, onNavigate }: {
  activeCount: number; open: boolean; onNavigate: () => void;
}) {
  const { pathname } = useLocation();
  const navigate = useNavigate();
  const can = useCan();
  const [persona] = usePersona();
  const sections = sectionsFor(can("admin"), personaOf(persona)?.order);

  // The rail renders plain <a href>; keep them real links (open in a new tab, copy address)
  // but route an ordinary click inside the app.
  function onClick(event: MouseEvent<HTMLElement>) {
    const link = (event.target as HTMLElement).closest("a[href]");
    const to = link?.getAttribute("href");
    if (!to?.startsWith("/") || event.defaultPrevented || event.button !== 0
        || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    navigate(to);
    onNavigate();
  }

  const items = sections.map(({ key, label, icon: Icon, to }, index) => ({
    key, href: to, active: isCurrent(to, pathname),
    icon: <Icon aria-hidden="true" />,
    label: (
      <span className="rail-label">
        {label}
        {key === "scans" && activeCount > 0 && (
          <>
            <Badge variant="default" aria-hidden="true">{activeCount}</Badge>
            <span className="sr-only">, {activeCount} active</span>
          </>
        )}
        {persona && index === 0 && (
          <>
            <span className="rail-home" aria-hidden="true">Home</span>
            <span className="sr-only">, your home</span>
          </>
        )}
      </span>
    ),
  }));

  return (
    <Rail
      id="app-sidebar" className="rail" aria-label="AI Data Discovery" data-open={open || undefined}
      items={items} onClick={onClick}
      logo={(
        <span className="rail-logo">
          <ShieldCheck aria-hidden="true" />
          <span className="rail-brand">ID-PRIVACY®</span>
        </span>
      )}
      footer={<span className="rail-product">AI Data<br />Discovery</span>}
    />
  );
}
