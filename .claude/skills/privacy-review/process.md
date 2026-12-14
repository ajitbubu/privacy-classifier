# Process

- [ ] Every behavior change has a regression test, citing the spec item (`# gap T117`).
- [ ] Citations carry a known prefix (`PRD`, `gap`, `ui eng`, `ui design`, ...);
      `tests/unit/test_spec_traceability.py` passes.
- [ ] The spec entry says what was built, how it was tested and what is left; PRD status updated
      when a requirement became Built or Partial.
- [ ] `CLAUDE.md` and the runbook updated for an operator-visible change.
- [ ] Tests use synthetic data and local fakes only; no real documents or accounts.
- [ ] Only this change's files are staged (no sweeping `git add`); no secrets, `.env`, model
      files or scan results.
- [ ] The report claims only tests that actually ran, with their counts.
