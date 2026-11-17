/**
 * System banner (ui design 2B): one role="status" line below the page header area
 * when the scanning service or its worker is down. Pages keep showing their
 * last data, greyed, while the API is unreachable.
 */
import { CircleAlert, RotateCcw, WifiOff } from "lucide-react";

import type { Health } from "../api/types";
import { Button } from "../ds";

export type SystemProblem = "api_unreachable" | "worker_offline" | "not_configured" | null;

export function systemProblem(health: Health | null, apiDown: boolean, workWaiting: boolean): SystemProblem {
  if (apiDown) return "api_unreachable";
  if (!health) return null;
  if (health.worker === "not_configured") return "not_configured";
  if (health.worker !== "ok" && workWaiting) return "worker_offline";
  return null;
}

export function SystemBanner({ problem, onRetry }: { problem: SystemProblem; onRetry: () => void }) {
  return (
    <div role="status" aria-live="polite">
      {problem === "api_unreachable" && (
        <div className="banner banner-warn system-banner">
          <WifiOff aria-hidden="true" />
          <span style={{ flex: 1 }}><strong>Can't reach the scanning service.</strong> Your scans are safe;
            we'll reconnect automatically.</span>
          <Button variant="outline" className="h44" onClick={onRetry}><RotateCcw aria-hidden="true" />Retry Now</Button>
        </div>
      )}
      {problem === "worker_offline" && (
        <div className="banner banner-warn system-banner">
          <CircleAlert aria-hidden="true" />
          <span><strong>Scans are waiting: the scan worker isn't running.</strong> Start it with{" "}
            <code>python -m pii_app.worker</code>, then this updates.</span>
        </div>
      )}
      {problem === "not_configured" && (
        <div className="banner banner-warn system-banner">
          <CircleAlert aria-hidden="true" />
          <span><strong>Upload scanning isn't set up on this server.</strong> Set PII_STORE_URL and
            PII_DATA_DIR, then restart the API.</span>
        </div>
      )}
    </div>
  );
}
