/**
 * The top bar (web W52, W68): a card above the page, as the canvas draws its cards. The command
 * palette's search (web W57, also Cmd/Ctrl K), "Viewing as" (web W67, W69) with the persona's
 * action, the theme switch (web W58) and who is signed in, with Sign Out for a browser session.
 * Below 768 px it also holds the button that opens the sidebar.
 */
import { ArrowRight, Menu, Monitor, Moon, Search, Sun } from "lucide-react";
import { Link, useLocation } from "react-router-dom";

import { Button, UserPill } from "../ds";
import { useSession } from "../session/SessionGate";
import { personaOf, usePersona } from "./persona";
import { PersonaSwitch } from "./PersonaSwitch";
import { type ThemeChoice, useTheme } from "./theme";

const CHOICES: { value: ThemeChoice; label: string; icon: typeof Sun }[] = [
  { value: "light", label: "Light", icon: Sun },
  { value: "dark", label: "Dark", icon: Moon },
  { value: "system", label: "System", icon: Monitor },
];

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
      <button type="button" className="topbar-search" onClick={onSearch} aria-keyshortcuts="Control+K Meta+K">
        <Search aria-hidden="true" /><span>Search</span><kbd aria-hidden="true">⌘K</kbd>
      </button>
      <div className="topbar-end">
        <PersonaSwitch />
        {action && !pathname.startsWith(action.to) && (
          <Button as={Link} to={action.to}>{action.label}<ArrowRight aria-hidden="true" /></Button>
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
            <span className="sr-only">Signed in as </span>
            <UserPill name={session.actor} />
            <Button variant="outline" onClick={() => void signOut()}>Sign Out</Button>
          </div>
        )}
      </div>
    </header>
  );
}
