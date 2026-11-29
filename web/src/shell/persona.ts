/**
 * Personas (web W67, W69; the canvas's Sentinel page): who is looking picks the page "/" opens,
 * the sidebar's order (their home first), the top bar's action and the "Your flow" steps. A
 * persona applies no filter, hides no section and changes no permission: what a person may do
 * still comes from their role (viewer, reviewer, admin) on the server.
 *
 * Kept in this browser only, like the theme (eng review: no server record for a setting that
 * grants nothing). Storage that is blocked or throws, or a value from before web W69, leaves no
 * persona, and "/" opens the Overview.
 */
import { useSyncExternalStore } from "react";

import { sectionByKey, type SectionKey } from "./sections";

export type PersonaId = "cpo" | "dpo" | "steward" | "engineer" | "auditor";

/** One step of a persona's flow. `to` may hold `:id`, the scan in the current address; with
 *  none there, the step is shown but is not a link. */
export interface FlowStep { label: string; to: string }

export interface Persona {
  id: PersonaId; label: string; role: string;
  order: SectionKey[];  // every section, home first (Lookup last: admins only)
  action: { label: string; to: string };
  flow: { goal: string; steps: FlowStep[] };
}

// The canvas's five, their sidebar orders mapped to this app's sections (its Data Catalog is
// the Inventory, Protection Studio the Redaction page, Audit & Compliance the Reports page);
// the sections it has no place for sit beside their nearest one.
export const PERSONAS: Persona[] = [
  { id: "cpo", label: "Chief Privacy Officer / CISO", role: "CPO / CISO",
    order: ["overview", "findings", "redaction", "reports", "inventory", "detection", "sources", "scans", "policies", "lookup"],
    action: { label: "Open Reports", to: "/reports" },
    flow: { goal: "Organisation-wide risk posture", steps: [
      { label: "Review posture", to: "/overview" },
      { label: "Drill into top risks", to: "/inventory" },
      { label: "Approve redaction", to: "/redaction" },
      { label: "Export a report", to: "/reports" }] } },
  { id: "dpo", label: "DPO / Privacy Analyst", role: "DPO / Privacy Analyst",
    order: ["findings", "redaction", "inventory", "detection", "reports", "policies", "overview", "sources", "scans", "lookup"],
    action: { label: "Review Findings", to: "/findings" },
    flow: { goal: "Classification accuracy and policy", steps: [
      { label: "Triage findings", to: "/findings" },
      { label: "Check evidence side by side", to: "/scans/:id/detections" },
      { label: "Approve redaction", to: "/redaction" },
      { label: "Confirm compliance", to: "/reports" }] } },
  { id: "steward", label: "Data Steward / Owner", role: "Data Steward",
    order: ["inventory", "detection", "redaction", "findings", "overview", "scans", "sources", "reports", "policies", "lookup"],
    action: { label: "New Scan", to: "/scans/new" },
    flow: { goal: "Own and fix your domain's data", steps: [
      { label: "Pick a system", to: "/inventory" },
      { label: "Choose data to scan", to: "/scans/new" },
      { label: "Configure detection", to: "/scans/:id/configure" },
      { label: "Choose a redaction style", to: "/scans/:id/redaction" },
      { label: "Review redaction", to: "/scans/:id/preview" }] } },
  { id: "engineer", label: "Data / Platform Engineer", role: "Data / Platform Engineer",
    order: ["sources", "scans", "redaction", "inventory", "detection", "overview", "findings", "reports", "policies", "lookup"],
    action: { label: "Open Sources", to: "/sources" },
    flow: { goal: "Connect sources and run scans", steps: [
      { label: "Add a source", to: "/sources" },
      { label: "Choose data", to: "/scans/new" },
      { label: "Configure scan", to: "/scans/:id/configure" },
      { label: "Monitor scan", to: "/scans/:id" },
      { label: "Check running scans", to: "/scans" }] } },
  { id: "auditor", label: "Compliance Auditor", role: "Compliance Auditor",
    order: ["reports", "policies", "overview", "findings", "inventory", "detection", "redaction", "sources", "scans", "lookup"],
    action: { label: "Open Reports", to: "/reports" },
    flow: { goal: "Read-only evidence", steps: [
      { label: "Pick a regulation", to: "/policies" },
      { label: "Inspect redacted copies", to: "/redaction" },
      { label: "Review findings", to: "/findings" },
      { label: "Export evidence", to: "/reports" }] } },
];
export const OVERVIEW = "/overview";

const KEY = "pii-persona";
const listeners = new Set<() => void>();

export const personaOf = (id: PersonaId | null) => PERSONAS.find((p) => p.id === id) ?? null;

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

/** The page "/" opens: the persona's first section, or the Overview with none. */
export const homeOf = (id: PersonaId | null) => {
  const persona = personaOf(id);
  return persona ? sectionByKey(persona.order[0]).to : OVERVIEW;
};

export function usePersona(): [PersonaId | null, (id: PersonaId | null) => void] {
  const id = useSyncExternalStore((listener) => {
    listeners.add(listener);
    return () => listeners.delete(listener);
  }, () => current);
  return [id, setPersona];
}

/** For tests: read storage again, as a fresh page load would. */
export function reloadPersona() { current = readPersona(); listeners.forEach((listener) => listener()); }
