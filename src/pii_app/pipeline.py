import copy
from collections.abc import Callable
from typing import Any
from uuid import uuid4

from .audit.shape import shape
from .detectors.detect import Detector, RuleDetector
from .detectors.merge import merge
from .detectors.sensitive import SensitiveTermDetector
from .extract.core import extract
from .policy.policy import POLICY_VERSION, classify, document_notes
from .resolution.resolve import Adjudicator, Verifier, resolve_document
from .schema import (
    Document,
    Finding,
    Fingerprint,
    ScanError,
    ScanResult,
    Segment,
    StoredFinding,
)

# (entity, raw value) -> Fingerprint. The raw value never leaves scan_document.
Fingerprinter = Callable[[str, str], Fingerprint]

MAX_FINDINGS_PER_DOCUMENT = 5000

_PUBLIC_FIELDS = set(Finding.model_fields)


def structural_path(segment: Segment, start: int, end: int) -> str:
    """Stable location of a span: the segment's structure plus the field(s) the
    span overlaps. One field -> 'table/field'; several -> 'table/{a+b}' sorted.
    Unstructured text has no structure, so the location is the asset itself ('')."""
    fields = sorted({name for s, e, name in segment.field_spans if s < end and start < e})
    if not fields:
        return segment.structure
    joined = fields[0] if len(fields) == 1 else "{" + "+".join(fields) + "}"
    return f"{segment.structure}/{joined}" if segment.structure else joined


