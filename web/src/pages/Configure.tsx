/**
 * Configure Detection (Configure.dc.html) with ui design 4A, 7A, 7B, 7C:
 * packs are radio choices that replace the selection (Undo offered); any
 * change shows "<Pack> · Modified" with Reset to Pack; categories are flat
 * sections; examples come from the catalog; confidence is Strict / Balanced.
 * Saved policies (PRD C1, C8): the current choices can be saved under a name,
 * and a saved policy is a starting point like a pack (it replaces the
 * selection, with Undo). A policy also carries the style choices made on the
 * next step, when there are any.
 * Custom data types (PRD C2): a named pattern someone adds here. It appears
 * under its own category, off until switched on, and belongs to no pack.
 * web W32 (K19): detection and redaction are separate, so this page starts
 * detection; the redaction style is chosen later, in the scan's redaction job.
 * A policy's style becomes the scan's, the job's starting point.
 * web W8 (PRD C5): the chosen pack describes itself; each category is a group that opens and
 * closes (closed at first, as drawn), with its count; Custom is always there, and invites the
 * first custom type; the types can be searched and filtered (a search opens what it finds);
 * the summary bar stays in view while the list scrolls.
 * web W30 (PRD C10): ?again=1 on a finished scan: the same page starts from the scan's own
 * settings and scans the same files again (no upload); the redaction style stays the scan's.
 * web W50: a saved policy is updated in place with the current choices (and may be renamed);
 * a custom data type's pattern, label, check and description are edited in place (its name
 * stays: scans and policies know it by it).
 * web W51: a pattern is tried on sample text before it is saved; the server runs the scan's
 * own detector and answers with positions, and the page marks them in the person's own text.
 */
import { ArrowLeft, ArrowRight, ChevronDown, FlaskConical, Info, Pencil, Play, Plus, RotateCcw, Save, Search, ShieldCheck, Trash2,
         Undo2 } from "lucide-react";
import { type ChangeEvent, type FormEvent, type ReactNode, useEffect, useMemo, useRef, useState } from "react";
import { RoleBanner, useCan, useMayControl } from "../session/SessionGate";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";

import { api, ApiError } from "../api/client";
import type { Catalog, CustomType, CustomTypeEdit, NewCustomType, PatternTry, Policy } from "../api/types";
import { AccessibleDialog } from "../components/AccessibleDialog";
import { useAnnounce } from "../components/Announcer";
import { DetectionPreview } from "../components/DetectionPreview";
import { Steps } from "../components/Steps";
import { errorCopy } from "../copy/errors";
import { Badge, Button, Input, Select, Switch } from "../ds";
import { usePoll } from "../hooks/usePoll";
import { useUploadsIfAny } from "../upload-queue/UploadQueue";
import { PageHeader } from "../components/PageHeader";
import { CATEGORY_SHORT, clearSetup, loadSetup, modification, packTypes, policyFromSetup, saveSetup,
         MODE_NAMES, scanConfig, setupFromConfig, setupFromPolicy, type Setup, EVERYTHING } from "../setup";

/** The checks a custom data type's matches can be put through. */
// web W8: the Custom group's line before the first custom type exists (the catalog lists the
// category, with this line, once there is one)
const CUSTOM_DESCRIPTION = "Patterns and word lists you define.";

const CHECKS = {
  none: "No check", luhn: "Luhn check (payment cards)", verhoeff: "Verhoeff check (Aadhaar)",
  mod36: "Mod-36 check (GSTIN)",
} as const;

/** web W51: the sample text in pieces, the found ones marked. Positions are Python character
 *  offsets (code points), so the text is split by code point, not by UTF-16 unit. */
export function markedPieces(text: string, matches: PatternTry["matches"]): { text: string; found: boolean }[] {
  const chars = Array.from(text);
  const pieces: { text: string; found: boolean }[] = [];
  let at = 0;
  for (const { start, end } of matches) {
    if (start < at) continue;  // never overlapping; kept safe anyway
    if (start > at) pieces.push({ text: chars.slice(at, start).join(""), found: false });
    pieces.push({ text: chars.slice(start, end).join(""), found: true });
    at = end;
  }
  if (at < chars.length) pieces.push({ text: chars.slice(at).join(""), found: false });
  return pieces;
}

// PRD C7: confidence setting (Broad not offered)
// web W90 (the canvas's order: Strict, Balanced, Broad); gap T73: Broad offered, with what it costs
export const CONFIDENCE = [
  { id: "strict", label: "Strict", recommended: false,
    description: "Only flags findings confirmed by a checksum or a nearby label. Fewer to " +
                 "review, but some personal data may be missed." },
  { id: "balanced", label: "Balanced", recommended: true,
    description: "Flags everything the scanner finds. You'll review more." },
  { id: "broad", label: "Broad", recommended: false,
    description: "Also flags numbers that pass an identifier's checksum with no label near them, " +
                 "for review. More to review: many order or reference numbers pass by chance." },
] as const;

