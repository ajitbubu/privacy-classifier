/**
 * Applications and a source's business context (web W119). An application is a group of sources
 * an administrator names, with the organization and department it serves and who owns it. A
 * source's hosting is an administrator's value, or the one its connector makes certain (a SaaS
 * connector is cloud), marked as such; its residency is what an administrator types. Nothing here
 * is guessed from the data, a host name or an address. Names and counts only; never a value.
 */
import { LayoutGrid, Pencil, Plus, Trash2 } from "lucide-react";
import { type FormEvent, useEffect, useState } from "react";

import { api, ApiError } from "../api/client";
import type { Application, Hosting, InventorySystem, SourceContext } from "../api/types";
import { AccessibleDialog } from "../components/AccessibleDialog";
import { useAnnounce } from "../components/Announcer";
import { errorCopy } from "../copy/errors";
import { Button, Input, Select, Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "../ds";
import { usePoll } from "../hooks/usePoll";
import { counted } from "./inventoryParts";

const format = (n: number) => n.toLocaleString("en-US");
export const HOSTING_LABEL: Record<Hosting, string> = {
  on_prem: "On premises", cloud: "Cloud / SaaS", this_computer: "This computer",
};
export const HOSTINGS = Object.keys(HOSTING_LABEL) as Hosting[];
const TEXT_MAX = 200;
const RESIDENCY_MAX = 100;

function failure(caught: unknown): string {
  const copy = errorCopy(caught instanceof ApiError ? caught.code : "unexpected_error");
  return `${copy.title} ${copy.fix}`;
}

/** The application a source is in, with the organization and department it serves. */
export function ApplicationCell({ row }: { row: InventorySystem }) {
  if (!row.application) return <span className="cell-sub">No application</span>;
  const serves = [row.application.organization, row.application.department].filter(Boolean).join(" · ");
  return (
    <span className="cell-stack">
      <span>{row.application.name}</span>
      {serves && <span className="cell-sub">{serves}</span>}
    </span>
  );
}

/** Where a source is hosted and where its data resides; "Not set" when nobody said. */
export function HostingCell({ row }: { row: InventorySystem }) {
  return (
    <span className="cell-stack">
      {row.hosting ? <span>{HOSTING_LABEL[row.hosting]}</span> : <span className="cell-sub">Hosting not set</span>}
      {row.hosting_derived && <span className="cell-sub">From its connector</span>}
      {row.residency && <span className="cell-sub">Resides in {row.residency}</span>}
    </span>
  );
}

function TextField({ id, label, value, onChange, max, required = false, hint }: {
  id: string; label: string; value: string; onChange: (v: string) => void; max: number; required?: boolean;
  hint?: string;
}) {
  return (
    <div className="field">
      <label htmlFor={id} className="field-label">{label}{required ? "" : " (optional)"}</label>
      <Input id={id} value={value} maxLength={max} required={required} autoComplete="off"
             aria-describedby={hint ? `${id}-hint` : undefined}
             onChange={(e: { target: HTMLInputElement }) => onChange(e.target.value)} />
      {hint && <span id={`${id}-hint`} className="cell-sub">{hint}</span>}
    </div>
  );
}

/** Add or change an application: its name, the organization and department it serves, its owner. */
function ApplicationDialog({ app, onClose, onSaved }: {
  app: Application | null; onClose: () => void; onSaved: (name: string) => void;
}) {
  const [name, setName] = useState(app?.name ?? "");
  const [organization, setOrganization] = useState(app?.organization ?? "");
  const [department, setDepartment] = useState(app?.department ?? "");
  const [owner, setOwner] = useState(app?.owner ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function save(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    const body = { name: name.trim(), organization: organization.trim() || null,
                   department: department.trim() || null, owner: owner.trim() || null };
    try {
      if (app) await api.updateApplication(app.id, body);
      else await api.createApplication(body);
      onSaved(body.name);
    } catch (caught) {
      setError(failure(caught));
      setBusy(false);
    }
  }

  return (
    <AccessibleDialog open onClose={onClose} title={app ? `Edit ${app.name}` : "Add Application"}
      icon={<LayoutGrid aria-hidden="true" />}
      description="An application groups the sources that serve one business purpose, for example Payroll."
      footer={<>
        <Button variant="outline" onClick={onClose} disabled={busy}>Cancel</Button>
        <Button type="submit" form="app-form" disabled={busy || !name.trim()} aria-busy={busy}>
          {busy ? "Saving…" : app ? "Save Application" : "Add Application"}</Button>
      </>}>
      <form id="app-form" className="app-form" onSubmit={save}>
        <TextField id="app-name" label="Name" value={name} onChange={setName} max={TEXT_MAX} required />
        <TextField id="app-org" label="Organization" value={organization} onChange={setOrganization} max={TEXT_MAX}
                   hint="The company or business unit it belongs to." />
        <TextField id="app-dept" label="Department" value={department} onChange={setDepartment} max={TEXT_MAX} />
        <TextField id="app-owner" label="Owner" value={owner} onChange={setOwner} max={TEXT_MAX}
                   hint="A name, team or role to ask about it." />
        {error && <p className="inline-error" role="alert">{error}</p>}
      </form>
    </AccessibleDialog>
  );
}

function DeleteDialog({ app, onClose, onDeleted }: {
  app: Application; onClose: () => void; onDeleted: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  async function remove() {
    setBusy(true);
    setError(null);
    try {
      await api.deleteApplication(app.id);
      onDeleted();
    } catch (caught) {
      setError(failure(caught));
      setBusy(false);
    }
  }
  return (
    <AccessibleDialog open onClose={onClose} title={`Delete ${app.name}?`}
      description={app.sources > 0
        ? `Its ${counted(app.sources, "source")} ${app.sources === 1 ? "is" : "are"} left without an application. Their findings don't change.`
        : "No source is in it. Nothing else changes."}
      footer={<>
        <Button variant="outline" data-autofocus onClick={onClose} disabled={busy}>Keep Application</Button>
        <Button variant="destructive" onClick={() => void remove()} disabled={busy} aria-busy={busy}>
          {busy ? "Deleting…" : "Delete Application"}</Button>
      </>}>
      {error && <p className="inline-error" role="alert">{error}</p>}
    </AccessibleDialog>
  );
}

/** web W119: the Applications tab: each application with its sources and the confidential
 *  findings in them (the sources' own, web K15: uploads are never in an application), and the
 *  sources in none. Opening one lists its sources. An administrator adds, edits and deletes. */
export function ApplicationsTab({ systems, canEdit, onOpen, onChanged }: {
  systems: InventorySystem[]; canEdit: boolean; onOpen: (id: string) => void; onChanged: () => void;
}) {
  const announce = useAnnounce();
  const { data, error, refresh } = usePoll(api.applications, null, []);
  const [editing, setEditing] = useState<Application | "new" | null>(null);
  const [deleting, setDeleting] = useState<Application | null>(null);
  const apps = data?.applications ?? [];
  const held = (id: string | null) => systems.filter((s) => (s.application?.id ?? null) === id);
  const findings = (id: string | null) => held(id).reduce((n, s) => n + s.needs_action, 0);
  const objects = (id: string | null) => held(id).reduce((n, s) => n + s.objects, 0);
  const unassigned = systems.filter((s) => !s.application).length;

  async function changed(message: string) {
    setEditing(null);
    setDeleting(null);
    await refresh();
    onChanged();
    announce(message);
  }

  return (
    <div className="card inv-eco">
      <div className="inv-eco-head inv-eco-head--bar">
        <div>
          <h2 className="section-title">Applications</h2>
          <p className="muted section-lede">
            {counted(apps.length, "application")}. An application groups sources that serve one business purpose;
            {" "}its organization and department narrow the sources and their findings.
          </p>
        </div>
        {canEdit && <Button onClick={() => setEditing("new")}><Plus aria-hidden="true" />Add Application</Button>}
      </div>

      {error && (
        <div className="inline-error" role="alert">
          {errorCopy(error instanceof ApiError ? error.code : "unexpected_error").title}{" "}
          <Button variant="outline" size="sm" onClick={() => void refresh()}>Retry</Button>
        </div>
      )}
      {data && apps.length === 0 && (
        <div className="fd-empty">
          <p className="fd-empty-title">No applications yet</p>
          <p className="fd-empty-text">
            Add one, for example Payroll or Customer Portal, then put sources in it from each source's page.
          </p>
          {canEdit ? <Button onClick={() => setEditing("new")}><Plus aria-hidden="true" />Add Application</Button>
            : <p className="fd-empty-text">Ask an admin to add one.</p>}
        </div>
      )}
      {apps.length > 0 && (
        <div className="inv-table table-scroll">
          <Table aria-label="Applications">
            <TableHeader>
              <TableRow>
                <TableHead className="cell-first">Application</TableHead>
                <TableHead>Organization</TableHead>
                <TableHead>Department</TableHead>
                <TableHead>Owner</TableHead>
                <TableHead className="num">Data Sources</TableHead>
                <TableHead className="num">Data Objects</TableHead>
                <TableHead className="num" title="Findings in its sources' latest reads nobody has marked not sensitive">Confidential</TableHead>
                <TableHead className="cell-last">Actions</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {apps.map((a) => (
                <TableRow key={a.id}>
                  <TableCell className="cell-first">
                    <button type="button" className="inv-link" onClick={() => onOpen(a.id)}
                            aria-label={`${a.name}: open its ${counted(a.sources, "source")}`}>{a.name}</button>
                  </TableCell>
                  <TableCell data-label="Organization">{a.organization ?? <span className="cell-sub">—</span>}</TableCell>
                  <TableCell data-label="Department">{a.department ?? <span className="cell-sub">—</span>}</TableCell>
                  <TableCell data-label="Owner">{a.owner ?? <span className="cell-sub">No owner</span>}</TableCell>
                  <TableCell data-label="Data Sources" className="num">{format(a.sources)}</TableCell>
                  <TableCell data-label="Data Objects" className="num">{format(objects(a.id))}</TableCell>
                  <TableCell data-label="Confidential" className="num">{format(findings(a.id))}</TableCell>
                  <TableCell className="cell-last">
                    {canEdit && (
                      <span className="inv-actions">
                        <Button variant="outline" size="icon" aria-label={`Edit ${a.name}`} title="Edit"
                                onClick={() => setEditing(a)}><Pencil aria-hidden="true" /></Button>
                        <Button variant="outline" size="icon" aria-label={`Delete ${a.name}`} title="Delete"
                                onClick={() => setDeleting(a)}><Trash2 aria-hidden="true" /></Button>
                      </span>
                    )}
                  </TableCell>
                </TableRow>
              ))}
              <TableRow className="inv-row--muted">
                <TableCell className="cell-first">
                  <button type="button" className="inv-link" onClick={() => onOpen("none")}
                          aria-label={`No application: open its ${counted(unassigned, "source")}`}>No application</button>
                </TableCell>
                <TableCell data-label="Organization"><span className="cell-sub">—</span></TableCell>
                <TableCell data-label="Department"><span className="cell-sub">—</span></TableCell>
                <TableCell data-label="Owner"><span className="cell-sub">—</span></TableCell>
                <TableCell data-label="Data Sources" className="num">{format(unassigned)}</TableCell>
                <TableCell data-label="Data Objects" className="num">{format(objects(null))}</TableCell>
                <TableCell data-label="Confidential" className="num">{format(findings(null))}</TableCell>
                <TableCell className="cell-last" />
              </TableRow>
            </TableBody>
          </Table>
        </div>
      )}
      {editing && (
        <ApplicationDialog app={editing === "new" ? null : editing} onClose={() => setEditing(null)}
                           onSaved={(name) => void changed(editing === "new" ? `${name} added.` : `${name} saved.`)} />
      )}
      {deleting && (
        <DeleteDialog app={deleting} onClose={() => setDeleting(null)}
                      onDeleted={() => void changed(`${deleting.name} deleted.`)} />
      )}
    </div>
  );
}

/** web W119: an administrator sets a source's application, hosting and residency. */
export function ContextDialog({ system, onClose, onSaved }: {
  system: InventorySystem; onClose: () => void; onSaved: (context: SourceContext) => void;
}) {
  const [apps, setApps] = useState<Application[] | null>(null);
  const [applicationId, setApplicationId] = useState(system.application?.id ?? "");
  const [hosting, setHosting] = useState<string>(system.hosting_derived ? "" : system.hosting ?? "");
  const [residency, setResidency] = useState(system.residency ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    api.applications().then((r) => setApps(r.applications), (caught) => setError(failure(caught)));
  }, []);

  async function save(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    const body: SourceContext = { application_id: applicationId || null, hosting: (hosting || null) as Hosting | null,
                                  residency: residency.trim() || null };
    try {
      await api.setSourceContext(system.name, body);
      onSaved(body);
    } catch (caught) {
      setError(failure(caught));
      setBusy(false);
    }
  }

  const unset = system.hosting_derived && system.hosting
    ? `From its connector: ${HOSTING_LABEL[system.hosting]}` : "Not set";
  return (
    <AccessibleDialog open onClose={onClose} title={`Business context of ${system.name}`}
      icon={<LayoutGrid aria-hidden="true" />}
      description="Which application it serves, where it runs and where its data resides. Shown and exported with the source."
      footer={<>
        <Button variant="outline" onClick={onClose} disabled={busy}>Cancel</Button>
        <Button type="submit" form="ctx-form" disabled={busy || apps === null} aria-busy={busy}>
          {busy ? "Saving…" : "Save Context"}</Button>
      </>}>
      <form id="ctx-form" className="app-form" onSubmit={save}>
        <div className="field">
          <span className="field-label">Application</span>
          <Select size="lg" value={applicationId} aria-label="Application"
                  options={[{ value: "", label: "No application" },
                            ...(apps ?? []).map((a) => ({ value: a.id, label: a.name }))]}
                  onValueChange={setApplicationId} />
          {apps?.length === 0 && <span className="cell-sub">No applications yet: add them on the Applications tab.</span>}
        </div>
        <div className="field">
          <span className="field-label">Hosting</span>
          <Select size="lg" value={hosting} aria-label="Hosting"
                  options={[{ value: "", label: unset }, ...HOSTINGS.map((h) => ({ value: h, label: HOSTING_LABEL[h] }))]}
                  onValueChange={setHosting} />
        </div>
        <TextField id="ctx-residency" label="Data residency" value={residency} onChange={setResidency}
                   max={RESIDENCY_MAX} hint="Where its data is stored, for example India or EU (Frankfurt)." />
        {error && <p className="inline-error" role="alert">{error}</p>}
      </form>
    </AccessibleDialog>
  );
}