class Pipeline:
    """Orchestrates extraction -> detection -> classification.

    ``model_detector`` is optional; rules-only mode is an explicit choice
    (PII_NER_PROVIDER=none), never a silent fallback.
    """

    def __init__(
        self,
        model_detector: Detector | None = None,
        model_revision: str | None = None,
        extra_detectors: list[Detector] | tuple[Detector, ...] = (),
        ocr_engine: Any = None,
        verifier: Verifier | None = None,
        adjudicator: Adjudicator | None = None,
    ):
        # gap T25: a local model for review-band findings; None skips that step.
        self.verifier = verifier
        # gap T49: an external adjudicator after the verifier; None (the default) skips it.
        self.adjudicator = adjudicator
        # gap T37: the data types this scan keeps, for the merge step (None: all).
        self.selected: set[str] | None = None
        # Configured OCR engine (providers.build_ocr_engine); None = Tesseract
        # with the scan's ocr_lang.
        self.ocr_engine = ocr_engine
        # Rules, then configured extras (user dictionary), then the model.
        self.detectors: list[Detector] = [
            RuleDetector(), SensitiveTermDetector(), *extra_detectors,
        ]
        self.model_reference = None

        if model_detector is not None:
            self.detectors.append(model_detector)
            # Record which checkpoint produced the findings; make a missing pin visible.
            name = getattr(model_detector, "name", None)
            self.model_reference = f"{name}@{model_revision or 'unpinned'}"

    def with_broad_rules(self) -> "Pipeline":
        """This pipeline at the Broad level (see RuleDetector.broad), for one scan."""
        scoped = copy.copy(self)
        scoped.detectors = [RuleDetector(broad=True) if isinstance(d, RuleDetector) else d
                            for d in self.detectors]
        return scoped

    def with_selection(self, selected: set[str] | None) -> "Pipeline":
        """This pipeline for one scan that keeps only these data types (gap T37)."""
        scoped = copy.copy(self)
        scoped.selected = selected
        return scoped

    def with_detectors(self, extra: list[Detector]) -> "Pipeline":
        """This pipeline with more detectors, for one scan (its custom data
        types). The model and the other detectors are shared, not loaded again."""
        scoped = copy.copy(self)
        scoped.detectors = [*self.detectors, *extra]
        return scoped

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
            ocr_engine=self.ocr_engine,
        )
        findings = [
            Finding(**item.model_dump(include=_PUBLIC_FIELDS))
            for item in self.scan_document(document)
        ]
        return self._result(document, findings)

    def scan_document(
        self,
        document: Document,
        fingerprinter: Fingerprinter | None = None,
    ) -> list[StoredFinding]:
        """Run every detector over every segment. The single detection loop for
        uploads and scheduled runs. With a fingerprinter, each finding carries a
        keyed hash of its value; the value itself is never returned. More than
        MAX_FINDINGS_PER_DOCUMENT findings fails (finding_limit_exceeded)."""
        return self._detect(document, fingerprinter, per_segment=False)

    def _detect(
        self,
        document: Document,
        fingerprinter: Fingerprinter | None,
        *,
        per_segment: bool,
        resolve: bool = True,
    ) -> list[StoredFinding]:
        findings: list[StoredFinding] = []
        seen: set[tuple[Any, ...]] = set()

        for segment in document.segments:
            in_segment = 0
            detections = []
            for detector in self.detectors:
                for detection in detector.detect(segment):
                    if (
                        detection.segment_id != segment.id
                        or not 0 <= detection.start < detection.end <= len(segment.text)
                    ):
                        raise ScanError("invalid_detector_span")

                    # A span entirely inside a column header is reported once,
                    # from the header row, not again on every data row.
                    if any(
                        start <= detection.start and detection.end <= end
                        for start, end in segment.label_spans
                    ):
                        continue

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
                    detections.append(detection)

            # gap T24: where a model finding overlaps another of the same entity, one is kept.
            for detection in merge(detections, self.selected):
                label, mappings = classify(detection.entity)
                fingerprint = value_shape = None
                if fingerprinter is not None:
                    value = segment.text[detection.start:detection.end]
                    fingerprint = fingerprinter(detection.entity, value)
                    # web K8: only the value-free shape is kept beside the fingerprint.
                    value_shape = shape(value, detection.entity)
                    del value

                findings.append(
                    StoredFinding(
                        **detection.model_dump(),
                        id=str(uuid4()),
                        anchor=segment.anchor,
                        internal_label=label,
                        mappings=mappings,
                        structural_path=structural_path(
                            segment, detection.start, detection.end
                        ),
                        fingerprint=fingerprint,
                        record_identity=segment.record_identity,
                        shape=value_shape,
                    )
                )

                in_segment += 1
                if (in_segment if per_segment else len(findings)) > MAX_FINDINGS_PER_DOCUMENT:
                    raise ScanError("finding_limit_exceeded")

        if not resolve:
            return findings
        # gap T25: settle the model findings still in the review band.
        return resolve_document(findings, document.segments, self.verifier,
                                adjudicator=self.adjudicator)

    def scan_document_split(
        self,
        document: Document,
        fingerprinter: Fingerprinter | None = None,
    ) -> list[StoredFinding]:
        """scan_document for results that are stored, not returned in one
        response (worker, scheduled runs, the re-scan of a redacted copy). The
        limit applies to each segment instead of the whole document, so a CSV
        with a value in every short row is stored in full, and every detector
        runs over each segment once. Nothing is dropped: one segment over the
        limit still fails explicitly."""
        return self._detect(document, fingerprinter, per_segment=True)

    def scan_table(
        self,
        documents: list[Document],
        fingerprinter: Fingerprinter | None,
        profile: dict[str, dict[str, Any]],
    ) -> tuple[list[StoredFinding], dict[str, list[str]]]:
        """scan_document_split for a database table's documents, with the column classifier
        (gap T46): every document is detected first, the columns are labelled from what was
        settled, and then the review band is resolved with those labels as a prior.
        Returns (findings, column labels)."""
        detected = self._detect_table(documents, fingerprinter)
        labels = self._column_labels(detected, profile)
        return self._resolve_table(detected, labels), labels

    def table_labels(self, documents: list[Document], fingerprinter: Fingerprinter | None,
                     profile: dict[str, dict[str, Any]]) -> dict[str, list[str]]:
        """gap T115: the column labels of a sample of a table read in parts."""
        return self._column_labels(self._detect_table(documents, fingerprinter), profile)

    def scan_table_part(self, documents: list[Document], fingerprinter: Fingerprinter | None,
                        labels: dict[str, list[str]]) -> list[StoredFinding]:
        """gap T115: one part of a table read in parts, resolved with the sample's labels."""
        return self._resolve_table(self._detect_table(documents, fingerprinter), labels)

    def _detect_table(self, documents: list[Document], fingerprinter: Fingerprinter | None
                      ) -> list[tuple[Document, list[StoredFinding]]]:
        return [(document, self._detect(document, fingerprinter, per_segment=True,
                                        resolve=False)) for document in documents]

    @staticmethod
    def _column_labels(detected: list[tuple[Document, list[StoredFinding]]],
                       profile: dict[str, dict[str, Any]]) -> dict[str, list[str]]:
        from .resolution.columns import classify_columns
        from .resolution.resolve import _settled

        return classify_columns([item for _, found in detected for item in found], profile,
                                _settled)

    def _resolve_table(self, detected: list[tuple[Document, list[StoredFinding]]],
                       labels: dict[str, list[str]]) -> list[StoredFinding]:
        findings: list[StoredFinding] = []
        for document, found in detected:
            findings.extend(resolve_document(found, document.segments, self.verifier, labels,
                                             self.adjudicator))
        return findings

    def _result(self, document: Document, findings: list[Finding]) -> ScanResult:
        notes = [
            *document.warnings,
            "Coverage is incomplete; zero findings does not mean no personal data.",
            "Special-category detection is keyword-based (plus GLiNER2 labels when "
            "configured) and not comprehensive. Handwriting, faces and other images, "
            "and many national identifiers are not detected.",
            *document_notes({item.entity for item in findings}),
            "Locations are page/structure and text offsets, not visual redaction boxes.",
        ]

        mode = "rules_plus_model" if self.model_reference else "rules_only"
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
