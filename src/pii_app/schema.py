from typing import Literal

from pydantic import BaseModel, Field, model_validator


class ScanError(Exception):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


class Anchor(BaseModel):
    path: str
    page: int | None = None
    precision: str = "structural"


class Segment(BaseModel):
    id: str
    text: str
    method: str
    anchor: Anchor


class Document(BaseModel):
    segments: list[Segment]
    warnings: list[str] = Field(default_factory=list)


class Detection(BaseModel):
    segment_id: str
    start: int = Field(ge=0)
    end: int = Field(gt=0)
    entity: str
    detector: str
    score: float | None = Field(default=None, ge=0, le=1)
    score_kind: str = "not_scored"
    validation: str = "not_validated"

    @model_validator(mode="after")
    def check_span(self):
        if self.end <= self.start:
            raise ValueError("invalid_span")
        return self


class RegulatoryMapping(BaseModel):
    framework: str
    category: str
    status: str = "candidate_requires_context"
    reason: str
    citation_url: str


class Finding(Detection):
    id: str
    anchor: Anchor
    internal_label: str
    mappings: list[RegulatoryMapping]
    review_status: str = "pending"


class ScanResult(BaseModel):
    schema_version: str = "1.0"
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
