import { type ReactNode, useCallback, useState } from "react";

import { api } from "../api/client";
import { useHealth } from "../hooks/useHealth";
import { usePoll } from "../hooks/usePoll";
import { CommandPalette, ShortcutHelp, useShortcuts } from "./CommandPalette";
import { FlowStepper } from "./FlowStepper";
import { NextBestAction } from "./NextBestAction";
import { Notices } from "./Notices";
import { Sidebar } from "./Sidebar";
import { SystemBanner, systemProblem } from "./SystemBanner";
import { TopBar } from "./TopBar";

const RUNNING = new Set(["queued", "running", "pausing", "stopping", "paused"]);
const WAITING = new Set(["queued", "running", "pausing", "stopping"]);

// web W52, W73: the top bar, then the sidebar beside the page (the canvas's Sentinel shell).
export function AppShell({ children }: { children: ReactNode }) {
  const scans = usePoll(api.listScans, 10_000);
  const health = useHealth();
  const [menuOpen, setMenuOpen] = useState(false);
  const [palette, setPalette] = useState(false);  // web W57
  const [help, setHelp] = useState(false);
  const openPalette = useCallback(() => setPalette(true), []);
  useShortcuts(openPalette, useCallback(() => setHelp(true), []));
  const list = scans.data?.scans ?? [];
  const active = list.filter((s) => RUNNING.has(s.state)).length;
  const apiDown = health.error?.code === "api_unreachable" || (health.error?.status ?? 0) >= 500;
  const problem = systemProblem(health.data, apiDown, list.some((s) => WAITING.has(s.state)));
  return (
    <div className="app-shell">
      {/* web W73: the Sentinel shell: the top bar across the window, then the sidebar and the page */}
      <TopBar menuOpen={menuOpen} onMenu={() => setMenuOpen((open) => !open)} onSearch={openPalette} />
      <div className="app-body">
        <Sidebar activeCount={active} open={menuOpen} onNavigate={() => setMenuOpen(false)} />
        <main className="app-main" id="main">
          <SystemBanner problem={problem} onRetry={() => { void health.refresh(); void scans.refresh(); }} />
          <Notices />
          <div className={problem === "api_unreachable" ? "page page--offline" : "page"}
               aria-busy={problem === "api_unreachable" || undefined}>
            <FlowStepper />{/* web W71: the persona's flow, above every page */}
            <NextBestAction />{/* web W73: on the persona's home, from what is really waiting */}
            {children}
          </div>
        </main>
      </div>
      <CommandPalette open={palette} onClose={() => setPalette(false)} />
      <ShortcutHelp open={help} onClose={() => setHelp(false)} />
    </div>
  );
}
