// Starts the real API and worker for the end-to-end tests on a throwaway,
// encrypted store: no model (rules only), OCR off, a named reviewer key.
// With PII_E2E_HTTPS_PORT, also the production entry point (pii_app.server, serve S6):
// the UI built into the temp folder and the API on one origin, over https with a
// throwaway self-signed certificate, on the same store.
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
const sourceKey = join(dir, "source.key");  // web W24: credentials of sources added in the UI
writeFileSync(sourceKey, randomBytes(32));
chmodSync(sourceKey, 0o600);
writeFileSync(join(dir, "keyring.json"),
  JSON.stringify({ active: "k1", keys: { k1: randomBytes(32).toString("hex") } }));
writeFileSync(join(dir, "api-keys.json"),
  JSON.stringify({ [createHash("sha256").update(E2E_KEY).digest("hex")]: "Priya N." }));

const url = `sqlite:///${join(dir, "store.db")}`;
const env = {
  ...process.env, PII_NER_PROVIDER: "none", PII_OCR: "off", PII_STORE_URL: url,
  PII_DATA_DIR: join(dir, "data"), PII_STORAGE_KEY_FILE: storageKey,
  PII_HMAC_KEYRING: join(dir, "keyring.json"), PII_API_KEYS_FILE: join(dir, "api-keys.json"),
  PII_SOURCE_KEY_FILE: sourceKey,
};
execFileSync(python, ["-c", "import sys; from pii_app.store.store import migrate; migrate(sys.argv[1])", url],
             { env, cwd: root, stdio: "inherit" });

// A certificate for 127.0.0.1, valid for a day; its key never leaves the temp folder.
const SELF_SIGNED = `
import datetime, ipaddress, sys
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
key = ec.generate_private_key(ec.SECP256R1())
name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")])
now = datetime.datetime.now(datetime.timezone.utc)
cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
        .public_key(key.public_key()).serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName(
            [x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False)
        .sign(key, hashes.SHA256()))
open(sys.argv[1], "wb").write(cert.public_bytes(serialization.Encoding.PEM))
open(sys.argv[2], "wb").write(key.private_bytes(
    serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
`;

// Built and certified before anything starts, so a failure here leaves nothing running.
const httpsPort = process.env.PII_E2E_HTTPS_PORT;
const dist = join(dir, "dist");
const [cert, tlsKey] = [join(dir, "tls.crt"), join(dir, "tls.key")];
if (httpsPort) {
  execFileSync(join(root, "web", "node_modules", ".bin", "vite"),
               ["build", "--outDir", dist, "--emptyOutDir", "--logLevel", "warn"],
               { cwd: join(root, "web"), stdio: "inherit" });
  execFileSync(python, ["-c", SELF_SIGNED, cert, tlsKey], { cwd: root, stdio: "inherit" });
}

const port = process.env.PII_E2E_API_PORT ?? "8766";
const children = [
  spawn(python, ["-m", "uvicorn", "pii_app.api:app", "--host", "127.0.0.1", "--port", port,
                 "--no-access-log"], { env, cwd: root, stdio: "inherit" }),
  spawn(python, ["-m", "pii_app.worker"], { env, cwd: root, stdio: "inherit" }),
];
if (httpsPort) {
  const serverEnv = { ...env, PII_UI_DIR: dist, PII_UI_HOSTS: `127.0.0.1:${httpsPort}` };
  delete serverEnv.PII_UI_API_KEY;  // refused by the server (serve D3)
  children.push(spawn(python, [
    "-m", "uvicorn", "pii_app.server:create_app", "--factory", "--host", "127.0.0.1",
    "--port", httpsPort, "--no-access-log", "--ssl-certfile", cert, "--ssl-keyfile", tlsKey,
  ], { env: serverEnv, cwd: root, stdio: "inherit" }));
}

const stop = () => {
  for (const child of children) child.kill("SIGTERM");
  rmSync(dir, { recursive: true, force: true });
  process.exit(0);
};
process.on("SIGTERM", stop);
process.on("SIGINT", stop);
for (const child of children) child.on("exit", () => stop());

