---
name: detection-core
description: Reference for changing the detection core of privacy-classifier (extract/, detectors/, resolution/, audit/normalize.py, pipeline.py, transform writers). Use before editing detectors, labels, merge, resolution, normalization or a redaction writer, or when a span, offset or score looks wrong.
---

# Detection core

Category: Library & API Reference. `docs/pii-detection.md` is the end-to-end description; keep
it current. These hold everywhere:

- Offsets are exact, segment-relative Python offsets; never `text.find()` for model entities.
- One loop: `Pipeline.scan_document()` for uploads and scheduled runs.
- Failures raise, never become zero findings; no silent rules-only fallback; no silent
  truncation; zero findings never means safe.

Match what you are changing and read the linked file:

| You are changing | Read |
|---|---|
| A country ID rule, a pack in `detectors/packs/`, a check in `identifiers.py` | [identifier-rules.md](identifier-rules.md) |
| The GLiNER2 adapter, labels, cut-offs, scores, the fine-tuned adapter | [model.md](model.md) |
| `merge.py`, `resolution/`, `audit/normalize.py` | [merge-resolution-normalization.md](merge-resolution-normalization.md) |
| A reader in `extract/` (a format, OCR, archives, streaming) | [extraction.md](extraction.md) |
| A redaction writer in `transform/` | [writers.md](writers.md) |
| Policy, categories, candidate regulations | [policy.md](policy.md) |
| Anything above: the checks and the release gate before you finish | [evaluation.md](evaluation.md) |
