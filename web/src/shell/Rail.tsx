/**
 * The canvas's 108 px rail with its seven items (user's brief; eng review kept
 * it). Only Scans has screens in this release, so the others are shown but are
 * not links: a link that goes nowhere would mislead keyboard and screen-reader
 * users.
 */
import {
  ChartColumnBig, Database, EyeOff, FileSearch, FileText, ScanSearch, ShieldCheck,
  type LucideIcon,
} from "lucide-react";
import { NavLink } from "react-router-dom";

import { useSession } from "../session/SessionGate";

interface Item { key: string; label: string; icon: LucideIcon; to?: string }

const ITEMS: Item[] = [
  { key: "overview", label: "Overview", icon: ChartColumnBig },
  { key: "sources", label: "Sources", icon: Database },
  { key: "scans", label: "Scans", icon: ScanSearch, to: "/scans" },
  { key: "findings", label: "Findings", icon: FileSearch },
  { key: "policies", label: "Policies", icon: ShieldCheck },
  { key: "redaction", label: "Redaction", icon: EyeOff },
  { key: "reports", label: "Reports", icon: FileText },
];

export function Rail({ activeCount }: { activeCount: number }) {
  const { session, signOut } = useSession();
  return (
    <aside className="rail" aria-label="AI Data Discovery">
      <div className="rail-logo">
        <img src="/favicon.svg" alt="Data Safeguard" />
        <span className="rail-product">AI Data<br />Discovery</span>
      </div>
      <nav aria-label="Primary" style={{ width: "100%" }}>
        <ul className="rail-nav">
          {ITEMS.map(({ key, label, icon: Icon, to }) => (
            <li key={key}>
              {to ? (
                <NavLink className="rail-item" to={to}>
                  <Icon aria-hidden="true" />
                  {label}
                  {activeCount > 0 && (
                    <>
                      <span className="rail-count" aria-hidden="true">{activeCount}</span>
                      <span className="sr-only">, {activeCount} active</span>
                    </>
                  )}
                </NavLink>
              ) : (
                <span className="rail-item rail-item--unavailable" aria-disabled="true">
                  <Icon aria-hidden="true" />
                  {label}
                  <span className="sr-only">, not available in this release</span>
                </span>
              )}
            </li>
          ))}
        </ul>
      </nav>
      {session?.signed_in_with === "session" && (
        <div className="rail-user">
          <span className="rail-user-name"><span className="sr-only">Signed in as </span>{session.actor}</span>
          <button type="button" className="rail-signout" onClick={() => void signOut()}>Sign Out</button>
        </div>
      )}
    </aside>
  );
}
