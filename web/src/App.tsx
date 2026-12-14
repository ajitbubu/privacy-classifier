import { lazy, Suspense } from "react";
import { Navigate, Route, Routes } from "react-router-dom";

import { AnnouncerProvider } from "./components/Announcer";
import { Configure } from "./pages/Configure";
import { OAuthCallback } from "./pages/OAuthCallback";
import { DetectionReview } from "./pages/DetectionReview";
import { Findings } from "./pages/Findings";
import { Detection } from "./pages/Detection";
import { Inventory } from "./pages/Inventory";
import { InventorySystem } from "./pages/InventorySystem";
import { InventoryUploads } from "./pages/InventoryUploads";
import { Lookup } from "./pages/Lookup";
import { Overview } from "./pages/Overview";
import { Policies } from "./pages/Policies";
import { Placeholder } from "./pages/Placeholder";
import { Redaction } from "./pages/Redaction";
import { RedactionPreview } from "./pages/RedactionPreview";
import { PreScanStyle, RedactionStyle } from "./pages/RedactionStyle";
import { Reports } from "./pages/Reports";
import { Sources } from "./pages/Sources";
import { SourceScan } from "./pages/SourceScan";
import { ScanProgress } from "./pages/ScanProgress";
import { ScanResults } from "./pages/ScanResults";
import { RunningScans } from "./pages/RunningScans";
import { Upload } from "./pages/Upload";
import { SessionGate } from "./session/SessionGate";
import { AppShell } from "./shell/AppShell";
import { UploadsProvider } from "./upload-queue/UploadQueue";

/** Routes for the 7 designed screens, in the order a scan moves through them. */
export const ROUTES = {
  overview: "/overview",  // web W26; "/" opens the persona's home (web W67)
  detection: "/detection",  // web W65: the Detection page
  inventory: "/inventory",  // web W63
  inventorySystem: "/inventory/sources/:name",  // web W63: one system's objects
  inventoryUploads: "/inventory/uploads",  // web W114: the uploaded files as one place
  findings: "/findings",  // web W25
  reports: "/reports",  // web W21
  redaction: "/redaction",  // web W28
  policies: "/policies",  // web W27
  sources: "/sources",  // web W22
  lookup: "/lookup",  // web W56 (redesign E3): admins
  runningScans: "/scans",
  upload: "/scans/new",
  sourceScan: "/scans/new/source",  // web W113: a source scan's Configure and Scan steps
  configure: "/scans/:id/configure",
  style: "/scans/:id/redaction",  // web W32 (K19): the redaction job, after detection
  progress: "/scans/:id",
  results: "/scans/:id/results",
  detections: "/scans/:id/detections",  // web W33 (K20): side-by-side detection viewer
  preview: "/scans/:id/preview",
} as const;

// Development builds only: the import is dropped from the production bundle.
const DevComponents = import.meta.env.DEV ? lazy(() => import("./pages/DevComponents")) : null;

export function App() {
  return (
    <AnnouncerProvider>
      <SessionGate>
      <UploadsProvider>
      <AppShell>
        <Routes>
          <Route path="/" element={<Navigate replace to={ROUTES.overview} />} />  {/* web W82: no personas */}
          <Route path={ROUTES.overview} element={<Overview />} />
          <Route path={ROUTES.detection} element={<Detection />} />
          <Route path={ROUTES.inventory} element={<Inventory />} />
          <Route path={ROUTES.inventorySystem} element={<InventorySystem />} />
          <Route path={ROUTES.inventoryUploads} element={<InventoryUploads />} />
          <Route path={ROUTES.findings} element={<Findings />} />
          <Route path={ROUTES.reports} element={<Reports />} />
          <Route path={ROUTES.redaction} element={<Redaction />} />
          <Route path={ROUTES.policies} element={<Policies />} />
          <Route path={ROUTES.sources} element={<Sources />} />
          <Route path={ROUTES.lookup} element={<Lookup />} />
          <Route path={ROUTES.runningScans} element={<RunningScans />} />
          <Route path={ROUTES.upload} element={<Upload />} />
          <Route path={ROUTES.sourceScan} element={<SourceScan />} />
          <Route path={ROUTES.configure} element={<Configure />} />
          <Route path={ROUTES.style} element={<RedactionStyle />} />
          <Route path="/scans/:id/style" element={<PreScanStyle />} />  {/* web W86: the wizard's step 3 */}
          <Route path={ROUTES.progress} element={<ScanProgress />} />
          <Route path={ROUTES.results} element={<ScanResults />} />
          <Route path={ROUTES.detections} element={<DetectionReview />} />
          <Route path={ROUTES.preview} element={<RedactionPreview />} />
          <Route path="/oauth/callback" element={<OAuthCallback />} />  {/* web W43c */}
          {DevComponents && (
            <Route path="/dev/components"
                   element={<Suspense fallback={<p className="muted" aria-busy="true">Loading…</p>}><DevComponents /></Suspense>} />
          )}
          <Route path="*" element={<Placeholder title="Page not found" />} />
        </Routes>
      </AppShell>
      </UploadsProvider>
      </SessionGate>
    </AnnouncerProvider>
  );
}
