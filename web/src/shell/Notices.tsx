/**
 * web W17 (PRD P10, S6): in-app notices, on every page, for upload scans that finished, failed,
 * or were stopped because they stayed paused past the limit, since this browser last looked.
 * The first visit only starts the clock (no flood of old scans). What was seen is kept in this
 * browser only (localStorage); nothing about it reaches the server. Scan names and links only.
 */
import { Bell, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";

import { api } from "../api/client";
import type { Notice } from "../api/types";
import { useAnnounce } from "../components/Announcer";
import { Button } from "../ds";
import { usePoll } from "../hooks/usePoll";

export const SEEN_KEY = "pii.notices.seen";
const POLL_MS = 15_000;

function readSeen(): number | null {
  try {
    const value = Number(window.localStorage.getItem(SEEN_KEY));
    return Number.isFinite(value) && value > 0 ? value : null;
  } catch {
    return null;
  }
}

function writeSeen(ms: number) {
  try {
    window.localStorage.setItem(SEEN_KEY, String(ms));
  } catch { /* a private window: notices show again next time */ }
}

export function noticeText(notice: Notice): string {
  return { completed: `${notice.name} finished.`, failed: `${notice.name} couldn't finish.`,
           auto_stopped: `${notice.name} was stopped: it stayed paused longer than the limit. ` +
                         "Its finished files keep their results." }[notice.action];
}

export function Notices() {
  const announce = useAnnounce();
  const [seen, setSeen] = useState<number | null>(readSeen);
  const { data } = usePoll(() => api.notices(seen ?? 0), POLL_MS, [seen]);
  const announced = useRef(new Set<string>());

  // The first visit: start from now, so only what ends from here on is a notice
  useEffect(() => {
    if (seen === null && data) {
      writeSeen(data.now_ms);
      setSeen(data.now_ms);
    }
  }, [seen, data]);

  const notices = seen === null ? [] : (data?.notices ?? []).filter((n) => n.at_ms > seen);
  useEffect(() => {
    for (const n of notices) {
      const key = `${n.scan_id}:${n.action}:${n.at_ms}`;
      if (!announced.current.has(key)) {
        announced.current.add(key);
        announce(noticeText(n));
      }
    }
  }, [notices, announce]);

  if (notices.length === 0) return null;
  const dismiss = () => {
    const newest = Math.max(...notices.map((n) => n.at_ms));
    writeSeen(newest);
    setSeen(newest);
  };
  return (
    <section aria-label="Notices" className="notices">
      <Bell aria-hidden="true" className="notices-icon" />
      <ul>
        {notices.map((n) => (
          <li key={`${n.scan_id}:${n.action}:${n.at_ms}`} className={`notice notice--${n.action}`}>
            <span>{noticeText(n)}</span>{" "}
            <Link to={n.action === "auto_stopped" ? `/scans/${n.scan_id}` : `/scans/${n.scan_id}/results`}>
              {n.action === "completed" ? "View Results" : "Open Scan"}</Link>
          </li>
        ))}
      </ul>
      <Button variant="ghost" size="icon" aria-label="Dismiss notices" onClick={dismiss}><X aria-hidden="true" /></Button>
    </section>
  );
}
