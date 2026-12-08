# Tools registry

Agents and skills reference a tool by its **role**, never by a hard tool name. When the
preferred tool is unavailable, fall back to the alternative. Reviewed on the dates below.

| Role | Preferred tool | Alternative (if unavailable) | Status | Last reviewed | Kind | Source |
|------|----------------|------------------------------|--------|---------------|------|--------|
| python-env | `.venv` python3 (editable install with the dev extras) | none: stop and ask the user to install `python -m pip install -e ".[dev,gliner2]"` | active | 2026-12-07 | cli | `python -m pip install -e ".[dev,gliner2]"` |
| test-runner | pytest | none: report the suite as not run | active | 2026-12-07 | cli | the `dev` extra in pyproject.toml |
| linter | ruff | none: report lint as not run | active | 2026-12-07 | cli | the `dev` extra in pyproject.toml |
| type-checker | mypy (--strict over src/) | none: report types as not checked | active | 2026-12-07 | cli | the `dev` extra in pyproject.toml |
| store-migrations | alembic, through `privacy-scan migrate` | none: stop; never hand-edit the schema | active | 2026-12-07 | cli | the project package |
| app-cli | privacy-scan | `python -m pii_app.cli` | active | 2026-12-07 | cli | the project package |
| web-toolchain | npm (vitest, tsc, vite in `web/`) | none: report the web checks as not run | active | 2026-12-07 | cli | Node.js from the system package manager |
| containers | docker (Compose project privacy-classifier, disposable test databases) | none: database-backed tests are skipped, say so | active | 2026-12-07 | cli | Docker Desktop |
| browser-driver | Playwright plugin | chrome-devtools-mcp plugin | active | 2026-12-07 | plugin | `playwright@anthropic-plugin-directory` |
| version-control | git | none | active | 2026-12-07 | cli | system git |
| code-host | gh (pull requests, issues) | the GitHub web UI, by the user | active | 2026-12-07 | cli | GitHub CLI from the system package manager |
| json-tool | jq | python3 -c with json | active | 2026-12-07 | cli | system jq |
