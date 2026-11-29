/**
 * The command palette and keyboard shortcuts (web W57, redesign E4). Navigation only: nothing
 * that changes data runs from here. It lists pages (shell/sections.ts, the sidebar's own list),
 * scans and sources by name, from reads every role already has (/v1/upload-scans, the newest
 * 200; /v1/sources), loaded when it opens; never file contents or values.
 *
 * Cmd/Ctrl K opens it from anywhere unless another dialog is open. "g" then a letter jumps to a
 * section, and "?" lists the shortcuts; both are ignored while typing in a field.
 */
import { type KeyboardEvent as ReactKeyboardEvent, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";

import { api } from "../api/client";
import { AccessibleDialog } from "../components/AccessibleDialog";
import { useCan } from "../session/SessionGate";
import { SECTIONS, sectionsFor } from "./sections";

interface Entry { id: string; label: string; kind: "Page" | "Scan" | "Source"; detail?: string; to: string }

/** "g" then one of these letters; Redaction is "x", as "r" is Reports. */
export const JUMPS: Record<string, string> = {
  o: "/overview", d: "/detection", s: "/sources", c: "/scans", f: "/findings", p: "/policies", x: "/redaction", r: "/reports",
  l: "/lookup",  // web W56: admins only
};
const jumpsFor = (isAdmin: boolean) => Object.entries(JUMPS)
  .map(([key, to]) => ({ key, to, section: SECTIONS.find((s) => s.to === to)! }))
  .filter(({ section }) => !section.admin || isAdmin);

const MAX_SHOWN = 50;

const pagesFor = (isAdmin: boolean): Entry[] => [
  ...sectionsFor(isAdmin).map((s) => ({ id: `page:${s.key}`, label: s.label, kind: "Page" as const, to: s.to })),
  { id: "page:new", label: "New Scan", kind: "Page", detail: "Upload files", to: "/scans/new" },
];

/** Whether a key press belongs to a field (or an input method still composing). */
export function typing(event: KeyboardEvent): boolean {
  const target = event.target as HTMLElement | null;
  return event.isComposing || !!target?.closest?.("input, textarea, select, [contenteditable=''], [contenteditable='true']");
}

const otherDialogOpen = () => document.querySelector("[role='dialog'], [role='alertdialog']") !== null;

/** Cmd/Ctrl K, "g" then a letter, and "?" (web W57). */
export function useShortcuts(openPalette: () => void, openHelp: () => void) {
  const navigate = useNavigate();
  const isAdmin = useCan()("admin");
  useEffect(() => {
    let awaitingJump = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const onKey = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && !event.altKey && event.key.toLowerCase() === "k") {
        if (otherDialogOpen()) return;
        event.preventDefault();
        openPalette();
        return;
      }
      if (event.metaKey || event.ctrlKey || event.altKey || typing(event) || otherDialogOpen()) return;
      if (awaitingJump) {
        awaitingJump = false;
        clearTimeout(timer);
        const to = jumpsFor(isAdmin).find((j) => j.key === event.key.toLowerCase())?.to;
        if (to) {
          event.preventDefault();
          navigate(to);
        }
        return;
      }
      if (event.key === "g") {
        awaitingJump = true;
        timer = setTimeout(() => { awaitingJump = false; }, 1500);
      } else if (event.key === "?") {
        event.preventDefault();
        openHelp();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => { window.removeEventListener("keydown", onKey); clearTimeout(timer); };
  }, [navigate, openPalette, openHelp, isAdmin]);
}

export function CommandPalette({ open, onClose }: { open: boolean; onClose: () => void }) {
  const navigate = useNavigate();
  const isAdmin = useCan()("admin");
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  const [loaded, setLoaded] = useState<{ entries: Entry[]; truncated: boolean; failed: boolean } | null>(null);
  const listRef = useRef<HTMLUListElement>(null);

  useEffect(() => {
    if (!open) return;
    setQuery("");
    setActive(0);
    setLoaded(null);
    let live = true;
    void Promise.allSettled([api.listScans(), api.sources()]).then(([scans, sources]) => {
      if (!live) return;
      const entries: Entry[] = [];
      if (scans.status === "fulfilled") {
        for (const scan of scans.value.scans) {
          entries.push({ id: `scan:${scan.id}`, label: scan.name, kind: "Scan", detail: scan.state, to: `/scans/${scan.id}` });
        }
      }
      if (sources.status === "fulfilled") {
        for (const source of sources.value.sources) {
          entries.push({ id: `source:${source.id}`, label: source.name, kind: "Source", detail: "Findings",
                         to: `/findings?scope=sources&source=${encodeURIComponent(source.id)}` });
        }
      }
      setLoaded({ entries, failed: scans.status === "rejected" || sources.status === "rejected",
                  truncated: scans.status === "fulfilled" && scans.value.truncated });
    });
    return () => { live = false; };
  }, [open]);

  const shown = useMemo(() => {
    const wanted = query.trim().toLowerCase();
    return [...pagesFor(isAdmin), ...(loaded?.entries ?? [])]
      .filter((e) => !wanted || e.label.toLowerCase().includes(wanted))
      .slice(0, MAX_SHOWN);
  }, [query, loaded, isAdmin]);
  const current = shown[Math.min(active, shown.length - 1)];

  useEffect(() => {
    listRef.current?.querySelector("[aria-selected='true']")?.scrollIntoView?.({ block: "nearest" });
  }, [active]);

  function go(entry: Entry | undefined) {
    if (!entry) return;
    onClose();
    navigate(entry.to);
  }

  function onKeyDown(event: ReactKeyboardEvent) {
    if (event.key === "ArrowDown") { event.preventDefault(); setActive((i) => Math.min(i + 1, shown.length - 1)); }
    else if (event.key === "ArrowUp") { event.preventDefault(); setActive((i) => Math.max(i - 1, 0)); }
    else if (event.key === "Enter") { event.preventDefault(); go(current); }
  }

  return (
    <AccessibleDialog open={open} onClose={onClose} title="Go to"
                      footer={<span className="palette-hint">↑ ↓ to move · Enter to open · Esc to close</span>}>
      <input className="palette-input" data-autofocus role="combobox" aria-expanded="true"
             aria-controls="palette-list" aria-activedescendant={current ? `palette-${current.id}` : undefined}
             aria-label="Search pages, scans and sources" placeholder="Search pages, scans and sources"
             autoComplete="off" value={query}
             onChange={(e) => { setQuery(e.target.value); setActive(0); }} onKeyDown={onKeyDown} />
      <ul id="palette-list" className="palette-list" role="listbox" aria-label="Results" ref={listRef}>
        {shown.map((entry, index) => (
          <li key={entry.id} id={`palette-${entry.id}`} role="option" aria-selected={entry === current}
              className="palette-item" onMouseMove={() => setActive(index)} onClick={() => go(entry)}>
            <span className="palette-label">{entry.label}</span>
            <span className="palette-kind">{entry.kind}{entry.detail ? ` · ${entry.detail}` : ""}</span>
          </li>
        ))}
      </ul>
      {shown.length === 0 && <p className="palette-note">Nothing matches.</p>}
      {loaded === null && <p className="palette-note">Loading scans and sources…</p>}
      {loaded?.failed && <p className="palette-note" role="status">Scans or sources couldn't be loaded. Pages are still listed.</p>}
      {loaded?.truncated && <p className="palette-note">Showing the newest 200 scans.</p>}
    </AccessibleDialog>
  );
}

export function ShortcutHelp({ open, onClose }: { open: boolean; onClose: () => void }) {
  const isAdmin = useCan()("admin");
  return (
    <AccessibleDialog open={open} onClose={onClose} title="Keyboard shortcuts"
                      footer={<button type="button" className="palette-close" data-autofocus onClick={onClose}>Close</button>}>
      <dl className="shortcut-list">
        <div className="shortcut-row"><dt><kbd>Ctrl</kbd> or <kbd>⌘</kbd> + <kbd>K</kbd></dt><dd>Go to a page, scan or source</dd></div>
        {jumpsFor(isAdmin).map(({ key, section }) => (
          <div key={key} className="shortcut-row"><dt><kbd>g</kbd> then <kbd>{key}</kbd></dt><dd>{section.label}</dd></div>
        ))}
        <div className="shortcut-row"><dt><kbd>?</kbd></dt><dd>This list</dd></div>
      </dl>
    </AccessibleDialog>
  );
}
