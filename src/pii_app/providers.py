"""Provider factory: the single place where the model backend is selected.

Switch providers by changing environment variables (see README.md) —
extraction, OCR, policy rules, API, and CLI are unaffected.
"""

from .detect import CombinedDetector, Detector, GLiNER2Detector, OpenAIPrivacyDetector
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

    if settings.provider == "openai_privacy_filter":
        return OpenAIPrivacyDetector(settings.model_path, device=settings.device)

    if settings.provider == "gliner2":
        return GLiNER2Detector(settings.model_path)

    if settings.provider == COMBINED:
        return CombinedDetector(
            OpenAIPrivacyDetector(settings.model_path, device=settings.device),
            GLiNER2Detector(settings.gliner2_model_path),
        )

    raise ScanError("unknown_detector_provider")
