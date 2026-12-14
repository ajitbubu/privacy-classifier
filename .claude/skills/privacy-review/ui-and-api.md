# The web UI and API routes

- [ ] Every new route is in the one route table in the API with the right role (viewer <
      reviewer < admin); writes need the session's CSRF value.
- [ ] Owner-only controls stay owner-only (a run started by someone else).
- [ ] No inline script (`npm run check:bundle`); CSP unchanged.
- [ ] Values shown only as shapes by default; Show Values is an audited reviewer action.
- [ ] A UI change leaves connector code, source forms' fields, the OAuth flow and saved-source
      rows untouched (`git diff --stat main -- src/pii_app/connectors src/pii_app/jobs`).
- [ ] Looks follow `DESIGN.md` (fonts, colors, spacing); departures were agreed.
- [ ] Upload items and source values are never added together in one figure.
- [ ] `npm test`, and e2e for a changed flow.
