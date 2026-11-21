"""Provider factory: the single place where the model backend is selected.

Switch providers by changing environment variables (see README.md) —
extraction, OCR, policy rules, API, and CLI are unaffected.
"""

from typing import TYPE_CHECKING, Any

from .detectors.detect import Detector, GLiNER2Detector
from .detectors.model_labels import load_labels
from .detectors.model_manifest import verify
from .extract.ocr import PaddleOCREngine, TesseractOCR
from .schema import ScanError
from .settings import Settings

if TYPE_CHECKING:
    from .resolution.resolve import Adjudicator
    from .resolution.verifier import LocalVerifier


def resolve_device(setting: str) -> str:
    """gap T51e (engine plan R-NFR-1): the torch device for the model and the verifier.
    auto: "cuda" when torch sees a CUDA GPU, else "cpu". cuda without one fails explicitly,
    never falling back to the CPU unasked."""
    if setting == "cpu":
        return "cpu"
    import torch

    available = torch.cuda.is_available()
    if setting == "cuda" and not available:
        raise ScanError("device_unavailable")
    return "cuda" if available else "cpu"


def _verify_part(settings: Settings, directory: str, manifest: str | None, missing: str) -> None:
    """gap T52c: an adapter or verifier directory is checked against its manifest. When the
    base model is pinned (PII_MODEL_MANIFEST), one without a manifest is refused: what
    shapes the findings is pinned as a whole or the pin means little."""
    if manifest:
        verify(directory, manifest)
    elif settings.model_manifest:
        raise ScanError(missing)


def build_model_detector(settings: Settings) -> Detector | None:
    """Return the model detector for the configured provider, or None for
    explicit rules-only development mode.

    Failures here are configuration/load errors and must surface explicitly;
    never silently fall back to rules-only mode.
    """
    if not settings.model_enabled:
        return None

    if settings.model_path is None:  # load_settings requires it with a model provider
        raise ScanError("local_model_directory_missing")
    # A model directory that differs from its manifest is never loaded.
    if settings.model_manifest:
        verify(settings.model_path, settings.model_manifest)
    if settings.model_adapter_path:  # gap T52c: nor an adapter that differs from its own
        _verify_part(settings, settings.model_adapter_path, settings.model_adapter_manifest,
                     "adapter_manifest_missing")

    # gap T29: GLiNER2 PII is the only model.
    if settings.provider == "gliner2":
        # gap T23: a configured label file replaces the built-in labels; invalid fails here.
        options: dict[str, Any] = {}
        if settings.gliner2_labels_path:
            options["labels"] = load_labels(settings.gliner2_labels_path)
        if settings.model_adapter_path:  # gap T28c
            options["adapter_path"] = settings.model_adapter_path
        return GLiNER2Detector(settings.model_path, device=resolve_device(settings.device),
                               **options)

    raise ScanError("unknown_detector_provider")


def build_verifier(settings: Settings) -> "LocalVerifier | None":
    """gap T28d: the local verifier from PII_VERIFIER_PATH, or None. It settles only the
    model's review-band findings, so it needs a model; set without one, it is refused
    rather than ignored. A directory that does not load fails here."""
    if not settings.verifier_path:
        return None
    if not settings.model_enabled:
        raise ScanError("verifier_needs_a_model")
    from .resolution.verifier import LocalVerifier

    _verify_part(settings, settings.verifier_path, settings.verifier_manifest,
                 "verifier_manifest_missing")  # gap T52c
    return LocalVerifier(settings.verifier_path, device=resolve_device(settings.device))


def allow_adjudicator(adjudicator: "Adjudicator", settings: Settings) -> "Adjudicator":
    """gap T49 (engine plan R-DET-10): an adjudicator is wired only when the setting is on
    and its endpoint is in the allowlist, matched exactly. Checked once, before any scan."""
    if not settings.external_adjudicator:
        raise ScanError("external_adjudicator_off")
    if adjudicator.endpoint not in settings.external_adjudicator_allowlist:
        raise ScanError("adjudicator_endpoint_not_allowlisted")
    return adjudicator


def build_adjudicator(settings: Settings) -> "Adjudicator | None":
    """gap T49: the external adjudicator is a plug-in interface only (the engine plan's
    acceptance: no implementation, never on by default). Off: None, and nothing leaves the process (R-NFR-2).
    On: refused at startup, as the fpe style is refused (gap T43), rather than ignored."""
    if not settings.external_adjudicator:
        return None
    raise ScanError("external_adjudicator_not_implemented")


def build_ocr_engine(settings: Settings) -> PaddleOCREngine | TesseractOCR | None:
    """Return the configured OCR engine, or None when OCR is off. A missing or
    unloadable PaddleOCR model fails here; it never falls back to Tesseract."""
    if not settings.ocr:
        return None
    if settings.ocr_engine == "paddle":
        if settings.ocr_model_path is None:  # load_settings requires it for paddle
            raise ScanError("ocr_model_unavailable")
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
    from .detectors.dictionary import load_dictionary

    return [load_dictionary(settings.dictionary_path)]
