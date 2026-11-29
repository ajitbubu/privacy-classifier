/**
 * Person lookup (web W56, redesign E3, R6): where a person's identifier was found in scheduled
 * sources and in upload scans still holding their files, to answer a request about their data
 * (GDPR Art. 15 and 17, DPDP, CCPA). Admins only, as the API (POST /v1/lookup, named sign-in;
 * every lookup recorded: who, data type, how many).
 *
 * The value is typed, sent in the request body only and cleared from the field after every
 * outcome (matches, none, or an error); autocomplete off, never in the address or the browser's
 * storage, never shown back. Sources and uploads are answered apart (web K15: a source counts
 * values, an upload counts places in a file). No match is not absence: the value may be in
 * something not read, or not detected, and sources or upload scans awaiting a rescan cannot be
 * compared (they are named). A deleted upload is never searched.
 */
import { Search } from "lucide-react";
import { type FormEvent, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";

import { api, ApiError } from "../api/client";
import type { LookupMatch, LookupResult } from "../api/types";
import { PageHeader } from "../components/PageHeader";
import { errorCopy } from "../copy/errors";
import { Button, Input, Select } from "../ds";
import { formatDateTime } from "../format";
import { usePoll } from "../hooks/usePoll";
import { RoleBanner } from "../session/SessionGate";

const STATUS: Record<LookupMatch["status"], string> = {
  current: "Found in the latest run", unverified: "Not read in the latest run",
  not_detected: "Not found in the latest run", asset_not_listed: "No longer listed",
};

/** Found now (current, not marked a false positive) first; the rest after, with their status. */
const held = (m: LookupMatch) => m.status === "current" && !m.suppressed;

function problemOf(caught: unknown): string {
  const code = caught instanceof ApiError ? caught.code : "unexpected_error";
  if (code === "named_actor_required") return "Lookups need your own sign-in, not a shared key.";
  const copy = errorCopy(code);
  return `${copy.title} ${copy.fix}`.trim();
}

export function Lookup() {
  const catalog = usePoll(api.catalog, null);
  const history = usePoll(api.lookups, null);
  const [entity, setEntity] = useState("");
  const [value, setValue] = useState("");
  const [pending, setPending] = useState(false);
  const [result, setResult] = useState<LookupResult | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const live = useRef(true);
  // Set on every mount: StrictMode mounts twice, and an answer after leaving the page is dropped.
  useEffect(() => { live.current = true; return () => { live.current = false; }; }, []);

  const types = [...(catalog.data?.data_types ?? [])].sort((a, b) => a.name.localeCompare(b.name));
  const typeName = (id: string) => types.find((t) => t.id === id)?.name ?? id;

  async function search(event: FormEvent) {
    event.preventDefault();
    if (pending || !entity || !value.trim()) return;
    setPending(true);
    setProblem(null);
    setResult(null);
    const sent = value;
    setValue("");  // cleared on every outcome: the value lives only in this request
    try {
      const answer = await api.lookup(entity, sent);
      if (live.current) setResult(answer);
    } catch (caught) {
      if (live.current) setProblem(problemOf(caught));
    } finally {
      if (live.current) {
        setPending(false);
        void history.refresh();
      }
    }
  }

  const found = (result?.matches ?? []).filter(held);
  const others = (result?.matches ?? []).filter((m) => !held(m));
  const sources = new Set(found.map((m) => m.source));
  const uploads = result?.uploads ?? [];
  const uploadScans = new Set(uploads.map((u) => u.scan_id));
  const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

  return (
    <>
      <PageHeader title="Person Lookup"
        meta="Admins only · every lookup is recorded (who, data type, how many matches), never the value" />
      <RoleBanner need="admin" what="Looking up a person's data" />

      <section aria-labelledby="lookup-title" className="card section-pad">
        <h2 id="lookup-title" className="section-title">Look Up a Value</h2>
        <form className="lookup-form" onSubmit={(e) => void search(e)} autoComplete="off">
          <label className="lookup-field">Data type
            <Select className="h44" size="lg" aria-label="Data type" value={entity} placeholder="Choose a data type"
                    onValueChange={(v: string) => setEntity(v)}
                    options={types.map((t) => ({ value: t.id, label: t.name }))} />
          </label>
          <label className="lookup-field lookup-field--value">Value
            <Input className="h44" aria-label="Value" value={value} autoComplete="off" spellCheck={false}
                   autoCorrect="off" autoCapitalize="off" maxLength={500}
                   onChange={(e: { target: { value: string } }) => setValue(e.target.value)} />
          </label>
          <Button type="submit" variant="default" className="h44" disabled={pending || !entity || !value.trim()}>
            <Search aria-hidden="true" />{pending ? "Searching…" : "Search"}
          </Button>
        </form>
        <p className="muted lookup-note">Searches scheduled sources and upload scans still holding their files.
          The value is sent once and cleared; it is never stored, logged or shown back.</p>
      </section>

      {problem && <p role="alert" className="inline-error">{problem}</p>}

      {result && (
        <section aria-labelledby="where-title" className="card section-pad" aria-live="polite">
          <h2 id="where-title" className="section-title">Where It Was Found</h2>
          <p className="lookup-summary">
            {found.length > 0
              ? `${typeName(result.entity)}: found in ${found.length} ${found.length === 1 ? "place" : "places"} in ${sources.size} ${sources.size === 1 ? "source" : "sources"}.`
              : `${typeName(result.entity)}: no match in scheduled sources.`}
          </p>
          {found.length === 0 && uploads.length === 0 && (
            <p className="muted">No match does not mean it isn't held: it may be in something that wasn't read,
              or wasn't detected.</p>
          )}
          {result.matches.length > 0 && (
            <div className="dv-table">
              <table>
                <thead><tr><th scope="col">Source</th><th scope="col">Place</th><th scope="col">Status</th></tr></thead>
                <tbody>
                  {[...found, ...others].map((m) => (
                    <tr key={m.finding_id}>
                      <td>{m.source}</td>
                      <td className="muted">{m.locator}{m.structural_path ? ` · ${m.structural_path}` : ""}</td>
                      <td>{STATUS[m.status]}{m.suppressed ? " · marked a false positive" : ""}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {result.awaiting_rescan.length > 0 && (
            <p role="status" className="banner banner-info">
              Not compared yet, awaiting a rescan: {result.awaiting_rescan.join(", ")}. A match there can't be
              ruled out until they run again.
            </p>
          )}

          <h3 className="section-title lookup-subtitle">In Upload Scans</h3>
          <p className="lookup-summary">
            {uploads.length > 0
              ? `Found in ${plural(uploads.length, "file", "files")} in ${plural(uploadScans.size, "upload scan", "upload scans")} still holding their files.`
              : "No match in upload scans still holding their files."}
          </p>
          {uploads.length > 0 && (
            <div className="dv-table">
              <table>
                <thead><tr><th scope="col">Scan</th><th scope="col">File</th>
                  <th scope="col" className="num">Places</th></tr></thead>
                <tbody>
                  {uploads.map((u) => (
                    <tr key={u.file_id}>
                      <td>{u.scan}</td>
                      <td><Link to={`/scans/${u.scan_id}/detections?file=${encodeURIComponent(u.file_id)}`}>{u.file}</Link></td>
                      <td className="num">{u.places}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {result.uploads_awaiting_rescan.length > 0 && (
            <p role="status" className="banner banner-info">
              Not compared yet, scanned under older rules: {result.uploads_awaiting_rescan.map((s) => s.scan).join(", ")}.
              Scan them again to compare.
            </p>
          )}
        </section>
      )}

      <section aria-labelledby="past-title" className="card" style={{ padding: "20px 0 8px", display: "flex", flexDirection: "column", gap: 12 }}>
        <h2 id="past-title" className="section-title" style={{ padding: "0 20px" }}>Past Lookups</h2>
        {history.error && <p role="alert" className="inline-error" style={{ padding: "0 20px" }}>{problemOf(history.error)}</p>}
        {history.data && history.data.lookups.length === 0 && <p className="muted" style={{ padding: "0 20px", margin: 0 }}>None yet.</p>}
        {history.data && history.data.lookups.length > 0 && (
          <div className="dv-table">
            <table>
              <thead><tr><th scope="col">When</th><th scope="col">Who</th><th scope="col">Data type</th>
                <th scope="col" className="num">Matches</th></tr></thead>
              <tbody>
                {history.data.lookups.map((l, i) => (
                  <tr key={`${l.looked_up_ms}-${i}`}>
                    <td>{formatDateTime(l.looked_up_ms)}</td><td>{l.actor}</td><td>{typeName(l.entity)}</td>
                    <td className="num">{l.matches}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </>
  );
}
