/**
 * The design system's Dialog is visual only. This wrapper adds what ui design 6A
 * requires: focus moves into the dialog (to the safest action), Tab stays
 * inside, Escape closes, and focus returns to whatever opened it.
 */
import { X } from "lucide-react";
import { type ReactNode, useEffect, useId, useRef } from "react";

import { Button, Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader,
         DialogTitle, Drawer, DrawerBody, DrawerDescription, DrawerFooter, DrawerHeader,
         DrawerTitle } from "../ds";

const FOCUSABLE = 'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), ' +
                  'textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

export function AccessibleDialog({ open, onClose, title, description, children, footer,
                                  drawer = false, eyebrow, steps, icon, badge, className }: {
  open: boolean;
  onClose: () => void;
  title: string;
  description?: ReactNode;
  children?: ReactNode;
  /** Actions; the element marked data-autofocus gets focus first. */
  footer: ReactNode;
  /** A panel from the right that scrolls inside, with a Close button in its header (the
   *  canvas's Add Source panel), instead of a centred dialog. */
  drawer?: boolean;
  /** Drawer only: "Step 1 of 2" above the title. */
  eyebrow?: string;
  /** Drawer only: each step's label, and which is current, shown under the description. */
  steps?: { label: string; current: boolean; done?: boolean }[];
  /** A decorative tile before the title (web W42: the connector's icon; web W72: a dialog's). */
  icon?: ReactNode;
  /** Dialog only: a status chip on the title's line (web W133: the elements dialog's). */
  badge?: ReactNode;
  /** Dialog only: a class on the panel, for a dialog laid out apart (web W133: wider, its icon
   *  beside the title). */
  className?: string;
}) {
  const titleId = useId();
  const descriptionId = useId();
  const panel = useRef<HTMLDivElement>(null);
  // The latest onClose, read when Escape is pressed: a parent that re-renders (typing in a field
  // whose state it holds) passes a new function each time, and focus must not move for that.
  const close = useRef(onClose);
  close.current = onClose;

  useEffect(() => {
    if (!open) return;
    const opener = document.activeElement as HTMLElement | null;
    const root = panel.current;
    const first = root?.querySelector<HTMLElement>("[data-autofocus]") ??
                  root?.querySelector<HTMLElement>(FOCUSABLE);
    first?.focus();

    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        close.current();
        return;
      }
      if (event.key !== "Tab" || !root) return;
      const items = [...root.querySelectorAll<HTMLElement>(FOCUSABLE)];
      if (items.length === 0) return;
      const [head, tail] = [items[0], items[items.length - 1]];
      if (event.shiftKey && document.activeElement === head) {
        event.preventDefault();
        tail.focus();
      } else if (!event.shiftKey && document.activeElement === tail) {
        event.preventDefault();
        head.focus();
      }
    };
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("keydown", onKey);
      opener?.focus();
    };
  }, [open]);

  if (!open) return null;
  if (drawer) {
    return (
      <Drawer open side="right" onOpenChange={(next: boolean) => { if (!next) onClose(); }}
              ref={panel} aria-labelledby={titleId} className="ad-drawer"
              aria-describedby={description ? descriptionId : undefined}>
        <DrawerHeader>
          <div className="ad-drawer-top">
            {icon && <span className="ad-drawer-icon" aria-hidden="true">{icon}</span>}
            <div className="ad-drawer-heading">
              {eyebrow && <span className="ad-eyebrow">{eyebrow}</span>}
              <DrawerTitle id={titleId}>{title}</DrawerTitle>
            </div>
            <Button variant="ghost" size="icon" aria-label="Close" onClick={onClose}><X aria-hidden="true" /></Button>
          </div>
          {description && <DrawerDescription id={descriptionId}>{description}</DrawerDescription>}
          {steps && (
            <ol className="ad-steps" aria-label="Steps">
              {steps.map((step) => (
                <li key={step.label} aria-current={step.current ? "step" : undefined}
                    className={step.current || step.done ? "ad-step ad-step--on" : "ad-step"}>{step.label}</li>
              ))}
            </ol>
          )}
        </DrawerHeader>
        <DrawerBody>{children}</DrawerBody>
        <DrawerFooter>{footer}</DrawerFooter>
      </Drawer>
    );
  }
  return (
    <Dialog open onOpenChange={(next: boolean) => { if (!next) onClose(); }}>
      <DialogContent ref={panel} className={className} showCloseButton onClose={onClose} closeButtonLabel="Close" aria-labelledby={titleId}
                     aria-describedby={description ? descriptionId : undefined}>
        <DialogHeader>
          {icon && <span className="ad-dialog-icon" aria-hidden="true">{icon}</span>}
          {badge ? <div className="ad-dialog-titlerow"><DialogTitle id={titleId}>{title}</DialogTitle>{badge}</div>
            : <DialogTitle id={titleId}>{title}</DialogTitle>}
          {description && <DialogDescription id={descriptionId}>{description}</DialogDescription>}
        </DialogHeader>
        {children}
        <DialogFooter>{footer}</DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
