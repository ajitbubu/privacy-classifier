/**
 * web W24 (decided 2026-11-22): add a source with its credentials, test the connection, and
 * save it, without a job file. The form is the server's (GET /v1/source-forms), so its fields
 * and checks come from one place.
 *
 * - Credentials are write-only: typed here, sent once, never shown again. Editing a source
 *   leaves them blank; blank keeps the saved ones.
 * - Changing where a source connects (a field marked bound: host, port, user, TLS...) needs
 *   the credentials again; the server refuses otherwise, and the form says so up front.
 * - An SFTP server's host key is shown by Test Connection, with its fingerprint, and pinned
 *   only when the admin trusts it.
 * - Test results are counts and fixed codes; nothing the server holds is shown.
 *
 * web W42: laid out as the catalog's configuration panel: the connector's icon and category,
 * Connection Details, the access it needs with its setup requirements, then the fields.
 *
 * web W43a: organised around how the connector signs in. A chooser when it has more than one
 * way (SSH key or password; an access key or the server's role), the method's box with its
 * setup requirements, and that method's fields and secrets directly under it; then where to
 * connect; then What to Scan, closed. Options are shown in words.
 *
 * web W43b: when the server allows it, each secret is typed or named: an environment variable
 * (with the server's prefix) or a file in its secrets folder. A name is kept with the source and
 * read on the server when the source is tested or run; it needs no source key.
 *
 * web W43c: a method a person signs in with (Salesforce's web server flow) shows the callback
 * URL to register and the scopes asked for, and Sign In opens the provider's page in a window
 * of its own; the panel asks the server how it ended. Test and Save then send "grant:<state>",
 * which the server swaps for the refresh token: the token never reaches the browser.
 */
import { CheckCircle2, ChevronLeft, Copy, KeyRound, LogIn, Lock, ShieldAlert } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { api, ApiError } from "../api/client";
import type {
  SavedSource, SecretRefLimits, SourceAuthMethod, SourceForm, SourceFormField, SourceTestResult,
} from "../api/types";
import type { Connector } from "./Sources";
import { ADD_STEPS, slug } from "./Sources";
import { baseName, FolderPicker } from "./FolderPicker";
import { AccessibleDialog } from "../components/AccessibleDialog";
import { useAnnounce } from "../components/Announcer";
import { ScheduleEditor, scheduleBody, type ScheduleValue, scheduleValueOf } from "../components/ScheduleEditor";
import { connectionCopy, errorCopy } from "../copy/errors";
import { Button, Checkbox, Input, Select } from "../ds";
import { formatDateTime } from "../format";

type Values = Record<string, string | boolean>;
/** web W43c: who a person signs in with, by the method's provider. */
const PROVIDER_NAMES: Record<string, string> = { salesforce: "Salesforce", microsoft: "Microsoft", google: "Google",
                                                 outreach: "Outreach" };  // gap T98
/** web W43b: a secret named, not typed: "env:NAME" or "file:NAME". */
export type Refs = Record<string, { scheme: "env" | "file"; name: string }>;
const SOURCE_NAME = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$/;  // the API's (a job name)
const HIDDEN = new Set(["host_key",  // SFTP: pinned by trusting the key Test Connection shows
                        "redirect_uri"]);  // gap T98: Outreach's callback URL, always this page's (below)
/** Can be left empty: not required, and nothing filled in for it. */
const optional = (field: SourceFormField) =>
  !field.required && (field.default === null || field.default === "" ||
                      (Array.isArray(field.default) && field.default.length === 0));
const codeOf = (caught: unknown) => (caught instanceof ApiError ? caught.code : "unexpected_error");

function initial(field: SourceFormField, stored: unknown): string | boolean {
  const value = stored === undefined ? field.default : stored;
  if (field.type === "bool") return Boolean(value);
  if (field.type === "list") return Array.isArray(value) ? value.join(", ") : "";
  return value === null || value === undefined ? "" : String(value);
}

