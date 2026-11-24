/**
 * gap T59, web W44: choose a folder on the scanning machine, one level at a time. The server
 * lists subfolders by name only, never a link, and only under PII_SCAN_ROOTS when that is set.
 * It is the Folder field of the folder connector's configuration panel (it used to be a dialog of
 * its own).
 */
import { Folder, FolderUp } from "lucide-react";
import { useEffect, useState } from "react";

import { api, ApiError } from "../api/client";
import type { FolderListing } from "../api/types";
import { errorCopy } from "../copy/errors";
import { Button } from "../ds";

export const baseName = (path: string) => path.split("/").filter(Boolean).pop() ?? "";
const format = (n: number) => n.toLocaleString();

export function FolderPicker({ value, onChange, labelId }: {
  value: string; onChange: (path: string) => void; labelId?: string;
}) {
  const path = value === "" ? null : value;
  const [listing, setListing] = useState<FolderListing | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    setListing(null);
    setLoadError(null);
    api.folders(path).then((found) => { if (live) setListing(found); })
      .catch((caught) => { if (live) setLoadError(caught instanceof ApiError ? caught.code : "unexpected_error"); });
    return () => { live = false; };
  }, [path]);

  const problem = loadError ? errorCopy(loadError) : null;
  return (
    <div className="fs-picker" role="group" aria-labelledby={labelId}>
      <div className="fs-current" aria-live="polite">
        <span className="mono fs-path">{path ?? "Choose a starting folder"}</span>
        {listing && path !== null && (
          <span className="cell-sub">
            {format(listing.supported_files)} {listing.supported_files === 1 ? "file" : "files"} here of a type the
            scanner reads. Subfolders are scanned too.
          </span>
        )}
      </div>
      <div className="fs-nav">
        <Button variant="outline" size="sm" disabled={path === null}
                onClick={() => onChange(listing?.parent ?? "")}><FolderUp aria-hidden="true" />Up</Button>
        {path !== null && <Button variant="ghost" size="sm" onClick={() => onChange("")}>Starting Folders</Button>}
      </div>
      {problem && <p role="alert" className="inline-error">{problem.title} {problem.fix}</p>}
      {!listing && !problem && <p className="cell-sub" aria-busy="true">Loading folders…</p>}
      {listing && (
        listing.folders.length === 0 ? <p className="cell-sub">No subfolders here.</p> : (
          <ul className="fs-list" aria-label={path === null ? "Starting folders" : "Subfolders"}>
            {listing.folders.map((folder) => (
              <li key={folder.path}>
                <button type="button" className="fs-item" onClick={() => onChange(folder.path)}>
                  <Folder aria-hidden="true" /><span>{folder.name}</span>
                </button>
              </li>
            ))}
          </ul>
        )
      )}
      {listing?.truncated && <p className="cell-sub">This folder is large: not every subfolder is shown.</p>}
    </div>
  );
}
