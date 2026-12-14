/**
 * Person lookup (web W56, redesign E3, R6; web W112: the person's "person basis flow"): one data
 * subject, found by several of their identifiers at once (an e-mail, a phone number, a national ID),
 * to answer a request about their data (GDPR Art. 15 and 17, DPDP, CCPA). Admins only, as the API
 * (POST /v1/lookup/person, named sign-in; each identifier recorded: who, data type, how many).
 *
 * Three steps on one page: identify the person, see where their data is (by place: a source's table,
 * file or message, or an upload's file, with the identifiers found there), then act (review a
 * source's findings, or review and redact an upload's file). A place's other data types are listed
 * apart and called the place's: a table holds many people.
 *
 * The values are typed, sent in the request body only and cleared from every field after every
 * outcome (matches, none, or an error); autocomplete off, never in the address or the browser's
 * storage, never shown back. Sources and uploads are counted apart (web K15). No match is not
 * absence: the value may be in something not read, or not detected, and sources or upload scans
 * awaiting a rescan cannot be compared (they are named).
 */
import { Plus, Search, X } from "lucide-react";
import { type FormEvent, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";

import { api, ApiError } from "../api/client";
import type { PersonPlaceSource, PersonPlaceUpload, PersonResult } from "../api/types";
import { PageHeader } from "../components/PageHeader";
import { errorCopy } from "../copy/errors";
import { Badge, Button, Input, Select } from "../ds";
import { formatDateTime } from "../format";
import { usePoll } from "../hooks/usePoll";
import { RoleBanner } from "../session/SessionGate";

const MAX_IDENTIFIERS = 10;  // audit/person.MAX_IDENTIFIERS

const STATUS: Record<PersonPlaceSource["status"], string> = {
  current: "Found in the latest run", unverified: "Not read in the latest run",
  not_detected: "Not found in the latest run", asset_not_listed: "No longer listed",
};

/** Held now: an upload's file, or a source place found in its latest read and not marked a false
 *  positive. These come first and are what the summary counts. */
const held = (p: PersonPlaceSource | PersonPlaceUpload) =>
  p.kind === "upload" || (p.status === "current" && !p.suppressed);

function problemOf(caught: unknown): string {
  const code = caught instanceof ApiError ? caught.code : "unexpected_error";
  if (code === "named_actor_required") return "Lookups need your own sign-in, not a shared key.";
  const copy = errorCopy(code);
  return `${copy.title} ${copy.fix}`.trim();
}

interface Row { key: number; entity: string; value: string }

export function Lookup() {
  const catalog = usePoll(api.catalog, null);
  const history = usePoll(api.lookups, null);
  const [rows, setRows] = useState<Row[]>([{ key: 0, entity: "", value: "" }]);
  const nextKey = useRef(1);
  const [pending, setPending] = useState(false);
  const [result, setResult] = useState<PersonResult | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const live = useRef(true);
  // Set on every mount: StrictMode mounts twice, and an answer after leaving the page is dropped.
  useEffect(() => { live.current = true; return () => { live.current = false; }; }, []);

  const types = [...(catalog.data?.data_types ?? [])].sort((a, b) => a.name.localeCompare(b.name));
  const typeName = (id: string) => types.find((t) => t.id === id)?.name ?? id;
  const ready = rows.every((r) => r.entity && r.value.trim());
  const set = (key: number, change: Partial<Row>) =>
    setRows((all) => all.map((r) => (r.key === key ? { ...r, ...change } : r)));

  async function search(event: FormEvent) {
    event.preventDefault();
    if (pending || !ready) return;
    setPending(true);
    setProblem(null);
    setResult(null);
    const sent = rows.map((r) => ({ entity: r.entity, value: r.value }));
    setRows((all) => all.map((r) => ({ ...r, value: "" })));  // cleared on every outcome
    try {
      const answer = await api.lookupPerson(sent);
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

  const places = result ? [...result.places.filter(held), ...result.places.filter((p) => !held(p))] : [];
  const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
  const s = result?.summary;

  return (
    <>
      <PageHeader title="Person Lookup"
        meta="Admins only · every lookup is recorded (who, data type, how many matches), never the value" />
      <RoleBanner need="admin" what="Looking up a person's data" />

      <section aria-labelledby="lookup-title" className="card section-pad">
        <h2 id="lookup-title" className="section-title">1 · Identify the Person</h2>
        <p className="muted lookup-note">Add each identifier you have for them: an e-mail, a phone number, an ID
          number. More identifiers find more of their data.</p>
        <form className="person-form" onSubmit={(e) => void search(e)} autoComplete="off">
          {rows.map((r, i) => (
            <div key={r.key} className="lookup-form person-row">
              <label className="lookup-field">Data type
                <Select className="h44" size="lg" aria-label={`Data type ${i + 1}`} value={r.entity}
                        placeholder="Choose a data type" onValueChange={(v: string) => set(r.key, { entity: v })}
                        options={types.map((t) => ({ value: t.id, label: t.name }))} />
              </label>
              <label className="lookup-field lookup-field--value">Value
                <Input className="h44" aria-label={`Value ${i + 1}`} value={r.value} autoComplete="off"
                       spellCheck={false} autoCorrect="off" autoCapitalize="off" maxLength={500}
                       onChange={(e: { target: { value: string } }) => set(r.key, { value: e.target.value })} />
              </label>
              {rows.length > 1 && (
                <Button type="button" variant="ghost" className="h44" aria-label={`Remove identifier ${i + 1}`}
                        onClick={() => setRows((all) => all.filter((x) => x.key !== r.key))}><X aria-hidden="true" /></Button>
              )}
            </div>
          ))}
          <div className="person-actions">
            <Button type="button" variant="outline" className="h44" disabled={rows.length >= MAX_IDENTIFIERS}
                    onClick={() => setRows((all) => [...all, { key: nextKey.current++, entity: "", value: "" }])}>
              <Plus aria-hidden="true" />Add Identifier
            </Button>
            <Button type="submit" variant="default" className="h44" disabled={pending || !ready}>
              <Search aria-hidden="true" />{pending ? "Searching…" : "Find This Person"}
            </Button>
          </div>
        </form>
        <p className="muted lookup-note">Searches scheduled sources and upload scans still holding their files.
          Each value is sent once and cleared; it is never stored, logged or shown back. Up to {MAX_IDENTIFIERS} identifiers.</p>
      </section>

      {problem && <p role="alert" className="inline-error">{problem}</p>}

      {result && s && (
        <section aria-labelledby="where-title" className="card section-pad person-where" aria-live="polite">
          <h2 id="where-title" className="section-title">2 · Where Their Data Is</h2>
          <dl className="es-figures">
            <div><dt>Sources</dt><dd className="num">{s.sources}</dd></div>
            <div><dt>Places in Sources</dt><dd className="num">{s.source_places}</dd></div>
            <div><dt>Upload Files</dt><dd className="num">{s.upload_files}</dd></div>
            <div><dt>Data Types There</dt><dd className="num">{s.data_types.length}</dd></div>
          </dl>
          <ul className="person-ids" aria-label="Each identifier">
            {result.identifiers.map((id, i) => (
              <li key={i}><strong>{typeName(id.entity)}</strong>: {id.sources || id.upload_files
                ? `${plural(id.sources, "place")} in sources, ${plural(id.upload_files, "upload file")}`
                : "no match"}</li>
            ))}
          </ul>
          {places.length === 0 ? (
            <p className="muted">No match does not mean their data isn't held: it may be in something that wasn't
              read, or wasn't detected.</p>
          ) : (
            <div className="dv-table">
              <table>
                <thead><tr><th scope="col">Where</th><th scope="col">Place</th><th scope="col">Their identifiers</th>
                  <th scope="col">Also in this place</th><th scope="col">Status</th><th scope="col">Next</th></tr></thead>
                <tbody>
                  {places.map((p) => (
                    <tr key={p.kind === "source" ? `s:${p.asset_id}` : `u:${p.file_id}`}>
                      <td><span className="cell-stack"><span className="cell-strong">{p.kind === "source" ? p.source : p.scan}</span>
                        <span className="cell-sub">{p.kind === "source" ? "Connected source" : "Upload scan"}</span></span></td>
                      <td className="muted">{p.kind === "source" ? p.locator : `${p.file} · ${plural(p.places, "place")}`}</td>
                      <td><span className="person-chips">{p.matched.map((e) => <Badge key={e} variant="accent">{typeName(e)}</Badge>)}</span></td>
                      <td className="muted">{p.also_found.length ? p.also_found.map(typeName).join(", ") : "Nothing else"}</td>
                      <td>{p.kind === "source" ? `${STATUS[p.status]}${p.suppressed ? " · marked a false positive" : ""}` : "In the scan's results"}</td>
                      <td>{p.kind === "source"
                        ? <Link to={`/findings?scope=sources&source=${encodeURIComponent(p.source)}`}>Review Findings</Link>
                        : <Link to={`/scans/${p.scan_id}/detections?file=${encodeURIComponent(p.file_id)}`}>Review and Redact</Link>}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <p className="muted lookup-note">"Also in this place" lists the other data types the place holds. A table or
            shared file holds many people's data, so they may not be this person's.</p>
          {result.awaiting_rescan.length > 0 && (
            <p role="status" className="banner banner-info">
              Not compared yet, awaiting a rescan: {result.awaiting_rescan.join(", ")}. A match there can't be
              ruled out until they run again.
            </p>
          )}
          {result.uploads_awaiting_rescan.length > 0 && (
            <p role="status" className="banner banner-info">
              Not compared yet, scanned under older rules: {result.uploads_awaiting_rescan.map((u) => u.scan).join(", ")}.
              Scan them again to compare.
            </p>
          )}
        </section>
      )}

      {result && places.length > 0 && (
        <section aria-labelledby="next-title" className="card section-pad">
          <h2 id="next-title" className="section-title">3 · Act on the Request</h2>
          <ul className="person-next">
            <li><strong>Access request:</strong> the places above are where their identifiers were found. Open each
              to see what is held there.</li>
            <li><strong>Erasure or correction:</strong> an upload's file can be redacted from Review and Redact. A
              connected source is never changed by a scan: its owner changes the record, and the next scan shows it gone.</li>
          </ul>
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
