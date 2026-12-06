---
name: privacy-review
description: Review a privacy-classifier diff against the project's non-negotiable rules (no values or filenames logged, explicit failures, no silent truncation, local-only models, spec citations, connector safety). Use before committing or opening a PR, or when asked to review a change in this repo.
---

# Privacy review of a diff

Category: Code Quality & Review. Read the diff (`git diff`, or `git diff main...HEAD`), then go
through each check below. Report findings with `file:line`, most severe first; say "none" for a
check that passed. Read every hunk; a skim misses the problems.

## Data never leaks

- [ ] No log, exception message, error code, metric or alert carries document text, matched
      values, filenames, paths, tokens, secrets or model inputs. Exceptions from libraries are
      logged by type only.
- [ ] API responses do not return raw values by default; originals only behind an explicit,
      audited reviewer action.
- [ ] New stored identifiers that could name a person (addresses, folder names) are keyed
      digests or masked; secrets are sealed (AES-GCM) and bound to their owner.

## Failures are explicit

- [ ] A detector, model, connector or parser failure raises a coded error; nothing turns an
      error into zero findings or an empty listing.
- [ ] No silent fallback to rules-only when a model is configured.
- [ ] No silent truncation of files, text or model input: split, stream, or refuse with a code.
- [ ] A partial read never marks unseen assets or findings as gone.
- [ ] Zero findings is never shown as PUBLIC, compliant, anonymous or safe.

## Detection integrity (when detection changed)

- [ ] Offsets are segment-relative Python offsets; no `text.find()` to place model entities.
- [ ] MERGE / RESOLUTION / NORMALIZATION version bumped with the rule change; release gate
      rerun (see `detection-core`).
- [ ] No broad label mapped to a finer subtype without evidence; no generic identifier labelled
      GDPR Article 9; no HIPAA claim from health words alone.

## Network and models

- [ ] No new hosted inference or external call without the user's approval; model assets load
      `local_files_only=True`.
- [ ] HTTPS only; tokens go only to their own host; redirects not followed with credentials;
      ids checked before they enter a URL.

## Process

- [ ] Every behavior change has a regression test citing the spec item; citations carry a
      prefix (`tests/unit/test_spec_traceability.py`).
- [ ] Connector code, saved-source forms and the OAuth flow are untouched by a UI change.
- [ ] Only the change's own files are staged.
