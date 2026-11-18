import os
from dataclasses import dataclass

COMBINED = "openai_privacy_filter+gliner2"
PROVIDERS = {"openai_privacy_filter", "gliner2", COMBINED, "none"}
OCR_ENGINES = {"tesseract", "paddle"}


@dataclass(frozen=True)
class Settings:
    provider: str = "gliner2"  # gap T22: the default model
    model_path: str | None = None
    model_revision: str | None = None
    # Used only by the combined provider (one directory per model).
    gliner2_model_path: str | None = None
    # Checksum manifests (model_manifest.py), one per model directory. Unset:
    # the directory is not checked.
    model_manifest: str | None = None
    gliner2_model_manifest: str | None = None
    # gap T23: GLiNER2 label configuration (model_labels.py). Unset: the built-in labels.
    gliner2_labels_path: str | None = None
    device: str = "cpu"
    ocr: bool = True
    force_pdf_ocr: bool = False
    ocr_lang: str = "eng"  # Tesseract only
    ocr_engine: str = "tesseract"
    # PaddleOCR (PII_OCR_ENGINE=paddle): directory holding one subdirectory per
    # model below. Chosen by bench/ocr: best English + Hindi accuracy measured.
    ocr_model_path: str | None = None
    ocr_det_model: str = "PP-OCRv5_server_det"
    ocr_rec_model: str = "devanagari_PP-OCRv5_mobile_rec"
    dictionary_path: str | None = None
    # Upload scans (UI): encrypted storage root, master key file, and how long
    # originals and redacted outputs are kept before deletion.
    data_dir: str | None = None
    storage_key_file: str | None = None
    retention_days: int = 7
    # Worker limits for one file's extraction, run in a child process.
    file_timeout_seconds: int = 300
    file_memory_mb: int = 2048

    @property
    def model_enabled(self) -> bool:
        return self.provider != "none"


def _required(name: str, provider: str) -> str:
    value = os.getenv(name) or None
    if not value:
        raise ValueError(
            f"{name} must point to the locally downloaded model directory "
            f"when PII_NER_PROVIDER={provider!r}"
        )
    return value


def load_settings() -> Settings:
    provider = os.getenv("PII_NER_PROVIDER", "gliner2").strip().lower()

    if provider not in PROVIDERS:
        raise ValueError(
            f"unknown PII_NER_PROVIDER {provider!r}; expected one of {sorted(PROVIDERS)}"
        )

    model_path = gliner2_model_path = model_manifest = gliner2_model_manifest = None
    model_revision = os.getenv("PII_MODEL_REVISION") or None

    if provider == COMBINED:
        model_path = _required("PII_OPF_MODEL_PATH", provider)
        gliner2_model_path = _required("PII_GLINER2_MODEL_PATH", provider)
        model_manifest = os.getenv("PII_OPF_MODEL_MANIFEST") or None
        gliner2_model_manifest = os.getenv("PII_GLINER2_MODEL_MANIFEST") or None
        # One reference for both checkpoints; a missing pin stays visible.
        model_revision = "+".join(
            os.getenv(name) or "unpinned"
            for name in ("PII_OPF_MODEL_REVISION", "PII_GLINER2_MODEL_REVISION")
        )
    elif provider != "none":
        model_path = _required("PII_MODEL_PATH", provider)
        model_manifest = os.getenv("PII_MODEL_MANIFEST") or None

    ocr_engine = os.getenv("PII_OCR_ENGINE", "tesseract").strip().lower()
    if ocr_engine not in OCR_ENGINES:
        raise ValueError(
            f"unknown PII_OCR_ENGINE {ocr_engine!r}; expected one of {sorted(OCR_ENGINES)}"
        )
    ocr_model_path = os.getenv("PII_OCR_MODEL_PATH") or None
    if ocr_engine == "paddle" and not ocr_model_path:
        raise ValueError(
            "PII_OCR_MODEL_PATH must point to the locally downloaded OCR model "
            "directory when PII_OCR_ENGINE='paddle'"
        )

    retention = os.getenv("PII_RETENTION_DAYS", "7").strip()
    if not retention.isdigit() or int(retention) < 1:
        raise ValueError("PII_RETENTION_DAYS must be a whole number of days, at least 1")

    limits = {}
    for env, field, default in (("PII_FILE_TIMEOUT_SECONDS", "file_timeout_seconds", "300"),
                                ("PII_FILE_MEMORY_MB", "file_memory_mb", "2048")):
        raw = os.getenv(env, default).strip()
        if not raw.isdigit() or int(raw) < 1:
            raise ValueError(f"{env} must be a whole number, at least 1")
        limits[field] = int(raw)

    return Settings(
        provider=provider,
        model_path=model_path,
        model_revision=model_revision,
        gliner2_model_path=gliner2_model_path,
        model_manifest=model_manifest,
        gliner2_model_manifest=gliner2_model_manifest,
        gliner2_labels_path=os.getenv("PII_GLINER2_LABELS_PATH") or None,
        device=os.getenv("PII_DEVICE", "cpu"),
        ocr=os.getenv("PII_OCR", "on") == "on",
        force_pdf_ocr=os.getenv("PII_FORCE_PDF_OCR", "off") == "on",
        ocr_lang=os.getenv("PII_OCR_LANG", "eng"),
        ocr_engine=ocr_engine,
        ocr_model_path=ocr_model_path,
        dictionary_path=os.getenv("PII_DICTIONARY_PATH") or None,
        data_dir=os.getenv("PII_DATA_DIR") or None,
        storage_key_file=os.getenv("PII_STORAGE_KEY_FILE") or None,
        retention_days=int(retention),
        **limits,
    )
