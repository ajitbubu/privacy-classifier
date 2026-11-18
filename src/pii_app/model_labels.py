"""GLiNER2 label configuration (gap T23): which labels the model is asked for, the
entity each becomes, and the score cut-offs per label.

    version: 1
    labels:
      - label: passport_number        # the text the model is prompted with
        entity: PASSPORT              # an entity in policy.ENTITY_TRAITS
        threshold: 0.40               # at or above: reported
        review_threshold: 0.25        # from here up to threshold: reported for review
        description: "..."            # optional; passed to the model with the label
        trained: true                 # false: outside the model's training labels

Set PII_GLINER2_LABELS_PATH to use a file; unset, the built-in labels apply. An
invalid file fails at start. Scores are not calibrated probabilities: the built-in
cut-offs are starting points, not measured ones.
"""

import hashlib
import json
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from .normalize import RULES as NORMALIZATION_RULES
from .policy import ENTITY_TRAITS, RESTRICTED
from .schema import ScanError

# Built-in cut-offs (threshold, review_threshold).
HIGH_RISK = (0.40, 0.25)   # the entity is RESTRICTED in policy.py
OTHER = (0.55, 0.35)
# Labels outside the training set: scores unmeasured, so no review band below 0.50.
UNTRAINED = (0.50, 0.50)


class ModelLabel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    label: str = Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")
    entity: str
    threshold: float = Field(ge=0, le=1)
    review_threshold: float = Field(ge=0, le=1)
    description: str | None = Field(default=None, min_length=1, max_length=300)
    trained: bool = True

    @model_validator(mode="after")
    def _consistent(self):
        if self.review_threshold > self.threshold:
            raise ValueError("review_threshold above threshold")
        # A finding of an entity with no policy or normalization rule fails later, mid-scan.
        if self.entity not in ENTITY_TRAITS or self.entity not in NORMALIZATION_RULES:
            raise ValueError("unknown entity")
        return self


class LabelFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: Literal[1]
    labels: list[ModelLabel] = Field(min_length=1, max_length=200)

    @model_validator(mode="after")
    def _unique(self):
        if len({item.label for item in self.labels}) != len(self.labels):
            raise ValueError("duplicate label")
        return self


def default_labels(trained: dict[str, str], untrained: dict[str, str]) -> tuple[ModelLabel, ...]:
    """The built-in configuration for the given label -> entity maps."""
    def build(label: str, entity: str, is_trained: bool) -> ModelLabel:
        cut = UNTRAINED if not is_trained else HIGH_RISK if entity in RESTRICTED else OTHER
        return ModelLabel(label=label, entity=entity, threshold=cut[0],
                          review_threshold=cut[1], trained=is_trained)

    return (*(build(label, entity, True) for label, entity in trained.items()),
            *(build(label, entity, False) for label, entity in untrained.items()))


def load_labels(path: str) -> tuple[ModelLabel, ...]:
    try:
        raw = yaml.safe_load(Path(path).read_bytes())
    except OSError:
        raise ScanError("model_labels_file_unreadable") from None
    except yaml.YAMLError:
        raise ScanError("model_labels_not_yaml") from None
    try:
        return tuple(LabelFile.model_validate(raw).labels)
    except ValidationError:
        raise ScanError("model_labels_invalid") from None


def labels_hash(labels: tuple[ModelLabel, ...]) -> str:
    """Identity of a configuration: part of the detector name, so a change forces rescans."""
    content = json.dumps([item.model_dump() for item in labels], sort_keys=True)
    return hashlib.sha256(content.encode("utf-8")).hexdigest()
