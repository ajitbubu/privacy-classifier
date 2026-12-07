# Merge, resolution and normalization

Each is versioned, and the version is recorded with every scan. Change a rule, bump its version
in the same commit; a test notices a rule change without a bump.

| Module | What it decides | Bump |
|---|---|---|
| `detectors/merge.py` | overlapping findings of one entity: keep one (evidence, then the longer span, then a rule over the model); a model finding of another entity only on the exact span of a kept rule finding with evidence, and only if it adds no trait or tier | `MERGE_VERSION` |
| `resolution/resolve.py` | review-band model findings, locally: context keywords, repetition in the document, the column prior (`resolution/columns.py`), the verifier when configured, the external adjudicator slot (off, none ships), then policy (RESTRICTED accepted, the rest stay for review); the outcome is the validation code | `RESOLUTION_VERSION` |
| `audit/normalize.py` | each entity's value normalized before fingerprinting (lookups match on it) | `NORMALIZATION_VERSION` |

Notes:
- A normalization change makes stored fingerprints stale: data-subject lookup names sources not
  yet rescanned (`awaiting_rescan`). Say so in the spec entry.
- Merge and resolution never lower a reviewer's suppression or raise a finding without evidence.
- The verifier (`PII_VERIFIER_PATH`) is local files only.

Then: [evaluation.md](evaluation.md).
