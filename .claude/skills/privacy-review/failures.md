# Failures are explicit

- [ ] A detector, model, connector or parser failure raises a coded error. No `except:
      pass`, no `return []` on error: an error never becomes zero findings or an empty listing.
- [ ] No silent fallback to rules-only when a model is configured.
- [ ] No silent truncation of files, text or model input: split, stream in parts, or refuse
      with a code (`file_size_limit`).
- [ ] A failed or partial read never marks unseen assets or findings as gone; only a completed
      listing, or a change feed's own report, retires anything.
- [ ] Coverage says what was read (sampled, reading:k/n, column names only); it never claims
      full coverage without a full read.
- [ ] Zero findings is never shown or exported as PUBLIC, compliant, anonymous or safe.
- [ ] A long provider wait is deferred, not slept, and never retried before the provider's time.
- [ ] Writes that belong to a run are fenced on its lease (a superseded writer writes nothing).
