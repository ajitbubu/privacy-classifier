/**
 * Persona homes (web W67, DESIGN.md "Persona homes"): who is looking picks the page "/" opens,
 * and nothing else. A persona applies no filter, hides no section and changes no permission: what
 * a person may do still comes from their role (viewer, reviewer, admin) on the server.
 *
 * Kept in this browser only, like the theme (eng review: no server record for a setting that
 * grants nothing). Storage that is blocked or throws leaves no persona, and "/" opens the
 * Overview.
 */
import { useSyncExternalStore } from "react";

export type PersonaId = "privacy_officer" | "security" | "legal" | "analyst";

export const PERSONAS: { id: PersonaId; label: string; home: string; lead: string }[] = [
  { id: "privacy_officer", label: "Privacy officer", home: "/inventory", lead: "Inventory" },
  { id: "security", label: "Security", home: "/detection", lead: "Detection" },
  { id: "legal", label: "Legal", home: "/redaction", lead: "Redaction" },
  { id: "analyst", label: "Analyst", home: "/findings", lead: "Findings" },
];
export const OVERVIEW = "/overview";

const KEY = "pii-persona";
const listeners = new Set<() => void>();

export function readPersona(): PersonaId | null {
  try {
    const saved = window.localStorage.getItem(KEY);
    return PERSONAS.some((p) => p.id === saved) ? (saved as PersonaId) : null;
  } catch {
    return null;
  }
}

let current: PersonaId | null = readPersona();

export function setPersona(id: PersonaId | null) {
  current = id;
  try {
    if (id) window.localStorage.setItem(KEY, id);
    else window.localStorage.removeItem(KEY);
  } catch {
    /* blocked storage: the choice lasts until the page closes */
  }
  listeners.forEach((listener) => listener());
}

/** The page "/" opens: the persona's home, or the Overview with none. */
export const homeOf = (id: PersonaId | null) => PERSONAS.find((p) => p.id === id)?.home ?? OVERVIEW;

export function usePersona(): [PersonaId | null, (id: PersonaId | null) => void] {
  const id = useSyncExternalStore((listener) => {
    listeners.add(listener);
    return () => listeners.delete(listener);
  }, () => current);
  return [id, setPersona];
}

/** For tests: read storage again, as a fresh page load would. */
export function reloadPersona() { current = readPersona(); listeners.forEach((listener) => listener()); }
