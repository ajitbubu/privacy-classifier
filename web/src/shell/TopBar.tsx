/**
 * The top bar (web W52): where you are (the section), the theme switch (web W58) and who is
 * signed in, with Sign Out for a browser session; "Viewing as", the persona whose home "/" opens
 * (web W67). Below 768 px it also holds the button that
 * opens the sidebar. web W57: the search button opens the command palette (also Cmd/Ctrl K).
 */
import { Menu, Monitor, Moon, Search, Sun } from "lucide-react";
import { useLocation } from "react-router-dom";

import { useSession } from "../session/SessionGate";
import { PersonaSwitch } from "./PersonaSwitch";
import { sectionOf } from "./sections";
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
  const { pathname } = useLocation();
  const [theme, setTheme] = useTheme();
  return (
    <header className="topbar">
      <button type="button" className="topbar-menu" aria-expanded={menuOpen} aria-controls="app-sidebar"
              onClick={onMenu}>
        <Menu aria-hidden="true" /><span className="sr-only">Menu</span>
      </button>
      <span className="topbar-where">{sectionOf(pathname)?.label ?? ""}</span>
      <div className="topbar-end">
        <button type="button" className="topbar-search" onClick={onSearch} aria-keyshortcuts="Control+K Meta+K">
          <Search aria-hidden="true" /><span>Search</span><kbd aria-hidden="true">⌘K</kbd>
        </button>
        <PersonaSwitch className="persona-switch--top" />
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
            <span className="topbar-user-name"><span className="sr-only">Signed in as </span>{session.actor}</span>
            <button type="button" className="topbar-signout" onClick={() => void signOut()}>Sign Out</button>
          </div>
        )}
      </div>
    </header>
  );
}


