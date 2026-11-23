"""The policy file (gap T44; engine plan R-POL-1, R-POL-5, §6.1): which action each finding
gets, decided by first-match rules.

    version: 1
    default_action: redact          # when no rule matches (default: redact)
    rules:
      - match: { label: PAYMENT_CARD }
        action: mask
        params: { keep_last: 4 }
      - match: { label: EMAIL, source_type: sql }
        action: pseudonymize
      - match: { category: cred }
        action: redact
      - match: { label: PERSON, jurisdiction: GDPR }
        action: pseudonymize

Matching keys, all optional, all must hold: `label` (a data type id, e.g. EMAIL), `category`
(the catalog's: pi, phi, pfi, sens, oid, cred), `risk_tier` (RESTRICTED or CONFIDENTIAL, as
policy.classify gives), `source_type` (file, sql, s3, sftp, sharepoint; `postgres` means sql)
and `jurisdiction` (the run's jurisdiction, from the job or the command, e.g. GDPR).

Actions and the redaction style each writes (user decision 2026-11-18):
  redact        Label: [EMAIL ADDRESS]; params brackets (square, angle, curly), case (upper, title)
  mask          Asterisks; params mask_char (*, X, #), fixed_length (true: always 8). With
                keep_last or keep_first (1-6): Partial Mask instead, asterisks only
  hash, pseudonymize   the keyed styles (PII_PSEUDONYM_KEY_FILE); no params
  tokenize      the vault (gap T26c); no params
  generalize    the year of a date, an age range, ...; params granularity: year (documents what
                dates get; other types get their own coarser form)
  allow         nothing is changed: the value is kept
  fpe           refused: format-preserving encryption is an interface only (gap T43)
Parameters this product cannot honour (a template, a pseudonym format) refuse the file when
it loads; nothing is ignored. Only codes and field names are reported, never values.

Used by the command-line paths: transformed SQL copies (`transform: policy:`) and folder
redaction (gap T45). Upload scans keep their Redaction Style page and saved policies.
"""

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from .catalog import DATA_TYPES, build_catalog, is_data_type
from .policy import classify

# A run's jurisdiction, as job files, policy rules and the commands take it (GDPR, DPDP_INDIA).
JURISDICTION_PATTERN = r"^[A-Z][A-Z0-9_]{0,31}$"
ACTIONS = ("redact", "mask", "hash", "pseudonymize", "tokenize", "generalize", "allow", "fpe")
SOURCE_TYPES = ("file", "sql", "s3", "sftp", "sharepoint")
_SOURCE_ALIASES = {"postgres": "sql"}
_PARAMS = {
    "redact": {"brackets", "case"},
    "mask": {"mask_char", "fixed_length", "keep_last", "keep_first"},
    "generalize": {"granularity"},
}


class PolicyError(Exception):
    """A fixed code and the fields at fault; never a value."""

    def __init__(self, code: str, fields: list[str] | None = None):
        self.code = code
        self.fields = fields or []
        super().__init__(code)


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Match(_Strict):
    label: str | None = None
    category: str | None = None
    risk_tier: Literal["RESTRICTED", "CONFIDENTIAL"] | None = None
    source_type: str | None = None
    jurisdiction: str | None = Field(default=None, pattern=JURISDICTION_PATTERN)

    @model_validator(mode="after")
    def _known(self) -> "Match":
        if self.label is not None and not is_data_type(self.label):
            raise ValueError("unknown data type")
        if self.category is not None and self.category not in _categories():
            raise ValueError("unknown category")
        if self.source_type is not None:
            self.source_type = _SOURCE_ALIASES.get(self.source_type, self.source_type)
            if self.source_type not in SOURCE_TYPES:
                raise ValueError("unknown source type")
        return self


class Rule(_Strict):
    match: Match = Field(default_factory=Match)
    action: Literal[ACTIONS]  # type: ignore[valid-type]
    params: dict[str, Any] = Field(default_factory=dict)


class PolicyFile(_Strict):
    version: Literal[1]
    default_action: Literal[ACTIONS] = "redact"  # type: ignore[valid-type]
    default_params: dict[str, Any] = Field(default_factory=dict)
    rules: list[Rule] = Field(default_factory=list, max_length=500)


def _categories() -> set[str]:
    return {item["id"] for item in build_catalog()["categories"]}


@dataclass(frozen=True)
class Action:
    """What one finding gets: the policy's action, the redaction style it writes (None for
    allow: the value is kept) and that style's options (redact.style_options format)."""

    action: str
    style: str | None
    options: dict[str, Any]


