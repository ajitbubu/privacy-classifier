/**
 * web W99 (the canvas's 00b row "⋯"): a row's less used actions behind one button. A menu button
 * (aria-haspopup) opens a list of menu items; arrow keys move between them, Escape or a click
 * elsewhere closes it and focus goes back to the button.
 */
import { MoreHorizontal } from "lucide-react";
import { type ReactNode, useEffect, useId, useRef, useState } from "react";
import { Link } from "react-router-dom";

export type MenuAction =
  | { label: string; onSelect: () => void; to?: never }
  | { label: string; to: string; onSelect?: never };

export function ActionMenu({ label, actions, icon }: { label: string; actions: MenuAction[]; icon?: ReactNode }) {
  const [open, setOpen] = useState(false);
  const button = useRef<HTMLButtonElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const id = useId();
  const items = () => [...(list.current?.querySelectorAll<HTMLElement>("[role=menuitem]") ?? [])];

  useEffect(() => {
    if (!open) return;
    items()[0]?.focus();
    const away = (e: MouseEvent) => {
      if (!list.current?.contains(e.target as Node) && !button.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", away);
    return () => document.removeEventListener("mousedown", away);
  }, [open]);

  if (actions.length === 0) return null;
  const close = () => { setOpen(false); button.current?.focus(); };
  function onKey(e: React.KeyboardEvent) {
    const all = items();
    const at = all.indexOf(document.activeElement as HTMLElement);
    if (e.key === "Escape") { e.preventDefault(); close(); }
    else if (e.key === "ArrowDown") { e.preventDefault(); all[(at + 1) % all.length]?.focus(); }
    else if (e.key === "ArrowUp") { e.preventDefault(); all[(at - 1 + all.length) % all.length]?.focus(); }
    else if (e.key === "Home") { e.preventDefault(); all[0]?.focus(); }
    else if (e.key === "End") { e.preventDefault(); all[all.length - 1]?.focus(); }
    else if (e.key === "Tab") setOpen(false);
  }

  return (
    <span className="action-menu">
      <button ref={button} type="button" className="action-menu-button" aria-label={label}
              aria-haspopup="menu" aria-expanded={open} aria-controls={open ? id : undefined}
              onClick={() => setOpen((o) => !o)}>
        {icon ?? <MoreHorizontal aria-hidden="true" />}
      </button>
      {open && (
        <div ref={list} id={id} role="menu" aria-label={label} className="action-menu-list" onKeyDown={onKey}>
          {actions.map((a) => a.to !== undefined
            ? <Link key={a.label} role="menuitem" tabIndex={-1} to={a.to} className="action-menu-item"
                    onClick={() => setOpen(false)}>{a.label}</Link>
            : <button key={a.label} type="button" role="menuitem" tabIndex={-1} className="action-menu-item"
                      onClick={() => { setOpen(false); a.onSelect(); }}>{a.label}</button>)}
        </div>
      )}
    </span>
  );
}
