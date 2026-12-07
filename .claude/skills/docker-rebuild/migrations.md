# The new code adds a migration

1. Compare revisions: the newest file in `src/pii_app/store/migrations/versions/` of the target
   against the app's store revision (the migrate service's last log line, or `alembic_version`
   in the store).
2. Run migrate on its own, before api and worker:

   ```bash
   docker compose -f deploy/compose.yaml -p privacy-classifier up --no-deps migrate
   ```

   It must exit 0 at the expected revision. If not, stop: `docs/runbooks/migration-failure.md`.
3. Migrations only move forward in the app; never downgrade the user's store to go back to an
   older image. An older image against a newer store is not supported: say so before building
   an older commit.