/** web W43a: the method a source signs in with: the one it was saved with; for a source saved
 *  before methods, the one its settings imply (as the server infers it), or the one that needs
 *  no secret when none was saved; else the connector's first. */
export function initialMethod(form: SourceForm, existing?: SavedSource): SourceAuthMethod {
  const { methods } = form;
  const saved = methods.find((m) => m.id === existing?.settings.auth_method);
  if (saved) return saved;
  if (existing) {
    const shared = methods.slice(1).reduce(
      (common, m) => new Set([...common].filter((f) => m.fields.includes(f))), new Set(methods[0].fields));
    const implied = methods.find((m) => {
      const own = m.fields.filter((f) => !shared.has(f));
      return own.length > 0 && own.every((f) => existing.settings[f] !== null && existing.settings[f] !== undefined
                                                 && existing.settings[f] !== "");
    });
    if (implied) return implied;
    const none = methods.find((m) => m.credentials.length === 0);
    if (!existing.credentials.set && none) return none;
  }
  return methods[0];
}

/** The settings the API takes: lists split on commas, empty fields left to their defaults;
 *  with the sign-in method chosen (web W43a). */
export function toSettings(form: SourceForm, values: Values, method?: string,
                           refs?: Record<string, string>): Record<string, unknown> {
  const out: Record<string, unknown> = method ? { auth_method: method } : {};
  if (refs && Object.keys(refs).length) out.secret_refs = refs;
  for (const field of form.fields) {
    const raw = values[field.name];
    if (field.type === "bool") { out[field.name] = Boolean(raw); continue; }
    const text = String(raw ?? "").trim();
    if (text === "") {
      if (field.required) out[field.name] = "";
      else if (field.default !== undefined) out[field.name] = field.default;
      continue;
    }
    if (field.type === "list") out[field.name] = text.split(/[,\n]/).map((s) => s.trim()).filter(Boolean);
    else if (field.type === "number") out[field.name] = Number(text);
    else out[field.name] = text;
  }
  return out;
}

/** The credentials typed for the chosen method, or null when none were (editing: keep the
 *  saved ones). */
export function toCredentials(form: SourceForm, values: Values, method?: SourceAuthMethod,
                              named: Set<string> = new Set()): Record<string, string> | null {
  const out: Record<string, string> = {};
  for (const field of form.credentials) {
    if (method && !method.credentials.includes(field.name)) continue;
    if (named.has(field.name)) continue;  // web W43b: read on the server instead
    const text = String(values[`secret:${field.name}`] ?? "");
    if (text.trim() !== "") out[field.name] = text;
  }
  return Object.keys(out).length ? out : null;
}

function FieldInput({ field, id, value, onChange, secret }: {
  field: SourceFormField; id: string; value: string | boolean; secret: boolean;
  onChange: (value: string | boolean) => void;
}) {
  const fileRef = useRef<HTMLInputElement>(null);
  if (field.type === "bool") {
    return <Checkbox id={id} checked={Boolean(value)} onCheckedChange={(v: boolean) => onChange(v)} />;
  }
  if (field.type === "select" && field.options) {
    return <Select size="lg" aria-labelledby={`${id}-label`} value={String(value)}
                   onValueChange={(v: string) => onChange(v)}
                   options={field.options.map((o) => ({ value: o, label: field.option_labels?.[o] ?? o }))} />;
  }
  if (field.multiline) {
    return (
      <>
        <textarea id={id} className="sf-textarea mono" rows={6} value={String(value)} spellCheck={false}
                  autoComplete="off" onChange={(e) => onChange(e.target.value)} />
        <span>
          <Button variant="ghost" size="sm" onClick={() => fileRef.current?.click()}>Load From File</Button>
          <input ref={fileRef} type="file" hidden aria-label={`${field.label} file`}
                 onChange={(e) => { const file = e.target.files?.[0]; if (file) void file.text().then(onChange); }} />
        </span>
      </>
    );
  }
  return <Input id={id} type={secret ? "password" : field.type === "number" ? "number" : "text"}
                autoComplete={secret ? "new-password" : "off"} value={String(value)}
                onChange={(e: { target: { value: string } }) => onChange(e.target.value)} />;
}

