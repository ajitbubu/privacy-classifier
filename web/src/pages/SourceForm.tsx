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
 */
import { CheckCircle2, KeyRound, Lock, ShieldAlert } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { api, ApiError } from "../api/client";
import type { SavedSource, SourceForm, SourceFormField, SourceTestResult } from "../api/types";
import type { Connector } from "./Sources";
import { AccessibleDialog } from "../components/AccessibleDialog";
import { useAnnounce } from "../components/Announcer";
import { connectionCopy, errorCopy } from "../copy/errors";
import { Button, Checkbox, Input, Select } from "../ds";
import { formatDateTime } from "../format";

type Values = Record<string, string | boolean>;
const SOURCE_NAME = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$/;  // the API's (a job name)
const HIDDEN = new Set(["host_key"]);  // SFTP: pinned by trusting the key Test Connection shows
export const RESCAN_CHOICES = [
  { value: "none", label: "Only when asked", minutes: null },
  { value: "60", label: "Every hour", minutes: 60 },
  { value: "1440", label: "Every day", minutes: 1440 },
  { value: "10080", label: "Every week", minutes: 10080 },
];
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

/** The settings the API takes: lists split on commas, empty fields left to their defaults. */
export function toSettings(form: SourceForm, values: Values): Record<string, unknown> {
  const out: Record<string, unknown> = {};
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

/** The credentials typed, or null when none were (editing: keep the saved ones). */
export function toCredentials(form: SourceForm, values: Values): Record<string, string> | null {
  const out: Record<string, string> = {};
  for (const field of form.credentials) {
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
                   options={field.options.map((o) => ({ value: o, label: o }))} />;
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

export function SourceDialog({ form, connector, existing, keyConfigured, onClose, onSaved, onJobFile }: {
  form: SourceForm; connector: Connector; existing?: SavedSource; keyConfigured: boolean;
  onClose: () => void; onSaved: () => void; onJobFile?: () => void;
}) {
  const announce = useAnnounce();
  const [values, setValues] = useState<Values>(() => Object.fromEntries(
    form.fields.map((f) => [f.name, initial(f, existing?.settings[f.name])])));
  const [name, setName] = useState(existing?.name ?? "");
  const [rescan, setRescan] = useState(String(existing?.interval_minutes ?? (existing ? "none" : "1440")));
  const [scanNow, setScanNow] = useState(true);
  const [result, setResult] = useState<SourceTestResult | null>(null);
  const [busy, setBusy] = useState<"test" | "save" | null>(null);
  const [error, setError] = useState<string | null>(null);
  // The outcome sits below the form: bring it into view, or a test seems to do nothing.
  const outcomeRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (result || error) outcomeRef.current?.scrollIntoView?.({ block: "nearest" });
  }, [result, error]);

  const needsCredentials = form.credentials.length > 0;
  const blocked = needsCredentials && !keyConfigured && !form.credentials_optional;
  const set = (key: string, value: string | boolean) => {
    setResult(null);
    setValues((now) => {
      const next = { ...now, [key]: value };
      // SFTP: a pinned key belongs to the host it came from
      const field = form.fields.find((f) => f.name === key);
      if (field?.bound && !HIDDEN.has(key) && "host_key" in next) next.host_key = "";
      return next;
    });
  };
  const settings = () => toSettings(form, values);
  const credentials = () => toCredentials(form, values);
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
    const interval = RESCAN_CHOICES.find((r) => r.value === rescan)?.minutes ?? null;
    try {
      if (existing) {
        await api.changeSavedSource(existing.name, { settings: settings(), credentials: credentials(),
                                                     interval_minutes: interval });
        announce(`${existing.name} saved.`);
      } else {
        await api.createSavedSource({ name: name.trim(), kind: form.kind, settings: settings(),
                                      credentials: credentials(), interval_minutes: interval, scan_now: scanNow });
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
  return (
    <AccessibleDialog open drawer onClose={onClose} icon={<connector.icon aria-hidden="true" />}
      eyebrow={`${connector.category} connector`}
      title={`${existing ? existing.name : form.label} configuration`}
      description="The scanner only reads this source. Test the connection before you save it."
      footer={
        <>
          {onJobFile ? <Button variant="ghost" onClick={onJobFile}>Use a Job File Instead</Button> : <span />}
          <span className="ad-foot-actions">
            <Button variant="outline" onClick={onClose}>Cancel</Button>
            <Button variant="outline" disabled={busy !== null || blocked} onClick={() => void test()}>
              {busy === "test" ? "Testing…" : "Test Connection"}</Button>
            <Button variant="default" disabled={busy !== null || blocked || !validName} onClick={() => void save()}>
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
                 onChange={(e: { target: { value: string } }) => setName(e.target.value)} />
          <span className="cell-sub">Letters, digits, dots, dashes and underscores. It names the source in scans and reports.</span>
        </div>
      )}
      {/* web W42: the access the connector needs, and what to set up before this form */}
      <div className="sf-auth">
        <span className="sf-auth-title">{connector.access}</span>
        <details className="sf-setup">
          <summary>Setup requirements</summary>
          <ul>{connector.setup.map((step) => <li key={step}>{step}</li>)}</ul>
        </details>
      </div>
      <fieldset className="sf-group">
        <legend className="sr-only">Connection</legend>
        {form.fields.filter((f) => !HIDDEN.has(f.name)).map((field) => {
          const id = `sf-${field.name}`;
          return (
            <div className="field" key={field.name}>
              <label id={`${id}-label`} htmlFor={id} className="field-label">
                {field.label}{optional(field) && <span className="muted"> · optional</span>}
              </label>
              <FieldInput field={field} id={id} value={values[field.name]} secret={false}
                          onChange={(v) => set(field.name, v)} />
              {(field.hint || field.type === "list") && (
                <span className="cell-sub">{field.hint}{field.type === "list" ? `${field.hint ? " · " : ""}separate with commas` : ""}</span>
              )}
              {existing && field.bound && <span className="cell-sub">Changing this needs the credentials again.</span>}
            </div>
          );
        })}
      </fieldset>
      {needsCredentials && (
        <fieldset className="sf-group">
          <legend className="field-label"><Lock aria-hidden="true" className="sf-icon" />Credentials</legend>
          <p className="cell-sub">
            {existing?.credentials.set
              ? `Saved by ${existing.credentials.set_by ?? "an admin"}${existing.credentials.set_ms ? ` on ${formatDateTime(existing.credentials.set_ms)}` : ""}. Leave blank to keep them.`
              : form.credentials_optional ? "Leave blank to use the server's own access (its role)."
              : "Kept encrypted on the server and never shown again."}
          </p>
          {form.credentials.map((field) => {
            const id = `sf-secret-${field.name}`;
            return (
              <div className="field" key={field.name}>
                <label id={`${id}-label`} htmlFor={id} className="field-label">{field.label}</label>
                <FieldInput field={field} id={id} value={values[`secret:${field.name}`] ?? ""} secret
                            onChange={(v) => set(`secret:${field.name}`, v)} />
                {field.hint && <span className="cell-sub">{field.hint}</span>}
              </div>
            );
          })}
        </fieldset>
      )}
      {pinned && (
        <p className="cell-sub sf-pinned"><KeyRound aria-hidden="true" className="sf-icon" />Host key trusted: {String(values.host_key).split(" ")[0]}</p>
      )}
      <div className="field">
        <span id="sf-rescan" className="field-label">Scan again</span>
        <Select size="lg" aria-labelledby="sf-rescan" value={rescan} onValueChange={setRescan}
                options={RESCAN_CHOICES.map((r) => ({ value: r.value, label: r.label }))} />
      </div>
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
