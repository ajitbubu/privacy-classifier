import os
from dataclasses import dataclass

COMBINED = "openai_privacy_filter+gliner2"
PROVIDERS = {"openai_privacy_filter", "gliner2", COMBINED, "none"}


@dataclass(frozen=True)
class Settings:
    provider: str = "openai_privacy_filter"
    model_path: str | None = None
    model_revision: str | None = None
    # Used only by the combined provider (one directory per model).
    gliner2_model_path: str | None = None
    device: str = "cpu"
    ocr: bool = True
    force_pdf_ocr: bool = False
    ocr_lang: str = "eng"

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
    provider = os.getenv("PII_NER_PROVIDER", "openai_privacy_filter").strip().lower()

    if provider not in PROVIDERS:
        raise ValueError(
            f"unknown PII_NER_PROVIDER {provider!r}; expected one of {sorted(PROVIDERS)}"
        )

    model_path = gliner2_model_path = None
    model_revision = os.getenv("PII_MODEL_REVISION") or None

    if provider == COMBINED:
        model_path = _required("PII_OPF_MODEL_PATH", provider)
        gliner2_model_path = _required("PII_GLINER2_MODEL_PATH", provider)
        # One reference for both checkpoints; a missing pin stays visible.
        model_revision = "+".join(
            os.getenv(name) or "unpinned"
            for name in ("PII_OPF_MODEL_REVISION", "PII_GLINER2_MODEL_REVISION")
        )
    elif provider != "none":
        model_path = _required("PII_MODEL_PATH", provider)

    return Settings(
        provider=provider,
        model_path=model_path,
        model_revision=model_revision,
        gliner2_model_path=gliner2_model_path,
        device=os.getenv("PII_DEVICE", "cpu"),
        ocr=os.getenv("PII_OCR", "on") == "on",
        force_pdf_ocr=os.getenv("PII_FORCE_PDF_OCR", "off") == "on",
        ocr_lang=os.getenv("PII_OCR_LANG", "eng"),
    )
