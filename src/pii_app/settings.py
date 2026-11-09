import os
from dataclasses import dataclass

PROVIDERS = {"openai_privacy_filter", "gliner2", "none"}


@dataclass(frozen=True)
class Settings:
    provider: str = "openai_privacy_filter"
    model_path: str | None = None
    model_revision: str | None = None
    device: str = "cpu"
    ocr: bool = True
    force_pdf_ocr: bool = False
    ocr_lang: str = "eng"

    @property
    def model_enabled(self) -> bool:
        return self.provider != "none"


def load_settings() -> Settings:
    provider = os.getenv("PII_NER_PROVIDER", "openai_privacy_filter").strip().lower()

    if provider not in PROVIDERS:
        raise ValueError(
            f"unknown PII_NER_PROVIDER {provider!r}; expected one of {sorted(PROVIDERS)}"
        )

    model_path = os.getenv("PII_MODEL_PATH") or None
    model_enabled = provider != "none"

    if model_enabled and not model_path:
        raise ValueError(
            f"PII_MODEL_PATH must point to the locally downloaded model directory "
            f"when PII_NER_PROVIDER={provider!r}"
        )

    return Settings(
        provider=provider,
        model_path=model_path,
        model_revision=os.getenv("PII_MODEL_REVISION") or None,
        device=os.getenv("PII_DEVICE", "cpu"),
        ocr=os.getenv("PII_OCR", "on") == "on",
        force_pdf_ocr=os.getenv("PII_FORCE_PDF_OCR", "off") == "on",
        ocr_lang=os.getenv("PII_OCR_LANG", "eng"),
    )
