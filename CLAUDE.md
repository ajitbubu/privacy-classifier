# Privacy Classifier

## Purpose
Local-first document PII discovery and candidate regulatory classification.
This is not a compliance certification or anonymization service.

## Current architecture
- extract.py: bytes -> canonical document segments (TXT/PDF/DOCX/CSV/XLSX/images + OCR)
- ocr.py: OCR engines (Tesseract default; PaddleOCR via PII_OCR_ENGINE=paddle, local models only)
- detect.py: rule detector + model adapters (OpenAIPrivacyDetector default, GLiNER2Detector alternative)
- identifiers.py: country ID rules (format + checksum + nearby label)
- sensitive.py: special/sensitive-category keyword detector
- settings.py: environment-based configuration (PII_NER_PROVIDER, PII_MODEL_PATH, ...)
- providers.py: provider factory — the single model-selection point
- policy.py: entity -> candidate mappings and internal labels
- pipeline.py: orchestration, span validation, provenance, result assembly
- api.py: authenticated local development REST interface
- cli.py: local file scanner
- schema.py: public contracts

## Commands
- Install: python -m pip install -e ".[dev,opf]"
- Tests (no model): pytest
- Lint: ruff check .
- API: uvicorn pii_app.api:app --host 127.0.0.1 --no-access-log
- Integration tests (after provisioning the model):
  PII_NER_PROVIDER=openai_privacy_filter PII_MODEL_PATH=... pytest tests/test_model_integration.py

## Model policy
- Default provider: openai/privacy-filter (Apache 2.0, self-hosted, no OpenAI API).
- Alternative: GLiNER2 via PII_NER_PROVIDER=gliner2.
- Model selection happens ONLY in providers.py/settings.py via env vars.
- Model assets load local_files_only=True; scanning must never download.
- Provisioning (download) and inference are separate operations.

## Non-negotiable rules
- Never read or upload real customer documents.
- Never inspect .env, models/, uploads/, private-data/, or scan-results/.
- Never add external/hosted inference calls without explicit approval.
- Never log document text, matched values, filenames, tokens, or model inputs.
- Never return raw matched values by default.
- Preserve exact segment-relative Python character offsets.
- Never use text.find() to reconstruct model-returned entity locations.
- A detector or model failure must fail explicitly, never become zero findings.
- Never silently fall back to rules-only mode when a model is configured.
- Zero findings must never imply PUBLIC, compliant, anonymous, or safe to share.
- Keep detection, legal mapping, and internal classification separate.
- Do not map OPF's broad categories to finer subtypes (private_date != date of
  birth; account_number != SSN/bank account) without added evidence.
- Do not label generic identifiers as GDPR Article 9 data.
- Do not claim HIPAA applicability from health-related text alone.
- Do not silently truncate files, extracted text, or model inputs.
- Treat model scores as uncalibrated unless calibration is measured.
- Every behavior change requires regression tests.
- Do not claim tests passed unless they were actually run.

## Change workflow
1. Read the relevant module and tests.
2. State the proposed change and security implications.
3. Implement one bounded change.
4. Add or update regression tests.
5. Run pytest and ruff check .
6. Report changed files, test results, and remaining limitations.

## Production gaps
- Ingress authentication and upload-body limits
- Isolated parser/OCR workers with enforced deadlines and memory limits
- Persistent review workflow and authorization
- Model revision and artifact checksum manifest
- Evaluation corpus and release gates
- Visual coordinates and verified redaction
- Policy versioning with legal review
