---
name: drive-local-app
description: Drive the running privacy-classifier web app to verify a change the way a user meets it (upload, scan, review, redact, Sources, Data Inventory). Use after a UI or API change, or when asked to show something working in the app, not just in tests.
---

# Drive the local app

Category: Product Verification.

## Rules first

- Only synthetic files: `tests/fixtures/`, or text you write. Never real documents, and never
  the folders CLAUDE.md puts off limits (a project hook blocks them anyway).
- Never start a connector scan on a real source. Scans run only when the user schedules or asks
  for them. Saved sources and schedules are not touched.
- Never print an API key, a key file or the environment.

## Which app

1. **Docker app** (the user's): `https://localhost:8443`, Compose project `privacy-classifier`
   (`deploy/local-up.sh`). Check what it runs before judging a page:
   `docker compose -f deploy/compose.yaml ps`. A page missing a recent change usually means the
   image is older than the merge (see the `docker-rebuild` skill).
2. **Dev stack**: `scripts/start-local` (API + worker + Vite UI on 127.0.0.1) with the `PII_*`
   settings in the README; `PII_UI_API_KEY` skips sign-in for a single user.

## Walkthrough (Playwright MCP or the browse skill)

1. Open the app, sign in (or the UI key does it), check the Overview loads with no console
   errors.
2. New scan: upload a fixture, Configure detection, start; watch Scan Progress to the end.
3. Results and Detection Review: counts add up (detected = redacted + not redacted + awaiting);
   the detection viewer shows shapes by default, never values.
4. Redaction: pick a style, preview, approve, run; the copy is re-scanned and verified.
5. The page your change touched, at 1440 px and 768 px; take a screenshot and look at it.

Report what you clicked and saw, with screenshot paths, and anything you could not check. Keep
screenshots in the session scratchpad, not in the repo.
