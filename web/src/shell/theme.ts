/**
 * Light, dark or the system's choice (web W52, W58). The theme is the design system's own
 * `data-theme` attribute on <html>, so its parts and the app's tokens (styles/tokens.css) switch
 * together. The choice is kept in this browser only, as a convenience: storage that is blocked
 * or throws (a private window) leaves the system's choice, and the app renders either way.
 */
import { useEffect, useState } from "react";

export type ThemeChoice = "light" | "dark" | "system";
const KEY = "pii-theme";
const DARK = "(prefers-color-scheme: dark)";

export function readChoice(): ThemeChoice {
  try {
    const saved = window.localStorage.getItem(KEY);
    return saved === "light" || saved === "dark" || saved === "system" ? saved : "system";
  } catch {
    return "system";
  }
}

function saveChoice(choice: ThemeChoice) {
  try {
    window.localStorage.setItem(KEY, choice);
  } catch {
    /* blocked storage: the choice lasts until the page closes */
  }
}

const systemDark = () => (typeof window.matchMedia === "function" ? window.matchMedia(DARK).matches : false);

export function applyTheme(choice: ThemeChoice) {
  const dark = choice === "dark" || (choice === "system" && systemDark());
  document.documentElement.dataset.theme = dark ? "dark" : "light";
}

/** The person's choice; applied at once, and followed when the system changes under "system". */
export function useTheme(): [ThemeChoice, (choice: ThemeChoice) => void] {
  const [choice, setChoice] = useState<ThemeChoice>(readChoice);
  useEffect(() => {
    applyTheme(choice);
    if (choice !== "system" || typeof window.matchMedia !== "function") return;
    const media = window.matchMedia(DARK);
    const follow = () => applyTheme("system");
    media.addEventListener("change", follow);
    return () => media.removeEventListener("change", follow);
  }, [choice]);
  return [choice, (next) => { saveChoice(next); setChoice(next); }];
}
