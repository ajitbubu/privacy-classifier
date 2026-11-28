import { type ReactNode, useState } from "react";

import { api } from "../api/client";
import { useHealth } from "../hooks/useHealth";
import { usePoll } from "../hooks/usePoll";
import { Notices } from "./Notices";
import { Sidebar } from "./Sidebar";
import { SystemBanner, systemProblem } from "./SystemBanner";
import { TopBar } from "./TopBar";

const RUNNING = new Set(["queued", "running", "pausing", "stopping", "paused"]);
const WAITING = new Set(["queued", "running", "pausing", "stopping"]);

// web W52: sidebar, top bar, then the page.
export function AppShell({ children }: { children: ReactNode }) {
  const scans = usePoll(api.listScans, 10_000);
  const health = useHealth();
  const [menuOpen, setMenuOpen] = useState(false);
  const list = scans.data?.scans ?? [];
  const active = list.filter((s) => RUNNING.has(s.state)).length;
  const apiDown = health.error?.code === "api_unreachable" || (health.error?.status ?? 0) >= 500;
  const problem = systemProblem(health.data, apiDown, list.some((s) => WAITING.has(s.state)));
  return (
    <div className="app-shell">
      <Sidebar activeCount={active} open={menuOpen} onNavigate={() => setMenuOpen(false)} />
      <div className="app-body">
        <TopBar menuOpen={menuOpen} onMenu={() => setMenuOpen((open) => !open)} />
        <main className="app-main" id="main">
          <SystemBanner problem={problem} onRetry={() => { void health.refresh(); void scans.refresh(); }} />
          <Notices />
          <div className={problem === "api_unreachable" ? "page page--offline" : "page"}
               aria-busy={problem === "api_unreachable" || undefined}>
            {children}
          </div>
        </main>
      </div>
    </div>
  );
}