export function Configure() {
  const { id = "" } = useParams();
  const navigate = useNavigate();
  const catalog = usePoll(api.catalog, null);
  const scan = usePoll(() => api.getScan(id), null, [id]);
  const policies = usePoll(api.policies, null);  // optional: the page works without them
  const customTypes = usePoll(api.customTypes, null);  // optional, likewise
  const [setup, setSetup] = useState<Setup | null>(null);
  const [undo, setUndo] = useState<Setup | null>(null);
  const [starting, setStarting] = useState(false);
  const [startProblem, setStartProblem] = useState<string | null>(null);
  const announce = useAnnounce();
  // web W7: files of this scan still uploading (the person continued while they finish)
  const uploads = useUploadsIfAny();
  const uploading = uploads?.scanId === id ? uploads.inFlight : 0;
  // web W30 (PRD C10): scan the same files again with other settings
  const again = useSearchParams()[0].get("again") === "1";
  const mayControl = useMayControl();

  useEffect(() => {
    if (!catalog.data || setup) return;
    if (!again) setSetup(loadSetup(id, catalog.data));
    else if (scan.data) setSetup(setupFromConfig(catalog.data, scan.data.config));
  }, [catalog.data, id, setup, again, scan.data]);
  useEffect(() => { if (setup && !again) saveSetup(id, setup); }, [id, setup, again]);

  const error = catalog.error ?? scan.error;
  if (error) return <p role="alert" className="inline-error">{errorCopy(error.code).title}</p>;
  if (!catalog.data || !setup || !scan.data) return <p className="muted" aria-busy="true">Loading…</p>;
  const finished = ["completed", "stopped", "failed"].includes(scan.data.state);
  if (again && (!finished || scan.data.files_state !== "present")) {
    return (
      <p role="alert">{scan.data.files_state !== "present"
        ? "This scan's files were deleted, so it can't be scanned again. Upload the files in a new scan."
        : "This scan is still running. Scan it again once it has finished."}{" "}
        <Link to={`/scans/${id}`}>See the scan</Link>.</p>
    );
  }
  if (!again && scan.data.state !== "draft") {
    return (
      <p role="alert">This scan has already started. <Link to={`/scans/${id}`}>See its progress</Link>.</p>
    );
  }
  const problem = (caught: unknown) => {
    const code = caught instanceof ApiError ? caught.code : "unexpected_error";
    if (code === "named_actor_required") return "This needs your own sign-in, not a shared key.";
    const copy = errorCopy(code);
    return `${copy.title} ${copy.fix}`.trim();
  };
  const current = setup;
  async function start(catalogData: Catalog, chosen: Setup) {
    setStarting(true);
    setStartProblem(null);
    if (again) {  // web W30: the same files, these settings; the style stays the scan's
      try {
        await api.rescanWith(id, scanConfig(catalogData, chosen));
        announce("Scanning again");
        navigate(`/scans/${id}`);
      } catch (caught) {
        setStartProblem(problem(caught));
        setStarting(false);
      }
      return;
    }
    try {
      // A policy's own styles per type go with the configuration (PRD X2): how each type is
      // written when redacted, never a decision to redact it (review of PR #9).
      await api.startScan(id, scanConfig(catalogData, chosen));
      if (uploads?.scanId === id) uploads.finish();  // web W7: this upload is now a scan
      clearSetup(id);
      announce("Detection started");
      navigate(`/scans/${id}`);
    } catch (caught) {
      setStartProblem(problem(caught));
      setStarting(false);
    }
  }
  return <ConfigureForm catalog={catalog.data} setup={setup} files={scan.data.files_total} scanId={id}
                        policies={policies.data?.policies ?? []}
                        onSavePolicy={async (name) => {
                          try {
                            await api.savePolicy(policyFromSetup(name, current));
                            await policies.refresh();
                            return null;
                          } catch (caught) { return problem(caught); }
                        }}
                        onUpdatePolicy={async (policy, name) => {
                          try {
                            await api.updatePolicy(policy.id, policyFromSetup(name, current));
                            await policies.refresh();
                            return null;
                          } catch (caught) { return problem(caught); }
                        }}
                        onDeletePolicy={async (policy) => {
                          try {
                            await api.deletePolicy(policy.id);
                            await policies.refresh();
                            return null;
                          } catch (caught) { return problem(caught); }
                        }}
                        customTypes={customTypes.data?.custom_types ?? []}
                        onAddCustomType={async (body) => {
                          try {
                            const added = await api.addCustomType(body);
                            await Promise.all([catalog.refresh(), customTypes.refresh()]);
                            // Switched on for this scan: that is why it was added.
                            setSetup((now) => now && { ...now, selected: [...now.selected, added.entity] });
                            return null;
                          } catch (caught) { return problem(caught); }
                        }}
                        onUpdateCustomType={async (custom, edit) => {
                          try {
                            await api.updateCustomType(custom.id, edit);
                            await Promise.all([catalog.refresh(), customTypes.refresh()]);
                            return null;
                          } catch (caught) { return problem(caught); }
                        }}
                        onTryPattern={async (body) => {
                          try { return await api.tryPattern(body); } catch (caught) { return problem(caught); }
                        }}
                        onDeleteCustomType={async (custom) => {
                          try {
                            await api.deleteCustomType(custom.id);
                            await Promise.all([catalog.refresh(), customTypes.refresh()]);
                            setSetup((now) => now && {
                              ...now, selected: now.selected.filter((t) => t !== custom.entity) });
                            return null;
                          } catch (caught) { return problem(caught); }
                        }}
                        undo={undo} onChange={(next, previous) => { setUndo(previous ?? null); setSetup(next); }}
                        onBack={() => navigate(again ? `/scans/${id}/results` : "/scans/new")}
                        again={again ? { name: scan.data.name, allowed: mayControl(scan.data.created_by) } : undefined}
                        starting={starting} startProblem={startProblem} uploading={uploading}
                        preview={again ? undefined : (
                          <DetectionPreview scanId={id} setup={current}
                            files={(scan.data.files ?? []).filter((f) => f.size_bytes > 0)}
                            onTurnOn={(entity) => setSetup((now) => now && !now.selected.includes(entity)
                              ? { ...now, selected: [...now.selected, entity] } : now)}
                            onMode={(mode) => setSetup((now) => now && { ...now, mode })} />
                        )}
                        onContinue={() => {
                          if (again) { void start(catalog.data!, current); return; }
                          // web W86: the canvas's Continue: the choices are kept (saveSetup), the
                          // style comes next, and Start Scan sends them all
                          saveSetup(id, current);
                          navigate(`/scans/${id}/style`);
                        }} />;
}

