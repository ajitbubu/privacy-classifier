from uuid import uuid4

from .detect import Detector, RuleDetector
from .extract import extract
from .policy import POLICY_VERSION, classify
from .schema import Finding, ScanError, ScanResult


class Pipeline:
    """Orchestrates extraction -> detection -> classification.

    ``model_detector`` is optional; rules-only mode is an explicit choice
    (PII_NER_PROVIDER=none), never a silent fallback.
    """

    def __init__(
        self,
        model_detector: Detector | None = None,
        model_revision: str | None = None,
    ):
        self.detectors: list[Detector] = [RuleDetector()]
        self.model_reference = None

        if model_detector is not None:
            self.detectors.append(model_detector)
            # Record which checkpoint produced the findings; make a missing pin visible.
            name = getattr(model_detector, "name", None)
            self.model_reference = f"{name}@{model_revision or 'unpinned'}"

    def scan(
        self,
        data: bytes,
        filename: str,
        *,
        ocr: bool = True,
        force_pdf_ocr: bool = False,
        ocr_lang: str = "eng",
    ) -> ScanResult:
        document = extract(
            data,
            filename,
            ocr=ocr,
            force_pdf_ocr=force_pdf_ocr,
            ocr_lang=ocr_lang,
        )

        findings: list[Finding] = []
        seen: set[tuple] = set()

        for segment in document.segments:
            for detector in self.detectors:
                for detection in detector.detect(segment):
                    if (
                        detection.segment_id != segment.id
                        or not 0 <= detection.start < detection.end <= len(segment.text)
                    ):
                        raise ScanError("invalid_detector_span")

                    key = (
                        detection.segment_id,
                        detection.start,
                        detection.end,
                        detection.entity,
                        detection.detector,
                    )
                    if key in seen:
                        continue
                    seen.add(key)

                    label, mappings = classify(detection.entity)

                    findings.append(
                        Finding(
                            **detection.model_dump(),
                            id=str(uuid4()),
                            anchor=segment.anchor,
                            internal_label=label,
                            mappings=mappings,
                        )
                    )

                    if len(findings) > 5000:
                        raise ScanError("finding_limit_exceeded")

        notes = [
            *document.warnings,
            "Coverage is incomplete; zero findings does not mean no personal data.",
            "No comprehensive special-category, handwriting, biometric, or "
            "global identifier detection is implemented.",
            "Locations are page/structure and text offsets, not visual redaction boxes.",
        ]

        mode = "rules_plus_model" if len(self.detectors) > 1 else "rules_only"
        if mode == "rules_only":
            notes.append(
                "Rules-only mode: names, free-form addresses, and contextual PII "
                "are not comprehensively detected."
            )

        if any(item.internal_label == "RESTRICTED" for item in findings):
            label = "RESTRICTED"
        elif findings:
            label = "CONFIDENTIAL"
        else:
            label = "UNDETERMINED"

        return ScanResult(
            scan_id=str(uuid4()),
            policy_version=POLICY_VERSION,
            detection_mode=mode,
            model_reference=self.model_reference,
            internal_label=label,
            segment_count=len(document.segments),
            finding_count=len(findings),
            warnings=notes,
            findings=findings,
        )
