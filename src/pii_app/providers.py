"""Provider factory: the single place where the model backend is selected.

Switch providers by changing environment variables (see README.md) —
extraction, OCR, policy rules, API, and CLI are unaffected.
"""

from .detect import CombinedDetector, Detector, GLiNER2Detector, OpenAIPrivacyDetector
from .model_labels import load_labels
from .model_manifest import verify
from .ocr import PaddleOCREngine, TesseractOCR
from .schema import ScanError
from .settings import COMBINED, Settings


def build_model_detector(settings: Settings) -> Detector | None:
    """Return the model detector for the configured provider, or None for
    explicit rules-only development mode.

    Failures here are configuration/load errors and must surface explicitly;
    never silently fall back to rules-only mode.
    """
    if not settings.model_enabled:
        return None

    # A model directory that differs from its manifest is never loaded.
    for directory, manifest in ((settings.model_path, settings.model_manifest),
                                (settings.gliner2_model_path, settings.gliner2_model_manifest)):
        if manifest:
            verify(directory, manifest)

    if settings.provider == "openai_privacy_filter":
        return OpenAIPrivacyDetector(settings.model_path, device=settings.device)

    # gap T23: a configured label file replaces the built-in labels; invalid fails here.
    labels = {}
    if settings.gliner2_labels_path and "gliner2" in settings.provider:
        labels = {"labels": load_labels(settings.gliner2_labels_path)}

    if settings.provider == "gliner2":
        return GLiNER2Detector(settings.model_path, **labels)

    if settings.provider == COMBINED:
        return CombinedDetector(
            OpenAIPrivacyDetector(settings.model_path, device=settings.device),
            GLiNER2Detector(settings.gliner2_model_path, **labels),
        )

    raise ScanError("unknown_detector_provider")


def build_ocr_engine(settings: Settings):
    """Return the configured OCR engine, or None when OCR is off. A missing or
    unloadable PaddleOCR model fails here; it never falls back to Tesseract."""
    if not settings.ocr:
        return None
    if settings.ocr_engine == "paddle":
        return PaddleOCREngine(
            settings.ocr_model_path, settings.ocr_det_model, settings.ocr_rec_model
        )
    if settings.ocr_engine == "tesseract":
        return TesseractOCR(settings.ocr_lang)
    raise ScanError("unknown_ocr_engine")


def build_extra_detectors(settings: Settings) -> list[Detector]:
    """User dictionary, when configured. An invalid file fails explicitly."""
    if not settings.dictionary_path:
        return []
    from .dictionary import load_dictionary

    return [load_dictionary(settings.dictionary_path)]
