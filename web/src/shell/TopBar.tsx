/**
 * The top bar (web W73, the canvas's Sentinel "Top Bar"): across the whole window, the product
 * mark (it opens "/", the persona's home), "Viewing as" (web W67, W69) with the persona's action,
 * the command palette's search (web W57, also Cmd/Ctrl K), the theme switch (web W58) and who is
 * signed in, with Sign Out for a browser session. Below 768 px it also holds the button that
 * opens the sidebar.
 */
import { ArrowRight, Menu, Monitor, Moon, Search, ShieldCheck, Sun } from "lucide-react";
import { Link, useLocation } from "react-router-dom";

import { Button } from "../ds";
import { useSession } from "../session/SessionGate";
import { personaOf, usePersona } from "./persona";
import { PersonaSwitch } from "./PersonaSwitch";
import { type ThemeChoice, useTheme } from "./theme";

const CHOICES: { value: ThemeChoice; label: string; icon: typeof Sun }[] = [
  { value: "light", label: "Light", icon: Sun },
  { value: "dark", label: "Dark", icon: Moon },
  { value: "system", label: "System", icon: Monitor },
];

/** Two letters for the signed-in person's avatar: "Priya Menon" -> "PM", "alex" -> "AL". */
export function initials(name: string): string {
  const words = name.split(/[\s._@-]+/).filter(Boolean);
  if (words.length >= 2) return (words[0][0] + words[1][0]).toUpperCase();
  return (words[0] ?? "?").slice(0, 2).toUpperCase();
}

export function TopBar({ menuOpen, onMenu, onSearch }: {
  menuOpen: boolean; onMenu: () => void; onSearch: () => void;
}) {
  const { session, signOut } = useSession();
  const [theme, setTheme] = useTheme();
  const [persona] = usePersona();
  const { pathname } = useLocation();
  const action = personaOf(persona)?.action;
  return (
    <header className="topbar">
      <button type="button" className="topbar-menu" aria-expanded={menuOpen} aria-controls="app-sidebar"
              onClick={onMenu}>
        <Menu aria-hidden="true" /><span className="sr-only">Menu</span>
      </button>
      <Link to="/" className="topbar-brand">
        <span className="topbar-mark" aria-hidden="true"><ShieldCheck /></span>
        <span className="topbar-brand-text">
          <span className="topbar-brand-name">Sentinel</span>
          <span className="topbar-brand-sub">AI Data Discovery · ID-PRIVACY®</span>
        </span>
      </Link>
      <span className="topbar-gap" />
      <button type="button" className="topbar-search" onClick={onSearch} aria-keyshortcuts="Control+K Meta+K">
        <Search aria-hidden="true" /><span>Search</span><kbd aria-hidden="true">⌘K</kbd>
      </button>
      <PersonaSwitch />
      {action && !pathname.startsWith(action.to) && (
        <Button as={Link} to={action.to}><ArrowRight aria-hidden="true" />{action.label}</Button>
      )}
      <div className="theme-switch" role="group" aria-label="Theme">
        {CHOICES.map(({ value, label, icon: Icon }) => (
          <button key={value} type="button" aria-pressed={theme === value} title={label}
                  onClick={() => setTheme(value)}>
            <Icon aria-hidden="true" /><span className="sr-only">{label}</span>
          </button>
        ))}
      </div>
      {session?.signed_in_with === "session" && (
        <div className="topbar-user">
          <span className="topbar-avatar" aria-hidden="true">{initials(session.actor)}</span>
          <span className="topbar-user-text">
            <span className="sr-only">Signed in as </span>
            <span className="topbar-user-name">{session.actor}</span>
            {session.role && <span className="topbar-user-role">{session.role[0].toUpperCase() + session.role.slice(1)}</span>}
          </span>
          <Button variant="outline" onClick={() => void signOut()}>Sign Out</Button>
        </div>
      )}
    </header>
  );
}
