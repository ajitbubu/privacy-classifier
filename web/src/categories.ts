/** The category chips' labels as the canvases draw them (Overview, Findings). */
import type { OverviewCategory } from "./api/types";

export const CATEGORY_LABELS: Record<OverviewCategory, string> = {
  pi: "PI · Personal", phi: "PHI · Health", pfi: "PFI · Financial", sens: "Sensitive",
  oid: "Online IDs", cred: "Credentials", custom: "Custom",
};

/** The short form used in tables (Risk Hotspots). */
export const CATEGORY_SHORT: Record<OverviewCategory, string> = {
  pi: "PI", phi: "PHI", pfi: "PFI", sens: "Sensitive", oid: "Online IDs", cred: "Credentials",
  custom: "Custom",
};
