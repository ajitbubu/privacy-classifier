import type { ReactNode } from "react";

import { api } from "../api/client";
import { useHealth } from "../hooks/useHealth";
import { usePoll } from "../hooks/usePoll";
import { Notices } from "./Notices";
import { Rail } from "./Rail";
import { SystemBanner, systemProblem } from "./SystemBanner";

const RUNNING = new Set(["queued", "running", "pausing", "stopping", "paused"]);
const WAITING = new Set(["queued", "running", "pausing", "stopping"]);

export function AppShell({ children }: { children: ReactNode }) {
  const scans = usePoll(api.listScans, 10_000);
  const health = useHealth();
  const list = scans.data?.scans ?? [];
  const active = list.filter((s) => RUNNING.has(s.state)).length;
  const apiDown = health.error?.code === "api_unreachable" || (health.error?.status ?? 0) >= 500;
  const problem = systemProblem(health.data, apiDown, list.some((s) => WAITING.has(s.state)));
  return (
    <div className="shell">
      <Rail activeCount={active} />
      <main className="shell-main" id="main">
        <SystemBanner problem={problem} onRetry={() => { void health.refresh(); void scans.refresh(); }} />
        <Notices />
        <div className={problem === "api_unreachable" ? "page page--offline" : "page"}
             aria-busy={problem === "api_unreachable" || undefined}>
          {children}
        </div>
      </main>
    </div>
  );
}
