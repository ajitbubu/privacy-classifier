# 4. Verify

```bash
ruff check .
mypy                       # --strict over all of src/
PII_TEST_POSTGRES_URL=... pytest -q     # full suite, about 10 minutes: run in the background
```

- Report real counts ("3729 passed, 268 skipped"). Skipped tests are not passed.
- A failure: rerun that test alone, then its file a few times, then the full suite again.
  - Fails alone: it is real; fix it.
  - Passes alone and in the rerun suite, file unchanged by the slice: report it as not
    reproduced, with the reruns, in the commit message. Do not hide it.
- Web changes: `cd web && npm test && npm run build && npm run check:bundle`; e2e for a changed
  flow.
- Detection changes: the gates and release gate (`detection-core`, evaluation).
