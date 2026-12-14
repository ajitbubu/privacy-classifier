# When the build or the app fails

| Symptom | Cause and fix |
|---|---|
| Sources fail `sql_driver_missing`, HANA/Oracle/heic reads fail | the image was built without the full `PII_EXTRAS`; export it and rebuild |
| api exits at start: model or adapter not found | `PII_MODEL_DIR` / `PII_ADAPTER_DIR` unset or wrong; the container mounts them read-only |
| api refuses the browser (`Host` not allowed) | `PII_UI_HOSTS` missing the host and port used |
| api or worker fail on secrets | `PII_SECRETS_DIR` wrong, or file modes (the container user, uid 10001, must read them) |
| worker killed during large mail or Drive scans | out of memory (`docker inspect` shows `OOMKilled`); no per-container limit is set; tell the user, do not raise limits on your own |
| migrate fails | `docs/runbooks/migration-failure.md`; do not start api on a half-migrated store |
| the page lacks the change after a rebuild | the browser cached the old bundle: hard-reload; check the image id changed |

Logs carry codes, never values: `docker compose -f deploy/compose.yaml logs --tail 100 api`.
