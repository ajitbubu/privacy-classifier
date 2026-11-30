/**
 * Next Best Action (web W73, the canvas's Sentinel component): on the persona's home page, the
 * one thing most worth doing next, taken from what the app really has waiting (GET /v1/overview's
 * attention list: findings awaiting review, a source or scan that failed, secrets found). Each
 * persona prefers its own kinds; with nothing of theirs waiting, nothing shows. Never a made-up
 * task, and never a value.
 */
import { ArrowRight } from "lucide-react";
import { Link, useLocation } from "react-router-dom";

import { api } from "../api/client";
import type { AttentionItem } from "../api/types";
import { Button } from "../ds";
import { usePoll } from "../hooks/usePoll";
import { attentionCopy } from "../pages/Overview";
import { homeOf, type PersonaId, usePersona } from "./persona";

/** The attention kinds each persona acts on, most wanted first. */
export const PREFERS: Record<PersonaId, AttentionItem["kind"][]> = {
  cpo: ["secrets", "awaiting_review", "source_failed", "scan_failed"],
  dpo: ["awaiting_review", "secrets"],
  steward: ["awaiting_review", "secrets"],
  engineer: ["source_failed", "scan_failed"],
  auditor: [],
};

export function pickAction(persona: PersonaId, items: AttentionItem[]): AttentionItem | null {
  for (const kind of PREFERS[persona]) {
    const item = items.find((i) => i.kind === kind);
    if (item) return item;
  }
  return null;
}

export function NextBestAction() {
  const [persona] = usePersona();
  const { pathname } = useLocation();
  const home = persona !== null && pathname === homeOf(persona);
  const { data } = usePoll(() => (home ? api.overview(8) : Promise.resolve(null)), home ? 60_000 : null, [home]);
  const item = home && persona && data ? pickAction(persona, data.attention) : null;
  if (!item) return null;
  const copy = attentionCopy(item);
  return (
    <section id="nba" className="nba" aria-labelledby="nba-label">
      <div className="nba-text">
        <span className="nba-label" id="nba-label">Next best action</span>
        <span className="nba-title">{copy.title}</span>
        <span className="nba-detail">{copy.fix}</span>
      </div>
      {copy.to && <Button as={Link} to={copy.to}>{copy.cta}<ArrowRight aria-hidden="true" /></Button>}
    </section>
  );
}
