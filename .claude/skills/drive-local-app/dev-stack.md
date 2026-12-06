# A dev stack from this checkout

`scripts/start-local` runs the API, the worker and the Vite UI on 127.0.0.1. It needs
`PII_STORE_URL`, `PII_DATA_DIR`, `PII_STORAGE_KEY_FILE`, `PII_HMAC_KEYRING`, `PII_API_KEYS_FILE`
(see the README). Optional: `PII_UI_API_KEY` (skips the sign-in page, one person),
`PII_PSEUDONYM_KEY_FILE` (hash and pseudonymize styles), `PII_SOURCE_KEY_FILE` (saving sources
with credentials).

- For a throwaway trial make new keys in a fresh folder outside the repo and outside the
  scratchpad if they must survive; never reuse or overwrite the user's key files (losing the
  storage key loses every upload, the source key every saved source).
- `privacy-scan migrate` before the first start.
- `PII_NER_PROVIDER=none` for rules only when no model is provisioned; say so in the report.
- Web only: `cd web && npm run dev` against a running API; `npm test` and `npm run e2e` for
  the automated checks.