def _action(action: str, params: dict[str, Any], where: str) -> Action:
    """The style and options for an action, or PolicyError naming `where`."""
    unknown = set(params) - _PARAMS.get(action, set())
    if unknown:
        raise PolicyError("policy_param_not_supported", [f"{where}.params.{n}" for n in sorted(unknown)])
    if action == "fpe":
        raise PolicyError("style_not_implemented", [f"{where}.action"])
    if action == "allow":
        return Action(action, None, {})
    if action == "redact":
        options: dict[str, Any] = {}
        if "brackets" in params:
            options["label_brackets"] = params["brackets"]
        if "case" in params:
            options["label_case"] = params["case"]
        return Action(action, "label", options)
    if action == "mask":
        keep = [name for name in ("keep_last", "keep_first") if name in params]
        if len(keep) > 1 or (keep and (set(params) - set(keep)) - {"mask_char"}) or (
                keep and params.get("mask_char", "*") != "*"):
            raise PolicyError("policy_param_not_supported", [f"{where}.params"])
        if keep:
            return Action(action, "partial", {"partial_keep": params[keep[0]],
                                              "partial_side": "end" if keep[0] == "keep_last" else "start"})
        options = {}
        if "mask_char" in params:
            options["asterisk_char"] = params["mask_char"]
        if "fixed_length" in params:
            options["asterisk_fixed"] = params["fixed_length"]
        return Action(action, "asterisks", options)
    if action == "generalize" and params.get("granularity", "year") != "year":
        raise PolicyError("policy_param_not_supported", [f"{where}.params.granularity"])
    return Action(action, action, {})  # hash, pseudonymize, tokenize, generalize: same name


class Policy:
    def __init__(self, document: PolicyFile):
        from ..transform.redact import RedactionError, style_options

        self.document = document
        self._rules: list[tuple[Match, Action]] = []
        for index, rule in enumerate(document.rules):
            self._rules.append((rule.match, _action(rule.action, rule.params, f"rules.{index}")))
        self.default = _action(document.default_action, document.default_params, "default_action")
        for index, (_match, action) in enumerate([*self._rules, (None, self.default)]):
            try:
                style_options(action.options)  # the writer's own check of every option
            except RedactionError:
                where = "default_action" if index == len(self._rules) else f"rules.{index}"
                raise PolicyError("policy_param_not_supported", [f"{where}.params"]) from None

    def resolve(self, entity: str, source_type: str, jurisdiction: str | None = None) -> Action:
        """The first rule that matches this finding, else the default action."""
        source_type = _SOURCE_ALIASES.get(source_type, source_type)
        category = DATA_TYPES.get(entity, (None,))[0]
        tier = classify(entity)[0]
        for match, action in self._rules:
            if ((match.label is None or match.label == entity)
                    and (match.category is None or match.category == category)
                    and (match.risk_tier is None or match.risk_tier == tier)
                    and (match.source_type is None or match.source_type == source_type)
                    and (match.jurisdiction is None or match.jurisdiction == jurisdiction)):
                return action
        return self.default

    def reachable(self, source_type: str, jurisdiction: str | None = None) -> set[str]:
        """Actions any finding of this source type and jurisdiction could get, for the
        checks a run makes before it starts (a key, the vault, an action a path refuses)."""
        source_type = _SOURCE_ALIASES.get(source_type, source_type)
        found = {self.default.action}
        for match, action in self._rules:
            if ((match.source_type is None or match.source_type == source_type)
                    and (match.jurisdiction is None or match.jurisdiction == jurisdiction)):
                found.add(action.action)
        return found


def check_run(source_type: str, jurisdiction: str | None) -> None:
    """A command's --source-type and --jurisdiction, refused as the policy file refuses
    them: a typo would otherwise match no rule and look like the defaults."""
    if _SOURCE_ALIASES.get(source_type, source_type) not in SOURCE_TYPES:
        raise PolicyError("source_type_invalid")
    if jurisdiction is not None and not re.fullmatch(JURISDICTION_PATTERN, jurisdiction):
        raise PolicyError("jurisdiction_invalid")


def load_policy(path: str | Path) -> Policy:
    """A policy file; refuses with a code and the fields at fault."""
    try:
        raw = yaml.safe_load(Path(path).read_bytes())
    except OSError:
        raise PolicyError("policy_file_unreadable") from None
    except yaml.YAMLError:
        raise PolicyError("policy_file_not_yaml") from None
    try:
        document = PolicyFile.model_validate(raw)
    except ValidationError as exc:
        fields = sorted({".".join(str(part) for part in error["loc"]) for error in exc.errors()})
        raise PolicyError("policy_invalid", fields) from None
    return Policy(document)