export function SourceDialog({ form, connector, existing, keyConfigured, refLimits, onClose, onSaved, onJobFile, onBack }: {
  form: SourceForm; connector: Connector; existing?: SavedSource; keyConfigured: boolean;
  refLimits?: SecretRefLimits;
  onClose: () => void; onSaved: () => void; onJobFile?: () => void;
  /** web W105: opened from Add a Source's step 1, which Back goes back to (the form is unchanged). */
  onBack?: () => void;
}) {
  const announce = useAnnounce();
  const [values, setValues] = useState<Values>(() => Object.fromEntries(
    form.fields.map((f) => [f.name, initial(f, existing ? existing.settings[f.name] : connector.preset?.[f.name])])));
  const [name, setName] = useState(existing?.name ?? "");
  const [renamed, setRenamed] = useState(false);  // web W44: a folder names the connection until typed
  // web W44 (decided 2026-11-24): a new folder is scanned once unless a schedule is chosen, as the
  // old Scan a Folder dialog did; other new sources are scanned daily (web W93: at 02:00, from
  // tomorrow, in the person's time zone)
  // web W93: a new source is never scanned unless the person asks: no schedule, not scanned on save
  const [schedule, setSchedule] = useState<ScheduleValue>(() => existing ? scheduleValueOf(existing) : { kind: "none" });
  const [scanNow, setScanNow] = useState(false);
  const [result, setResult] = useState<SourceTestResult | null>(null);
  const [busy, setBusy] = useState<"test" | "save" | null>(null);
  const [error, setError] = useState<string | null>(null);
  // The outcome sits below the form: bring it into view, or a test seems to do nothing.
  const outcomeRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (result || error) outcomeRef.current?.scrollIntoView?.({ block: "nearest" });
  }, [result, error]);

  const [method, setMethod] = useState<SourceAuthMethod>(() => initialMethod(form, existing));
  // web W43c: a sign-in's token is obtained, never typed
  const methodSecrets = form.credentials.filter((f) => method.credentials.includes(f.name) && !f.obtained);
  const obtained = form.credentials.filter((f) => method.credentials.includes(f.name) && f.obtained);
  const [grant, setGrant] = useState<{ state: string; username: string | null } | null>(null);
  const [signing, setSigning] = useState<"waiting" | null>(null);
  const signedInBefore = existing && existing.settings.auth_method === method.id
    ? (existing.settings.signed_in_as as string | undefined) ?? (existing.credentials.set ? "" : undefined) : undefined;
  const callbackUrl = `${window.location.origin}/oauth/callback`;
  const polling = useRef<number | null>(null);
  useEffect(() => () => { if (polling.current !== null) window.clearInterval(polling.current); }, []);
  const needsCredentials = methodSecrets.length > 0;
  // web W43b: secrets named on the server, by field
  const canName = Boolean(refLimits?.env_prefix || refLimits?.dir);
  const [refs, setRefs] = useState<Refs>(() => Object.fromEntries(
    Object.entries((existing?.settings.secret_refs ?? {}) as Record<string, string>).map(([field, ref]) => {
      const [scheme, ...rest] = ref.split(":");
      return [field, { scheme: scheme === "file" ? "file" : "env", name: rest.join(":") }];
    })));
  const named = new Set(methodSecrets.map((f) => f.name).filter((n) => refs[n] !== undefined));
  const typedNeeded = methodSecrets.some((f) => !named.has(f.name));
  const blocked = typedNeeded && !keyConfigured;
  const refsSent = () => Object.fromEntries(methodSecrets.filter((f) => named.has(f.name))
    .map((f) => [f.name, `${refs[f.name].scheme}:${refs[f.name].name.trim()}`]));
  function setRef(field: string, ref: { scheme: "env" | "file"; name: string } | undefined) {
    setResult(null);
    setRefs((now) => {
      const next = { ...now };
      if (ref) next[field] = ref; else delete next[field];
      return next;
    });
  }
  const set = (key: string, value: string | boolean) => {
    setResult(null);
    setValues((now) => {
      const next = { ...now, [key]: value };
      // SFTP: a pinned key belongs to the host it came from
      const field = form.fields.find((f) => f.name === key);
      if (field?.bound && !HIDDEN.has(key) && "host_key" in next) next.host_key = "";
      return next;
    });
    if (form.kind === "fs" && key === "root" && !existing && !renamed) {
      setName(typeof value === "string" && value ? slug(baseName(value)) : "");
    }
  };
  // gap T98: a form that keeps the callback URL (Outreach renews its session with it) gets this page's
  const settings = () => ({ ...toSettings(form, values, method.id, refsSent()),
    ...(form.fields.some((f) => f.name === "redirect_uri") ? { redirect_uri: callbackUrl } : {}) });
  const credentials = () => {
    const typed = toCredentials(form, values, method, named);
    if (!grant || obtained.length === 0) return typed;
    return { ...(typed ?? {}), [obtained[0].name]: `grant:${grant.state}` };
  };
  const needsSignIn = obtained.length > 0 && !grant && signedInBefore === undefined;
  async function signIn() {
    setError(null); setResult(null); setGrant(null);
    // opened now, while the click counts, so a popup blocker lets it through
    const win = window.open("about:blank", "pii-sign-in", "popup,width=520,height=720");
    try {
      const started = await api.startSignIn({ kind: form.kind, settings: settings(),
        credentials: toCredentials(form, values, method, named), redirect_uri: callbackUrl,
        ...(existing ? { name: existing.name } : {}) });
      if (win) win.location.href = started.authorize_url;
      else window.open(started.authorize_url, "pii-sign-in");
      setSigning("waiting");
      const until = Date.now() + 10 * 60_000;
      if (polling.current !== null) window.clearInterval(polling.current);
      polling.current = window.setInterval(() => {
        if (Date.now() > until) { window.clearInterval(polling.current!); setSigning(null); setError("oauth_state_unknown"); return; }
        void api.signInStatus(started.state).then((now) => {
          if (!now.done) return;
          window.clearInterval(polling.current!); polling.current = null; setSigning(null);
          if (now.ok) {
            setGrant({ state: started.state, username: now.username ?? null });
            announce(`Signed in${now.username ? ` as ${now.username}` : ""}.`);
          } else setError(now.code ?? "oauth_exchange_failed");
        }).catch((caught) => {
          window.clearInterval(polling.current!); polling.current = null; setSigning(null); setError(codeOf(caught));
        });
      }, 1500);
    } catch (caught) {
      win?.close();
      setError(codeOf(caught));
    }
  }
  function choose(id: string) {
    const next = form.methods.find((m) => m.id === id);
    if (next && next.id !== method.id) { setMethod(next); setResult(null); setGrant(null); }
  }
  const validName = existing !== undefined || SOURCE_NAME.test(name.trim());

  async function test() {
    setBusy("test"); setError(null); setResult(null);
    try {
      const found = existing
        ? await api.testSavedSource(existing.name, { settings: settings(), credentials: credentials() })
        : await api.testSource({ kind: form.kind, settings: settings(), credentials: credentials() });
      setResult(found);
      announce(found.ok ? "Connection works." : connectionCopy(found.code ?? "source_test_failed").title);
    } catch (caught) {
      setError(codeOf(caught));
    } finally {
      setBusy(null);
    }
  }
  function trustHostKey() {
    if (!result?.host_key) return;
    setValues((now) => ({ ...now, host_key: result.host_key as string }));
    setResult(null);
    announce("Host key trusted. Test the connection again.");
  }
  async function save() {
    setBusy("save"); setError(null);
    const when = scheduleBody(schedule);  // web W93
    try {
      if (existing) {
        await api.changeSavedSource(existing.name, { settings: settings(), credentials: credentials(), ...when });
        announce(`${existing.name} saved.`);
      } else {
        await api.createSavedSource({ name: name.trim(), kind: form.kind, settings: settings(),
                                      credentials: credentials(), ...when, scan_now: scanNow });
        announce(scanNow ? `${name.trim()} saved. Its first scan is queued.` : `${name.trim()} saved.`);
      }
      onSaved();
      onClose();
    } catch (caught) {
      setError(codeOf(caught));
    } finally {
      setBusy(null);
    }
  }

  const failed = error ? errorCopy(error) : null;
  const tested = result && !result.ok && result.code !== "sftp_host_key_unconfirmed"
    ? connectionCopy(result.code ?? "source_test_failed") : null;
  const pinned = form.kind === "sftp" && String(values.host_key ?? "") !== "";
  /** One group of the settings fields; another method's fields are never shown (web W43a). */
  const others = new Set(form.methods.flatMap((m) => m.fields).filter((f) => !method.fields.includes(f)));
  const fieldsOf = (pick: (field: SourceFormField) => boolean) => (
    <fieldset className="sf-group">
      <legend className="sr-only">Settings</legend>
      {form.fields.filter((f) => !HIDDEN.has(f.name) && !others.has(f.name) && pick(f)).map((field) => {
        const id = `sf-${field.name}`;
        return (
          <div className="field" key={field.name}>
            <label id={`${id}-label`} htmlFor={form.kind === "fs" && field.name === "root" ? undefined : id} className="field-label">
              {field.label}{optional(field) && <span className="muted"> · optional</span>}
            </label>
            {form.kind === "fs" && field.name === "root"  // web W44: chosen, not typed
              ? <FolderPicker value={String(values.root ?? "")} labelId={`${id}-label`} onChange={(v) => set("root", v)} />
              : <FieldInput field={field} id={id} value={values[field.name]} secret={false}
                            onChange={(v) => set(field.name, v)} />}
            {(field.hint || field.type === "list") && (
              <span className="cell-sub">{field.hint}{field.type === "list" ? `${field.hint ? " · " : ""}separate with commas` : ""}</span>
            )}
            {existing && field.bound && <span className="cell-sub">Changing this needs the credentials again.</span>}
          </div>
        );
      })}
    </fieldset>
  );
  return (
    <AccessibleDialog open drawer onClose={onClose} icon={<connector.icon aria-hidden="true" />}
      eyebrow={onBack ? "Step 2 of 2" : `${connector.category} connector`}
      title={onBack ? `Connect ${connector.name}`
        : `${existing ? existing.name : connector.preset ? connector.name : form.label} configuration`}
      description={onBack ? `${connector.category} · ${connector.auth}. The scanner only reads this source. Test the connection before you save it.`
        : "The scanner only reads this source. Test the connection before you save it."}
      steps={onBack ? ADD_STEPS(2) : undefined}
      footer={
        <>
          <span className="ad-foot-actions">
            {onBack && <Button variant="ghost" onClick={onBack}><ChevronLeft aria-hidden="true" />Back</Button>}
            {onJobFile ? <Button variant="ghost" onClick={onJobFile}>Use a Job File Instead</Button> : !onBack && <span />}
          </span>
          <span className="ad-foot-actions">
            <Button variant="outline" onClick={onClose}>Cancel</Button>
            <Button variant="outline" disabled={busy !== null || blocked || needsSignIn} onClick={() => void test()}>
              {busy === "test" ? "Testing…" : "Test Connection"}</Button>
            <Button variant="default" disabled={busy !== null || blocked || !validName || needsSignIn} onClick={() => void save()}>
              Save Configuration</Button>
          </span>
        </>
      }>
      {blocked && (
        <div role="alert" className="src-note sf-warn">
          <ShieldAlert aria-hidden="true" />
          <span>{errorCopy("source_key_not_configured").title} {errorCopy("source_key_not_configured").fix}</span>
        </div>
      )}
      <h3 className="sf-section">Connection Details</h3>
      {!existing && (
        <div className="field">
          <label htmlFor="sf-name" className="field-label">Connection name</label>
          <Input id="sf-name" value={name} maxLength={100} aria-invalid={name !== "" && !validName}
                 onChange={(e: { target: { value: string } }) => { setName(e.target.value); setRenamed(true); }} />
          <span className="cell-sub">Letters, digits, dots, dashes and underscores. It names the source in scans and reports.</span>
        </div>
      )}
      {/* web W43a: how it signs in, with that method's fields and secrets under it */}
      <h3 className="sf-section">Sign In</h3>
      {form.methods.length > 1 && (
        <div role="radiogroup" aria-label="How it signs in" className="sf-methods">
          {form.methods.map((m) => (
            <label key={m.id} className={`sf-method${m.id === method.id ? " is-on" : ""}`}>
              <input type="radio" name="sf-method" value={m.id} checked={m.id === method.id}
                     onChange={() => choose(m.id)} />
              <span>{m.label}</span>
            </label>
          ))}
        </div>
      )}
      <div className="sf-auth">
        <span className="sf-auth-title">{method.label}</span>
        <details className="sf-setup">
          <summary>Setup requirements</summary>
          <ul>{method.setup.map((step) => <li key={step}>{step}</li>)}</ul>
        </details>
      </div>
      {fieldsOf((f) => method.fields.includes(f.name))}
      {needsCredentials && (
        <fieldset className="sf-group">
          <legend className="sr-only">Secrets</legend>
          {methodSecrets.map((field) => {
            const id = `sf-secret-${field.name}`;
            const ref = refs[field.name];
            const schemes = [
              ...(refLimits?.env_prefix ? [{ value: "env", label: "Environment variable" }] : []),
              ...(refLimits?.dir ? [{ value: "file", label: `File in ${refLimits.dir}` }] : []),
            ];
            return (
              <div className="field" key={field.name}>
                <label id={`${id}-label`} htmlFor={id} className="field-label">
                  <Lock aria-hidden="true" className="sf-icon" />{field.label}{ref ? " reference" : ""}</label>
                {canName && (
                  <div role="radiogroup" aria-label={`How to give the ${field.label.toLowerCase()}`} className="sf-ref-mode">
                    <label><input type="radio" name={`${id}-mode`} checked={!ref}
                                  onChange={() => setRef(field.name, undefined)} /> Type it</label>
                    <label><input type="radio" name={`${id}-mode`} checked={Boolean(ref)}
                                  onChange={() => setRef(field.name, { scheme: schemes[0].value as "env" | "file", name: "" })} /> A secret on the server</label>
                  </div>
                )}
                {ref ? (
                  <span className="sf-ref">
                    {schemes.length > 1 && (
                      <Select size="lg" aria-label={`${field.label}: where it is`} value={ref.scheme}
                              onValueChange={(v: string) => setRef(field.name, { ...ref, scheme: v as "env" | "file" })}
                              options={schemes} />
                    )}
                    <Input id={id} className="mono" value={ref.name} autoComplete="off" spellCheck={false}
                           placeholder={ref.scheme === "env" ? `${refLimits?.env_prefix ?? ""}…` : "file name"}
                           onChange={(e: { target: { value: string } }) => setRef(field.name, { ...ref, name: e.target.value })} />
                  </span>
                ) : (
                  <FieldInput field={field} id={id} value={values[`secret:${field.name}`] ?? ""} secret
                              onChange={(v) => set(`secret:${field.name}`, v)} />
                )}
                {ref ? <span className="cell-sub">{ref.scheme === "env"
                         ? `The variable's name; it must start with ${refLimits?.env_prefix ?? ""}. Read on the server when the source runs, never stored.`
                         : "The file's name in that folder. Read on the server when the source runs, never stored."}</span>
                     : field.hint && <span className="cell-sub">{field.hint}</span>}
              </div>
            );
          })}
          <p className="cell-sub">
            {existing?.credentials.set
              ? `Saved by ${existing.credentials.set_by ?? "an admin"}${existing.credentials.set_ms ? ` on ${formatDateTime(existing.credentials.set_ms)}` : ""}. Leave blank to keep them.`
              : typedNeeded ? "Typed secrets are kept encrypted on the server and never shown again."
              : "Nothing typed is kept: the server reads the named secrets when the source runs."}
          </p>
        </fieldset>
      )}
      {obtained.length > 0 && (
        <div className="sf-signin">
          <div className="field">
            <label htmlFor="sf-callback" className="field-label">Registered callback URL</label>
            <span className="sf-ref">
              <Input id="sf-callback" className="mono" value={callbackUrl} readOnly />
              <Button variant="outline" onClick={() => { void navigator.clipboard?.writeText(callbackUrl); announce("Callback URL copied."); }}>
                <Copy aria-hidden="true" />Copy</Button>
            </span>
            <span className="cell-sub">Add it to the app's callback URLs before you sign in.</span>
          </div>
          <div className="field">
            <label htmlFor="sf-scopes" className="field-label">OAuth scopes</label>
            <Input id="sf-scopes" className="mono" value={(method.scopes ?? []).join(" ")} readOnly />
          </div>
          <p className="cell-sub" aria-live="polite">
            {grant ? <><CheckCircle2 aria-hidden="true" className="sf-icon" />Signed in{grant.username ? ` as ${grant.username}` : ""}. Test the connection, then save.</>
              : signing ? "Waiting for you to sign in, in the window that opened…"
              : signedInBefore !== undefined ? `Signed in${signedInBefore ? ` as ${signedInBefore}` : ""}. Scans read as that user.`
              : "Sign in as the user scans should read as."}
          </p>
          <span>
            <Button variant={grant ? "outline" : "default"} disabled={busy !== null || signing !== null || blocked}
                    onClick={() => void signIn()}>
              <LogIn aria-hidden="true" />{grant || signedInBefore !== undefined
                ? `Sign In to ${PROVIDER_NAMES[method.sign_in ?? ""] ?? form.label} Again`
                : `Sign In with ${PROVIDER_NAMES[method.sign_in ?? ""] ?? form.label}`}
            </Button>
          </span>
        </div>
      )}
      {form.fields.some((f) => (f.section ?? "connection") === "connection" && !HIDDEN.has(f.name)) && (
        <>
          <h3 className="sf-section">Connection</h3>
          {fieldsOf((f) => (f.section ?? "connection") === "connection")}
        </>
      )}
      {form.fields.some((f) => f.section === "scan") && (
        <details className="sf-scan">
          <summary>What to Scan</summary>
          {fieldsOf((f) => f.section === "scan")}
        </details>
      )}
      {pinned && (
        <p className="cell-sub sf-pinned"><KeyRound aria-hidden="true" className="sf-icon" />Host key trusted: {String(values.host_key).split(" ")[0]}</p>
      )}
      <ScheduleEditor value={schedule} onChange={setSchedule} idPrefix="sf-sched" />
      {!existing && (
        <label className="approve-check">
          <Checkbox checked={scanNow} onCheckedChange={setScanNow} />
          <span className="cell-strong">Scan it once saved</span>
        </label>
      )}
      <div aria-live="polite" ref={outcomeRef}>
        {result?.ok && (
          <p className="src-note sf-ok"><CheckCircle2 aria-hidden="true" />
            Connected. Found {result.assets ?? 0}{result.more ? "+" : ""} {result.assets === 1 ? "item" : "items"} to scan, and read the first.</p>
        )}
        {result?.code === "sftp_host_key_unconfirmed" && result.fingerprint && (
          <div role="alert" className="src-note sf-warn">
            <KeyRound aria-hidden="true" />
            <span className="cell-stack">
              <span>This server's host key is <span className="mono">{result.fingerprint}</span>. Check it with the server's
                owner before you trust it: a different key can mean someone is in the way.</span>
              <span><Button variant="outline" size="sm" onClick={trustHostKey}>Trust This Host Key</Button></span>
            </span>
          </div>
        )}
        {tested && <p role="alert" className="inline-error">{tested.title} {tested.fix}</p>}
        {failed && <p role="alert" className="inline-error">{failed.title} {failed.fix}</p>}
      </div>
    </AccessibleDialog>
  );
}
