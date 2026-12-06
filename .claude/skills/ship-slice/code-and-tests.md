# 2. Code and tests

Code:
- One bounded change; match the surrounding style; cite the item (`# gap T117 S9c`).
- Read the module and its tests first. For detection use the `detection-core` skill, for a new
  source `new-connector`, for a schema change `new-migration`.
- Think through the security impact: what is newly stored, logged or sent, and where. Values,
  filenames, tokens and model inputs are never logged.

Tests:
- A regression test for every behavior change, citing the same item.
- Local fakes only (servers in threads); synthetic data; no real accounts or documents.
- Database paths on PostgreSQL with the disposable container (`test-containers` skill).
- A test that should fail without the change: check it does (revert the change locally, run,
  restore) when the logic is subtle; tests that pass either way prove nothing.
- `tests/unit/test_spec_traceability.py`: every citation resolves; done gap tasks are cited by a
  test.
