# Wiring a new kind in

Every place a kind is named (`grep -rl '"highspot"' src web/src` shows the current list):

| File | What to add |
|---|---|
| `src/pii_app/connectors/<kind>.py` | the connector |
| `src/pii_app/jobs/jobs.py` | a `<Kind>Source(_Strict)` model (fields with patterns and limits), added to the source union, and its branch in `build_connector` |
| `src/pii_app/jobs/saved.py` | the form and secrets classes, the label, the sign-in `METHODS`, and the job built from the form |
| `src/pii_app/jobs/oauth.py` | the provider, only for browser sign-in |
| `src/pii_app/api/dashboard.py` | its family in `FAMILIES`; hosting only when certain |
| `web/src/pages/Sources.tsx`, `web/src/components/SourceMode.tsx`, `web/src/pages/RunningScans.tsx` | the kind's name and mode where the UI lists kinds |
| `tests/unit/test_saved_sources.py` | the kind in the expected set |
| `pyproject.toml` | an extra only for a new dependency; the Docker image's `PII_EXTRAS` too |

Fields the panel shows come from the form (`/v1/source-forms`); a new option is off by default.
