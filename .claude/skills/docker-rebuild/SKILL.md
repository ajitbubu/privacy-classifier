---
name: docker-rebuild
description: Rebuild and restart the privacy-classifier Docker app (Compose project privacy-classifier, https://localhost:8443) from a chosen commit, keeping its store, secrets and model, and starting no scans. Use only when the user asks for a rebuild or deploy of the local app.
disable-model-invocation: true
---

# Rebuild the Docker app

Category: CI/CD & Deployment. Only on the user's word: the app is theirs and may be in use.
Never print or recreate `deploy/secrets/*` (a new storage key loses every upload, a new source
key every saved source's credentials). No scan is started by a rebuild.

Match the situation and read the linked file:

| Situation | Read |
|---|---|
| A normal rebuild from the checkout's current commit | [rebuild.md](rebuild.md) |
| The commit to build is not the one checked out | [other-commit.md](other-commit.md) |
| The new code adds a store migration | [migrations.md](migrations.md) |
| Build or start fails, a driver is missing, the worker dies | [troubleshooting.md](troubleshooting.md) |
| After any rebuild: what to check and report | [verify.md](verify.md) |
