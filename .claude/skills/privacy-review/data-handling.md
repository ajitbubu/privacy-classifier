# Data handling

- [ ] No log line, exception message, error code, metric, alert or report carries document
      text, matched values, filenames, paths, tokens, secrets or model inputs. Library
      exceptions are logged by type only (`type(exc).__name__`), never `str(exc)`.
- [ ] API responses return no raw values by default; originals only behind an explicit
      reviewer action that is audited (`original_viewed`).
- [ ] Locators are masked before storage (`mask_locator`); alerts get masked paths only, and
      only to a destination with `include_paths`.
- [ ] Identifiers that could name a person and must be stored (addresses, folder names) are
      keyed digests (`KeyRing.mac`) or placeholders.
- [ ] Secrets and tokens at rest are sealed (AES-GCM) under their own key file and bound to
      their owner (AAD); never under the storage or source key by mistake.
- [ ] Plaintext uploads never touch disk; spools are encrypted with a key held in memory.
- [ ] Data-subject lookups never store, log or return the value looked up.
- [ ] New files written with values (exports) are new files with mode 0600.