export function ConfigureForm({ catalog, setup, files, undo, onChange, onBack, onContinue,
                                starting = false, startProblem = null, uploading = 0,
                                policies = [], onSavePolicy, onUpdatePolicy, onDeletePolicy,
                                customTypes = [], onAddCustomType, onUpdateCustomType, onTryPattern, preview,
                                onDeleteCustomType, scanId, again }: {
  catalog: Catalog; setup: Setup; files: number; undo: Setup | null; scanId?: string;
  /** web W30: scanning a finished scan again; allowed: its owner or an admin (K18) */
  again?: { name: string; allowed: boolean };
  onChange: (next: Setup, undoTo?: Setup) => void; onBack: () => void; onContinue: () => void;
  starting?: boolean; startProblem?: string | null;
  /** web W7: files still uploading; detection starts once they have. */
  uploading?: number;
  /** gap T74: the Detection Preview, before the footer (new scans only) */
  preview?: ReactNode;
  policies?: Policy[];
  /** Both return a problem to show, or null when done. */
  onSavePolicy?: (name: string) => Promise<string | null>;
  onDeletePolicy?: (policy: Policy) => Promise<string | null>;
  /** web W50: replace what the policy holds with the current choices, under this name. */
  onUpdatePolicy?: (policy: Policy, name: string) => Promise<string | null>;
  customTypes?: CustomType[];
  onAddCustomType?: (body: NewCustomType) => Promise<string | null>;
  onUpdateCustomType?: (custom: CustomType, edit: CustomTypeEdit) => Promise<string | null>;
  /** web W51: the matches in sample text, or a problem to show. */
  onTryPattern?: (body: Omit<CustomTypeEdit, "description"> & { text: string }) => Promise<PatternTry | string>;
  onDeleteCustomType?: (custom: CustomType) => Promise<string | null>;
}) {
  const announce = useAnnounce();
  const canAdmin = useCan()("admin");
  const [saving, setSaving] = useState(false);
  const [deleting, setDeleting] = useState<Policy | null>(null);
  const [adding, setAdding] = useState(false);
  const [updating, setUpdating] = useState<Policy | null>(null);  // web W50
  const [editing, setEditing] = useState<CustomType | null>(null);  // web W50
  const [tried, setTried] = useState<{ text: string; result: PatternTry } | null>(null);  // web W51
  const [trying, setTrying] = useState(false);
  const customForm = useRef<HTMLFormElement>(null);
  const [check, setCheck] = useState<NewCustomType["validator"]>("none");
  const [removing, setRemoving] = useState<CustomType | null>(null);
  const [dialogProblem, setDialogProblem] = useState<string | null>(null);
  // web W8: open groups, the search and the On / Off filter
  const [open, setOpen] = useState<Set<string>>(() => new Set());
  const [query, setQuery] = useState("");
  const [show, setShow] = useState<"all" | "on" | "off">("all");
  const closeDialogs = () => {
    setSaving(false); setDeleting(null); setAdding(false); setRemoving(null); setDialogProblem(null);
    setUpdating(null); setEditing(null); setTried(null);
  };
  const field = (form: HTMLFormElement, name: string) =>
    (form.elements.namedItem(name) as HTMLInputElement | HTMLTextAreaElement).value.trim();

  async function addCustomType(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const [name, pattern, label] = [field(form, "custom-name"), field(form, "custom-pattern"), field(form, "custom-label")];
    if (!name || !pattern) { setDialogProblem(editing ? "Give it a pattern." : "Give it a name and a pattern."); return; }
    const edit = { description: field(form, "custom-description"), pattern, label_regex: label || null,
                   validator: check };
    if (editing) {  // web W50
      const failed = await onUpdateCustomType!(editing, edit);
      if (failed) { setDialogProblem(failed); return; }
      closeDialogs();
      setCheck("none");
      announce(`Custom data type ${editing.name} saved`);
      return;
    }
    const failed = await onAddCustomType!({ name, ...edit });
    if (failed) { setDialogProblem(failed); return; }
    closeDialogs();
    setCheck("none");
    setOpen((current) => new Set(current).add("custom"));  // web W8: show where it went
    announce(`Custom data type ${name} added and switched on`);
  }
  // web W51: try the pattern as it is in the form, on the sample text
  async function tryPattern() {
    const form = customForm.current!;
    const [pattern, label, text] = [field(form, "custom-pattern"), field(form, "custom-label"),
                                    (form.elements.namedItem("custom-sample") as HTMLTextAreaElement).value];
    if (!pattern || !text.trim()) { setTried(null); setDialogProblem("Give it a pattern and some sample text to try."); return; }
    setTrying(true);
    const result = await onTryPattern!({ pattern, label_regex: label || null, validator: check, text });
    setTrying(false);
    if (typeof result === "string") { setTried(null); setDialogProblem(result); return; }
    setDialogProblem(null);
    setTried({ text, result });
    const n = result.matches.length;
    announce(n === 0 ? "No match in the sample" : `${n}${result.more ? "+" : ""} ${n === 1 ? "match" : "matches"} in the sample`);
  }
  async function updatePolicy(event: FormEvent<HTMLFormElement>) {  // web W50
    event.preventDefault();
    const name = field(event.currentTarget, "update-name");
    if (!name) { setDialogProblem("Give the policy a name."); return; }
    const failed = await onUpdatePolicy!(updating!, name);
    if (failed) { setDialogProblem(failed); return; }
    closeDialogs();
    announce(`Policy ${name} updated`);
  }
  const openCustom = (custom: CustomType | null) => {
    setDialogProblem(null); setTried(null);
    setCheck(custom?.validator ?? "none");
    if (custom) setEditing(custom); else setAdding(true);
  };
  async function deleteCustomType(custom: CustomType) {
    const failed = await onDeleteCustomType!(custom);
    if (failed) { setDialogProblem(failed); return; }
    closeDialogs();
    announce(`Custom data type ${custom.name} deleted`);
  }

  async function savePolicy(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const name = ((event.currentTarget.elements.namedItem("policy-name") as HTMLInputElement).value).trim();
    if (!name) { setDialogProblem("Give the policy a name."); return; }
    const failed = await onSavePolicy!(name);
    if (failed) { setDialogProblem(failed); return; }
    closeDialogs();
    announce(`Policy ${name} saved`);
  }
  async function deletePolicy(policy: Policy) {
    const failed = await onDeletePolicy!(policy);
    if (failed) { setDialogProblem(failed); return; }
    closeDialogs();
    announce(`Policy ${policy.name} deleted`);
  }

  const chosen = useMemo(() => new Set(setup.selected), [setup.selected]);
  const { off, on } = modification(catalog, setup);
  const modified = off + on > 0;
  const packLabel = catalog.packs.find((p) => p.id === setup.pack)?.label ?? setup.pack;
  // web W8: Custom is always a group, even before the first custom type
  const categories = catalog.categories.some((c) => c.id === "custom") ? catalog.categories
    : [...catalog.categories, { id: "custom", name: "Custom", description: CUSTOM_DESCRIPTION }];
  const groups = categories.map((c) => ({
    ...c, short: CATEGORY_SHORT[c.id] ?? c.name,
    types: catalog.data_types.filter((t) => t.category === c.id),
  })).filter((g) => g.types.length > 0 || g.id === "custom");
  // PRD C5: search by name, description or label; filter by on or off
  const needle = query.trim().toLowerCase();
  const filtering = needle !== "" || show !== "all";
  const matches = (t: Catalog["data_types"][number]) =>
    (!needle || `${t.name} ${t.description} ${t.label}`.toLowerCase().includes(needle))
    && (show === "all" || (show === "on") === chosen.has(t.id));
  const shown = groups.map((g) => ({ ...g, shown: g.types.filter(matches) }))
    .filter((g) => !filtering || g.shown.length > 0);
  const found = shown.reduce((n, g) => n + g.shown.length, 0);
  const isOpen = (id: string) => filtering || open.has(id);
  const flip = (id: string) => setOpen((current) => {
    const next = new Set(current);
    if (next.has(id)) next.delete(id); else next.add(id);
    return next;
  });
  const pack = catalog.packs.find((p) => p.id === setup.pack);

  const set = (patch: Partial<Setup>) => onChange({ ...setup, ...patch });
  const toggle = (ids: string[], value: boolean) => {
    const next = new Set(chosen);
    for (const t of ids) { if (value) next.add(t); else next.delete(t); }
    set({ selected: catalog.data_types.map((t) => t.id).filter((t) => next.has(t)) });
  };
  // web W90: the canvas's line once a saved policy is the starting point
  const [fromPolicy, setFromPolicy] = useState<string | null>(null);
  const pickPack = (pack: string) => {
    if (pack === setup.pack && !modified) return;
    // Choosing a pack replaces the whole selection (7C); offer Undo if that
    // threw away changes.
    onChange({ ...setup, pack, selected: packTypes(catalog, pack) }, modified ? setup : undefined);
    setFromPolicy(null);
  };

  // Like a pack, a policy replaces the whole selection; Undo brings it back.
  const applyPolicy = (policy: Policy) => {
    onChange(setupFromPolicy(catalog, policy), setup);
    setFromPolicy(policy.name);
    announce(`Policy ${policy.name} applied`);
  };

  // PRD C4: summary line
  const summary = `${chosen.size} of ${catalog.data_types.length} data types on`;
  const startButton = (
    again ? (
      <Button variant="default" size="xl" disabled={chosen.size === 0 || starting || uploading > 0 || !again.allowed}
              onClick={onContinue}>
        <Play aria-hidden="true" />{starting ? "Starting…" : "Scan Again"}
      </Button>
    ) : (
      <Button variant="default" size="xl" disabled={chosen.size === 0} onClick={onContinue}>
        Continue<ArrowRight aria-hidden="true" />
      </Button>
    )
  );
  return (
    <>
      <PageHeader title={again ? "Scan Again" : "Configure Detection"}
        crumbs={<nav aria-label="Breadcrumb" className="breadcrumb">
          <Link to="/scans">Scans</Link><span aria-hidden="true"> / </span>
          {again ? <><Link to={`/scans/${scanId}/results`}>{again.name}</Link><span aria-hidden="true"> / </span>Scan Again</>
                 : "New Scan"}
        </nav>}
        meta={again
          ? <>The same {files} {files === 1 ? "file" : "files"}; nothing is uploaded again. The new findings replace these
              results, and a decision carries over where the same finding is found again. The redaction style stays as it is.</>
          : <>Choose what sensitive data to look for in your {files} {files === 1 ? "file" : "files"}.</>}
        actions={again ? startButton : (
          // web W106 (canvas 02): Back beside Continue in the header too
          <div className="header-actions">
            <Button variant="outline" size="xl" onClick={onBack}>Back</Button>
            {startButton}
          </div>
        )}>
        {again && !again.allowed && (
          <p className="muted" style={{ margin: 0 }}>Only the person who started this scan, or an administrator, can scan it again.</p>
        )}
      </PageHeader>

      {!again && <Steps current={2} scanId={scanId} />}

      {/* web W72 (the canvas's 02 Configure Detection): the starting point is a card on the page,
          a pack or a saved policy; nothing is folded away (supersedes web W53's Advanced). */}
      <section aria-labelledby="start-title" className="card section-pad">
        <div className="section-head">
          <h2 id="start-title" className="section-title">Choose a Starting Point</h2>
          <p className="muted section-lede">Pick a regulation pack or one of your saved policies. You can fine-tune
            every data type below.</p>
        </div>
        {/* web W90 (the canvas): a Regulation pack dropdown, "or", a Saved policy dropdown. Choosing
            the pack already chosen does nothing here: Reset to Pack, below, throws a change away. */}
        <div className="cf-start">
          <label className="cf-start-field"><span className="field-label">Regulation pack</span>
            <Select size="lg" aria-label="Regulation pack" value={setup.pack}
                    options={catalog.packs.map((p) => ({ value: p.id, label: `${p.label} (${p.data_type_ids.length} types)` }))}
                    onValueChange={(v: string) => pickPack(v)} /></label>
          {policies.length > 0 && (
            <>
              <span className="cf-or-word">or</span>
              <label className="cf-start-field"><span className="field-label">Saved policy</span>
                <Select size="lg" aria-label="Saved policy" value={policies.find((p) => p.name === fromPolicy)?.id ?? "none"}
                        options={[{ value: "none", label: "Choose a saved policy" },
                                  ...policies.map((p) => ({ value: p.id, label: `${p.name} (${p.data_types.length} types)` }))]}
                        onValueChange={(v: string) => { const p = policies.find((x) => x.id === v); if (p) applyPolicy(p); }} /></label>
            </>
          )}
        </div>
        {policies.length > 0 && (
          <>
            <h3 id="policies-title" className="field-label cf-or">Or start from a saved policy</h3>
            <ul className="policy-list" aria-labelledby="policies-title">
              {policies.map((p) => (
                <li key={p.id}>
                  <button type="button" className="pack policy-apply" onClick={() => applyPolicy(p)}
                          aria-label={`Use policy ${p.name}`}>
                    <span className="pack-name">{p.name}</span>
                    <span className="pack-count">{p.data_types.length} types ·{" "}
                      {MODE_NAMES[p.mode ?? "balanced"]} ·{" "}
                      {p.updated_by ? `updated by ${p.updated_by}` : `saved by ${p.created_by}`}</span>
                  </button>
                  {onUpdatePolicy && (
                    <button type="button" className="policy-delete policy-edit" aria-label={`Update policy ${p.name}`}
                            title="Update with the current choices" disabled={!canAdmin || chosen.size === 0}
                            onClick={() => { setDialogProblem(null); setUpdating(p); }}>
                      <Pencil aria-hidden="true" />
                    </button>
                  )}
                  {onDeletePolicy && (
                    <button type="button" className="policy-delete" aria-label={`Delete policy ${p.name}`}
                            disabled={!canAdmin} onClick={() => { setDialogProblem(null); setDeleting(p); }}>
                      <Trash2 aria-hidden="true" />
                    </button>
                  )}
                </li>
              ))}
            </ul>
          </>
        )}
        <div className="pack-desc">
          <ShieldCheck aria-hidden="true" />
          <span>{fromPolicy
            ? <><strong>{fromPolicy}</strong> · Your saved policy. Its data types are switched on below; change any of them for this scan only.</>
            : pack?.description
            ? <><strong>{pack.label}</strong> · {pack.description} Its data types are switched on below; you can change any of them.</>
            : <><strong>{packLabel}</strong> · its data types are switched on below; you can change any of them.</>}
            {modified && " Choosing a pack replaces your current selection."}</span>
          <span className="cf-undo">
            {undo && (
              <Button variant="outline" className="h44" onClick={() => onChange(undo)}>
                <Undo2 aria-hidden="true" />Undo
              </Button>
            )}
            {modified && (
              <Button variant="outline" className="h44" onClick={() => pickPack(setup.pack)}>
                <RotateCcw aria-hidden="true" />Reset to Pack
              </Button>
            )}
          </span>
        </div>
        <p className="muted notice"><Info aria-hidden="true" />{catalog.notice}</p>
      </section>

      <RoleBanner need="admin" what="Saving, changing or deleting a policy or a custom data type" />
      {/* web W72: the canvas's Detection Summary, sticky: what is looked for, and how sure */}
      <div className="card cf-summary status-row--sticky">
        <div role="status" aria-live="polite" className="cf-summary-text">
          {chosen.size === 0 ? <strong>No data types selected. Turn on at least one to continue.</strong> : <strong>Looking for {chosen.size} {chosen.size === 1 ? "data type" : "data types"}
            {groups.some((g) => g.types.some((t) => chosen.has(t.id))) && ": "}
            {groups.map((g) => ({ g, n: g.types.filter((t) => chosen.has(t.id)).length })).filter(({ n }) => n > 0)
              .map(({ g, n }) => `${g.short} ${n}`).join(", ")}</strong>}
          <span className="muted">{setup.pack === EVERYTHING && !modified ? "Every built-in data type" : `${packLabel}${modified ? " · Modified" : ""}`}
            {" "}· {summary}</span>
          <span className="chips">
            {groups.map((g) => {
              const count = g.types.filter((t) => chosen.has(t.id)).length;
              return count > 0 && (
                <span key={g.id} className={`cchip cchip--${g.id}`}><span className="cchip-dot" aria-hidden="true" />{g.name} · {count}</span>
              );
            })}
          </span>
        </div>
        <div className="cf-conf">
          <span className="field-label" id="conf-title">How sure should a match be?</span>
          <div role="radiogroup" aria-labelledby="conf-title" className="seg">
            {CONFIDENCE.map((c) => (
              <label key={c.id}>
                <input type="radio" name="confidence" className="sr-only" value={c.id}
                       checked={setup.mode === c.id} onChange={() => set({ mode: c.id })} />
                {c.label}
              </label>
            ))}
          </div>
          <p className="muted cf-hint" id="conf-hint">
            {/* web W106 (canvas 02): "Recommended." leads the recommended level's hint, not its label */}
            {CONFIDENCE.find((c) => c.id === setup.mode)!.recommended ? "Recommended. " : ""}
            {CONFIDENCE.find((c) => c.id === setup.mode)!.description}</p>
        </div>
      </div>

      <section aria-labelledby="types-title" className="cf-types">
        <div className="card section-pad-x cf-types-head types-head">
          <h2 id="types-title" className="section-title">Data Types</h2>
          {/* PRD C5: search and filter the data type list */}
          <div className="types-tools">
            <label className="search-box">
              <Search aria-hidden="true" />
              <Input type="search" placeholder="Search data types" aria-label="Search data types"
                     value={query} autoComplete="off"
                     onChange={(e: ChangeEvent<HTMLInputElement>) => setQuery(e.target.value)} />
            </label>
            <div role="radiogroup" aria-label="Show" className="seg">
              {(["all", "on", "off"] as const).map((value) => (
                <label key={value}>
                  <input type="radio" name="types-show" className="sr-only" value={value}
                         checked={show === value} onChange={() => setShow(value)} />
                  <span>{value === "all" ? "All" : value === "on" ? "On" : "Off"}</span>
                </label>
              ))}
            </div>
          </div>
        </div>
        {filtering && (
          <p className="muted" role="status" style={{ margin: 0, fontSize: 13 }}>
            {found === 0 ? "No data types match. Clear the search or show All."
              : `${found} ${found === 1 ? "data type matches" : "data types match"}.`}
          </p>
        )}
        {shown.map((g) => {
          const ids = g.types.map((t) => t.id);
          const count = ids.filter((t) => chosen.has(t)).length;
          const expanded = isOpen(g.id) && g.types.length > 0;
          return (
            <section key={g.id} aria-labelledby={`grp-${g.id}`} className="card cat cf-cat">
              <div className="cat-head">
                <span className={`cchip cchip--${g.id} cf-code`} aria-hidden="true">{g.short}</span>
                <div style={{ flex: "1 1 220px", minWidth: 0, display: "flex", flexDirection: "column", gap: 2 }}>
                  <h3 id={`grp-${g.id}`} className="cat-title">{g.name} <span className="sr-only">({g.short})</span></h3>
                  {g.description && <span className="muted" style={{ fontSize: 12 }}>{g.description}</span>}
                </div>
                <Badge variant={count ? "accent" : "secondary"}>{ids.length ? `${count} of ${ids.length} on` : "None yet"}</Badge>
                {ids.length > 0 && (
                  <label className="all-switch">
                    <span className="muted">All</span>
                    <Switch checked={count === ids.length} onCheckedChange={(v: boolean) => toggle(ids, v)}
                            aria-label={`Turn on all ${g.name} data types`} />
                  </label>
                )}
                {ids.length > 0 && !filtering && (
                  <Button variant="ghost" size="icon" className="h44 cat-toggle" aria-expanded={expanded}
                          aria-controls={`types-${g.id}`}
                          aria-label={`${expanded ? "Hide" : "Show"} ${g.name} data types`}
                          onClick={() => flip(g.id)}>
                    <ChevronDown aria-hidden="true" />
                  </Button>
                )}
              </div>
              {expanded && (
                <div id={`types-${g.id}`} className="trows">
                  {g.shown.map((t) => (
                    <div key={t.id} className="trow">
                      <Switch checked={chosen.has(t.id)} onCheckedChange={(v: boolean) => toggle([t.id], v)}
                              aria-label={t.name} />
                      <span className="trow-text">
                        <span className="trow-name">{t.name}</span>
                        <span className="muted">{t.description}</span>
                        <span className="muted trow-ex">Example <span className="ex cf-ex">{t.masked_example}</span></span>
                      </span>
                    </div>
                  ))}
                </div>
              )}
              {g.id === "custom" && ids.length === 0 && (
                <div className="cat-empty">
                  <span className="muted">You haven't added any custom data types yet: a pattern your
                    organisation treats as sensitive, such as an employee code.</span>
                  {onAddCustomType && (
                    <Button variant="outline" className="h44" disabled={!canAdmin} onClick={() => openCustom(null)}>
                      <Plus aria-hidden="true" />Add Custom Data Type
                    </Button>
                  )}
                </div>
              )}
            </section>
          );
        })}
      </section>

      {onAddCustomType && (
        <section aria-labelledby="custom-title" className="card section-pad">
          <div className="section-head">
            <h2 id="custom-title" className="section-title">Custom Data Types</h2>
            <p className="muted section-lede">Look for something of your own, such as an employee code,
              by its pattern. A custom type is switched on like any other, under Custom above.</p>
          </div>
          {customTypes.length > 0 && (
            <ul className="custom-list" aria-labelledby="custom-title">
              {customTypes.map((c) => (
                <li key={c.id}>
                  <span className="sw sw-custom" aria-hidden="true" />
                  <span className="custom-text">
                    <strong>{c.name}</strong>
                    <span className="muted">Pattern: <span className="ex">{c.pattern}</span>
                      {c.label_regex && <> · after: <span className="ex">{c.label_regex}</span></>}
                      {c.validator !== "none" && ` · ${CHECKS[c.validator]}`} ·{" "}
                      {c.updated_by ? `changed by ${c.updated_by}` : `added by ${c.created_by}`}</span>
                  </span>
                  {onUpdateCustomType && (
                    <button type="button" className="policy-delete policy-edit" style={{ minHeight: 44 }}
                            aria-label={`Edit custom data type ${c.name}`}
                            disabled={!canAdmin} onClick={() => openCustom(c)}>
                      <Pencil aria-hidden="true" />
                    </button>
                  )}
                  {onDeleteCustomType && (
                    <button type="button" className="policy-delete" style={{ minHeight: 44 }}
                            aria-label={`Delete custom data type ${c.name}`}
                            disabled={!canAdmin} onClick={() => { setDialogProblem(null); setRemoving(c); }}>
                      <Trash2 aria-hidden="true" />
                    </button>
                  )}
                </li>
              ))}
            </ul>
          )}
          {/* web W72: with none yet, the button sits in the Custom category, as the canvas has it */}
          {catalog.data_types.some((t) => t.category === "custom") && (
            <div>
              <Button variant="outline" className="h44" disabled={!canAdmin}
                      onClick={() => openCustom(null)}>
                <Plus aria-hidden="true" />Add Custom Data Type
              </Button>
            </div>
          )}
        </section>
      )}


      <AccessibleDialog open={saving} onClose={closeDialogs} title="Save as policy"
        description={`Saves the ${chosen.size} data types that are on, the confidence level and the redaction style, so a later scan can start from them.`}
        footer={<>
          <Button variant="outline" onClick={closeDialogs}>Cancel</Button>
          <Button variant="default" type="submit" form="policy-form">Save Policy</Button>
        </>}>
        <form id="policy-form" onSubmit={(event) => void savePolicy(event)}
              style={{ display: "flex", flexDirection: "column", gap: 6 }}>
          <label htmlFor="policy-name" style={{ fontWeight: 500 }}>Policy name</label>
          <Input id="policy-name" name="policy-name" maxLength={100} data-autofocus autoComplete="off"
                 aria-describedby={dialogProblem ? "policy-problem" : undefined} />
          {dialogProblem && <p id="policy-problem" role="alert" className="inline-error" style={{ margin: 0 }}>{dialogProblem}</p>}
        </form>
      </AccessibleDialog>
      <AccessibleDialog open={adding || editing !== null} onClose={closeDialogs}
        title={editing ? `Edit ${editing.name}` : "Add a custom data type"}
        description={editing
          ? "Scans that already started keep the pattern they started with; the next scan that switches it on uses this one."
          : "It is found by its pattern, a regular expression. A pattern that takes too long on a file fails that file with a clear reason; it never hangs the scan."}
        footer={<>
          <Button variant="outline" onClick={closeDialogs}>Cancel</Button>
          <Button variant="default" type="submit" form="custom-form">{editing ? "Save Changes" : "Add Data Type"}</Button>
        </>}>
        <form id="custom-form" ref={customForm} key={editing?.id ?? "new"} className="custom-form"
              onSubmit={(event) => void addCustomType(event)}>
          <label>Name {editing && <span className="hint">Can't change: scans and policies know the type by its name.</span>}
            <Input name="custom-name" maxLength={60} data-autofocus={editing ? undefined : true} autoComplete="off"
                   defaultValue={editing?.name} readOnly={editing !== null} /></label>
          <label>What it is <span className="hint">Optional. Shown under the name.</span>
            <Input name="custom-description" maxLength={200} autoComplete="off" defaultValue={editing?.description} /></label>
          <label>Pattern <span className="hint">A regular expression, for example EMP-\d{"{6}"}</span>
            <Input name="custom-pattern" maxLength={500} autoComplete="off" spellCheck={false}
                   data-autofocus={editing ? true : undefined} defaultValue={editing?.pattern}
                   style={{ fontFamily: "var(--font-mono, monospace)" }} /></label>
          <label>Only after these words <span className="hint">Optional. A regular expression for a
            label that must come just before the value, for example employee\s+code</span>
            <Input name="custom-label" maxLength={200} autoComplete="off" spellCheck={false}
                   defaultValue={editing?.label_regex ?? undefined}
                   style={{ fontFamily: "var(--font-mono, monospace)" }} /></label>
          <label>Check
            <Select className="h44" size="lg" aria-label="Check" value={check}
                    onValueChange={(v: string) => setCheck(v as NewCustomType["validator"])}
                    options={Object.entries(CHECKS).map(([value, label]) => ({ value, label }))} /></label>
          {onTryPattern && (
            <div className="custom-try">
              <label>Try it <span className="hint">Optional. Type or paste made-up sample text; it is checked the
                way a scan would and is not saved.</span>
                <textarea name="custom-sample" className="custom-sample" rows={3} maxLength={5000}
                          spellCheck={false} /></label>
              <div>
                <Button type="button" variant="outline" disabled={trying} onClick={() => void tryPattern()}>
                  <FlaskConical aria-hidden="true" />{trying ? "Trying…" : "Try Pattern"}</Button>
              </div>
              {tried && (
                <div className="custom-tried" role="status">
                  <strong>{tried.result.matches.length === 0 ? "No match in the sample."
                    : `${tried.result.matches.length}${tried.result.more ? "+" : ""} ${tried.result.matches.length === 1 ? "match" : "matches"} in the sample:`}</strong>
                  {tried.result.matches.length > 0 && (
                    <p className="custom-marked">{markedPieces(tried.text, tried.result.matches).map((piece, index) =>
                      piece.found ? <mark key={index}>{piece.text}</mark> : <span key={index}>{piece.text}</span>)}</p>
                  )}
                </div>
              )}
            </div>
          )}
          {dialogProblem && <p role="alert" className="inline-error" style={{ margin: 0 }}>{dialogProblem}</p>}
        </form>
      </AccessibleDialog>
      <AccessibleDialog open={updating !== null} onClose={closeDialogs} title="Update this policy?"
        description={`Replaces what "${updating?.name ?? ""}" holds with the ${chosen.size} ${chosen.size === 1 ? "data type that is" : "data types that are"} on now, the confidence level and the redaction style. Scans that started from it keep their own settings.`}
        footer={<>
          <Button variant="outline" onClick={closeDialogs}>Cancel</Button>
          <Button variant="default" type="submit" form="update-form">Update Policy</Button>
        </>}>
        <form id="update-form" key={updating?.id ?? "none"} onSubmit={(event) => void updatePolicy(event)}
              style={{ display: "flex", flexDirection: "column", gap: 6 }}>
          <label htmlFor="update-name" style={{ fontWeight: 500 }}>Policy name</label>
          <Input id="update-name" name="update-name" maxLength={100} data-autofocus autoComplete="off"
                 defaultValue={updating?.name} />
          {dialogProblem && <p role="alert" className="inline-error" style={{ margin: 0 }}>{dialogProblem}</p>}
        </form>
      </AccessibleDialog>
      <AccessibleDialog open={removing !== null} onClose={closeDialogs} title="Delete this custom data type?"
        description={`Delete "${removing?.name ?? ""}"? Scans that already started keep looking for it. New scans can't switch it on. This can't be undone.`}
        footer={<>
          <Button variant="outline" data-autofocus onClick={closeDialogs}>Keep It</Button>
          <Button variant="destructive" onClick={() => void deleteCustomType(removing!)}>Delete Data Type</Button>
        </>}>
        {dialogProblem && <p role="alert" className="inline-error" style={{ margin: 0 }}>{dialogProblem}</p>}
      </AccessibleDialog>
      <AccessibleDialog open={deleting !== null} onClose={closeDialogs} title="Delete this policy?"
        description={`Delete the policy "${deleting?.name ?? ""}"? Scans that started from it keep their own settings. This can't be undone.`}
        footer={<>
          <Button variant="outline" data-autofocus onClick={closeDialogs}>Keep Policy</Button>
          <Button variant="destructive" onClick={() => void deletePolicy(deleting!)}>Delete Policy</Button>
        </>}>
        {dialogProblem && <p role="alert" className="inline-error" style={{ margin: 0 }}>{dialogProblem}</p>}
      </AccessibleDialog>

      {preview}

      <div className="card footer-bar">
        <Button variant="ghost" size="xl" onClick={onBack}><ArrowLeft aria-hidden="true" />{again ? "Back to Results" : "Back to Upload"}</Button>
        {onSavePolicy && chosen.size > 0 && (
          <span className="muted cf-save-note">Save these choices as a policy to reuse them on your next scan.</span>
        )}
        <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: 12 }}>
          {onSavePolicy && chosen.size > 0 && (
            <Button variant="outline" size="xl" disabled={!canAdmin}
                    onClick={() => { setDialogProblem(null); setSaving(true); }}>
              <Save aria-hidden="true" />Save as Policy
            </Button>
          )}
          {chosen.size === 0 && <span className="inline-error" role="alert">Turn on at least one data type.</span>}
          {startProblem && <span role="alert" className="inline-error">{startProblem}</span>}
          {uploading > 0 && again && (
            <span className="muted" role="status">
              {uploading === 1 ? "1 file is" : `${uploading.toLocaleString()} files are`} still uploading.
              Detection can start once {uploading === 1 ? "it has" : "they have"}.
            </span>
          )}
          {startButton}
        </div>
      </div>
    </>
  );
}
