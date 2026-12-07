# The fake server and the tests

`tests/integration/test_<kind>_connector.py`, built like `test_gdrive_connector.py`:

- A fake of the provider in a thread (`http.server.HTTPServer` on 127.0.0.1, port 0) speaking
  the API's real shapes: the token endpoint (checking a signed JWT with the key's public half,
  or a client secret), listings with paging, downloads, and switches for failures (revoked
  token, throttling with Retry-After, 403, 404).
- Synthetic data only: invented names and addresses (`example.com`, `example.org`).

Cover at least:
1. Listing with paging, unique names, unsupported types counted.
2. Reads, the size limit refused before download, streamed reads in parts if supported.
3. A token reused, and a revoked one replaced once.
4. Each source error code (`@pytest.mark.parametrize`), unreachable host, plain http refused.
5. Bad job fields refused by the model.
6. A job through `run_job` against a SQLite store: findings recorded, a second run skips
   unchanged objects.
7. The saved-source form in `tests/unit/test_saved_sources.py`.
8. Optional: a real-account test in `tests/integration/test_real_services.py`, skipped unless
   `PII_TEST_<KIND>_*` is set (`docs/runbooks/real-service-tests.md`).

Cite the gap task in each test's comment.
