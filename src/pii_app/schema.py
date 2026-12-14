from typing import Literal

from pydantic import BaseModel, Field, computed_field, model_validator


class ScanError(Exception):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


class Anchor(BaseModel):
    path: str
    page: int | None = None
    precision: str = "structural"


class RecordIdentity(BaseModel):
    """Keyed, value-free identity for one structured source record."""

    key_id: str
    digest: str
    retired: dict[str, str] = Field(default_factory=dict)


class Segment(BaseModel):
    id: str
    text: str
    method: str
    anchor: Anchor
    # Spans of extractor-added context (spreadsheet column headers written as
    # "Header: value"). They help detectors but are not findings themselves.
    label_spans: list[tuple[int, int]] = Field(default_factory=list)
    # Structured sources only: the table/record this segment belongs to, and
    # (start, end, field name) for each field's text inside the segment. Used to
    # give a finding a stable location that never includes row numbers.
    structure: str = ""
    field_spans: list[tuple[int, int, str]] = Field(default_factory=list)
    record_identity: RecordIdentity | None = None


class Skip(BaseModel):
    """A part of a file that extraction did not read (ui eng D25: Partly Scanned).
    Locations are structural (pdf/page/3, eml/attachment/2), never names."""

    code: str  # page_without_text_ocr_off | attachment_type_not_scanned | attachment_failed
    locus: str
    detail: str | None = None  # e.g. the attachment's own failure code


class ArchiveMember(BaseModel):
    """web W19 (PRD U7): one file inside an archive, for its row: where it is (zip/3, or
    zip/3/zip/1 when nested), its name inside the archive, type, size and how it went."""

    locus: str
    name: str
    extension: str
    size: int
    status: str  # scanned | skipped | failed
    code: str | None = None


class Document(BaseModel):
    segments: list[Segment]
    warnings: list[str] = Field(default_factory=list)
    skipped: list[Skip] = Field(default_factory=list)
    member: ArchiveMember | None = None  # web W19: the archive member this document came from


def resolved_by(validation: str) -> str | None:
    """What settled a finding (gap T51a; engine plan R-DET-11), from its validation code:
    threshold (the model at or above its label's threshold), context (keywords, repetition,
    or the column prior: resolve.py steps 1-2b), verifier, policy (the uncertainty policy),
    rule (a rules or dictionary detector's evidence: not in the plan's list, which covers
    model spans). None while a finding still needs review. "human" is recorded where a
    person decides (a false-positive mark: jobs/report.py)."""
    if "review" in validation or "failed" in validation:
        return None
    if validation == "model_candidate":
        return "threshold"
    if validation.startswith("model_candidate_accepted_by_"):
        how = validation.rsplit("_", 1)[1]
        return "context" if how in ("context", "column") else how
    return "rule"


class Detection(BaseModel):
    segment_id: str
    start: int = Field(ge=0)
    end: int = Field(gt=0)
    entity: str
    detector: str
    score: float | None = Field(default=None, ge=0, le=1)
    score_kind: str = "not_scored"
    validation: str = "not_validated"

    # gap T51a (engine plan R-DET-11): what settled the span, read from its validation code.
    @computed_field  # type: ignore[prop-decorator]
    @property
    def resolved_by(self) -> str | None:
        return resolved_by(self.validation)

    @model_validator(mode="after")
    def check_span(self) -> "Detection":
        if self.end <= self.start:
            raise ValueError("invalid_span")
        return self


class RegulatoryMapping(BaseModel):
    framework: str
    category: str
    status: str = "candidate_requires_context"
    reason: str
    citation_url: str
    # False when the URL could not be confirmed to load the official text, and no legal review
    # of the framework covers this policy version (gap T70).
    citation_verified: bool = True
    # gap T70: a recorded sign-off covers this framework in this policy version (policy/reviews.py)
    legally_reviewed: bool = False
    reviewed_on: str | None = None


class Finding(Detection):
    id: str
    anchor: Anchor
    internal_label: str
    mappings: list[RegulatoryMapping]
    review_status: str = "pending"


class Fingerprint(BaseModel):
    """Keyed hash of a normalized detected value. Never contains the value."""

    key_id: str
    normalization_version: str
    digest: str
    # Digests under retired keys still referenced by stored rows, keyed by
    # key_id. Used within a run to match and migrate rows; never persisted.
    retired: dict[str, str] = Field(default_factory=dict)


class StoredFinding(Finding):
    """Internal finding for scheduled runs. Not part of the public API: scan()
    projects these to Finding, so ScanResult's schema is unchanged."""

    structural_path: str = ""
    fingerprint: Fingerprint | None = None
    record_identity: RecordIdentity | None = None
    # web K8: the value's shape (audit/shape.py), set with the fingerprint; never public.
    shape: str | None = None


class ScanResult(BaseModel):
    schema_version: str = "1.2"  # 1.1: findings carry resolved_by (gap T51a); 1.2: mappings carry
    # legally_reviewed and reviewed_on (gap T70); both additive
    scan_id: str
    status: Literal["needs_review"] = "needs_review"
    policy_version: str
    detection_mode: str
    model_reference: str | None = None
    internal_label: str
    segment_count: int
    finding_count: int
    coverage_complete: bool = False
    warnings: list[str]
    findings: list[Finding]
    notice: str = (
        "Discovery aid only. Not a legal determination, anonymization result, "
        "or safe-to-share certificate. Raw detected values are omitted."
    )
