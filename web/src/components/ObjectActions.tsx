/**
 * One data object's row actions (web W134, the user's choice "Eye + rescan + View Report"):
 *
 * - View Report: its Summary Report (a row per element) or Detailed Report (a row per finding with
 *   its status), CSV from GET /v1/inventory/sources/{name}/report; never a value.
 * - Rescan, or Retry when its latest read failed (an administrator's, for a source this app can
 *   run): the new scan's Choose Data with this object alone chosen and read again whether it
 *   changed or not (web W113's per-scan choices). Nothing runs until Start Scan is pressed.
 */
import { Download, Eye, RefreshCw } from "lucide-react";
import { useRef, useState } from "react";
import { Link } from "react-router-dom";

import { ApiError, downloadObjectReport } from "../api/client";
import { errorCopy } from "../copy/errors";
import { Button } from "../ds";
import { useAnnounce } from "./Announcer";

type Level = "summary" | "detailed";
export const REPORT_LABEL: Record<Level, string> = { summary: "Summary Report", detailed: "Detailed Report" };

/** Download one report; the error's title to show, or null when it was saved. */
export function useObjectReport(system: string, key: string) {
  const announce = useAnnounce();
  const [busy, setBusy] = useState<Level | null>(null);
  const [error, setError] = useState<string | null>(null);
  async function download(level: Level) {
    setBusy(level);
    setError(null);
    try {
      const { blob, name } = await downloadObjectReport(system, key, level);
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = name;
      link.click();
      URL.revokeObjectURL(url);
      announce(`${REPORT_LABEL[level]} ready: ${name}.`);
    } catch (caught) {
      setError(errorCopy(caught instanceof ApiError ? caught.code : "unexpected_error").title);
    } finally {
      setBusy(null);
    }
  }
  return { busy, error, download };
}

/** The dialog's two report links (08d's footer). */
export function ReportLinks({ system, objectKey }: { system: string; objectKey: string }) {
  const { busy, error, download } = useObjectReport(system, objectKey);
  return (
    <span className="obj-reports">
      {(["summary", "detailed"] as const).map((level) => (
        <button key={level} type="button" className="inv-link obj-report-link" disabled={busy !== null}
                aria-busy={busy === level} onClick={() => void download(level)}>
          <Download aria-hidden="true" />{busy === level ? "Preparing…" : REPORT_LABEL[level]}
        </button>
      ))}
      {error && <span role="alert" className="inline-error">{error}</span>}
    </span>
  );
}

/** A row's View Report menu. */
function ReportMenu({ system, object }: { system: string; object: { key: string; name: string } }) {
  const { busy, error, download } = useObjectReport(system, object.key);
  const menu = useRef<HTMLDetailsElement>(null);
  return (
    <div className="inv-export">
      <details ref={menu} className="inv-export-menu">
        <summary className="dsg-btn dsg-btn--outline dsg-btn--sm" aria-busy={busy !== null}
                 aria-label={`View report of ${object.name}`}>{busy ? "Preparing…" : "View Report"}</summary>
        <div className="inv-export-items">
          {(["summary", "detailed"] as const).map((level) => (
            <button key={level} type="button" disabled={busy !== null}
                    onClick={() => { if (menu.current) menu.current.open = false; void download(level); }}>
              {REPORT_LABEL[level]} (CSV)</button>
          ))}
        </div>
      </details>
      {error && <span role="alert" className="inline-error">{error}</span>}
    </div>
  );
}

export function rescanLink(system: string, object: string): string {
  return `/scans/new?${new URLSearchParams({ source: system, object }).toString()}`;
}

export function ObjectActions({ system, object, failed, canRescan, onOpen, openLabel }: {
  system: string; object: { key: string; name: string }; failed: boolean; canRescan: boolean;
  onOpen: () => void; openLabel: string;
}) {
  const to = rescanLink(system, object.name);
  return (
    <span className="obj-actions">
      {canRescan && failed && <Button as={Link} to={to} variant="outline" size="sm" aria-label={`Retry ${object.name}`}>Retry</Button>}
      <ReportMenu system={system} object={object} />
      {canRescan && !failed && (
        <Button as={Link} to={to} variant="ghost" size="icon" aria-label={`Rescan ${object.name}`} title="Rescan">
          <RefreshCw aria-hidden="true" /></Button>
      )}
      <Button variant="outline" size="icon" aria-label={openLabel} title="Elements" onClick={onOpen}><Eye aria-hidden="true" /></Button>
    </span>
  );
}
