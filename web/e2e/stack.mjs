// Starts the real API and worker for the end-to-end tests on a throwaway,
// encrypted store: no model (rules only), OCR off, a named reviewer key.
// Everything lives in a temp folder removed on exit. Never real documents.
import { spawn, execFileSync } from "node:child_process";
import { createHash, randomBytes } from "node:crypto";
import { chmodSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";

export const E2E_KEY = "e2e-reviewer-key-0123456789abcdef0123456789";
const root = resolve(import.meta.dirname, "..", "..");
const python = join(root, ".venv", "bin", "python");
const dir = mkdtempSync(join(tmpdir(), "pii-e2e-"));
const storageKey = join(dir, "storage.key");
writeFileSync(storageKey, randomBytes(32));
chmodSync(storageKey, 0o600);
writeFileSync(join(dir, "keyring.json"),
  JSON.stringify({ active: "k1", keys: { k1: randomBytes(32).toString("hex") } }));
writeFileSync(join(dir, "api-keys.json"),
  JSON.stringify({ [createHash("sha256").update(E2E_KEY).digest("hex")]: "Priya N." }));

const url = `sqlite:///${join(dir, "store.db")}`;
const env = {
  ...process.env, PII_NER_PROVIDER: "none", PII_OCR: "off", PII_STORE_URL: url,
  PII_DATA_DIR: join(dir, "data"), PII_STORAGE_KEY_FILE: storageKey,
  PII_HMAC_KEYRING: join(dir, "keyring.json"), PII_API_KEYS_FILE: join(dir, "api-keys.json"),
};
execFileSync(python, ["-c", "import sys; from pii_app.store.store import migrate; migrate(sys.argv[1])", url],
             { env, cwd: root, stdio: "inherit" });

const port = process.env.PII_E2E_API_PORT ?? "8766";
const children = [
  spawn(python, ["-m", "uvicorn", "pii_app.api:app", "--host", "127.0.0.1", "--port", port,
                 "--no-access-log"], { env, cwd: root, stdio: "inherit" }),
  spawn(python, ["-m", "pii_app.worker"], { env, cwd: root, stdio: "inherit" }),
];
const stop = () => {
  for (const child of children) child.kill("SIGTERM");
  rmSync(dir, { recursive: true, force: true });
  process.exit(0);
};
process.on("SIGTERM", stop);
process.on("SIGINT", stop);
for (const child of children) child.on("exit", () => stop());
