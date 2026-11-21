"""The policy file (gap T44; engine plan R-POL-1, R-POL-5, §6.1): first-match rules on data
type, category, risk tier, source type and jurisdiction; a default action; each action's
style and options; and every parameter it cannot honour refused at load, never ignored."""

import json
import sys
from pathlib import Path

import pytest

from pii_app.policy.engine import Action, PolicyError, load_policy

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / "config/policy.example.yaml"


def _policy(tmp_path, text: str):
    path = tmp_path / "policy.yaml"
    path.write_text(text)
    return load_policy(path)


def _code(tmp_path, text: str) -> tuple[str, list[str]]:
    with pytest.raises(PolicyError) as error:
        _policy(tmp_path, text)
    return error.value.code, error.value.fields


# gap T44
def test_the_example_policy_loads_and_first_match_wins():
    policy = load_policy(EXAMPLE)
    assert policy.resolve("PAYMENT_CARD", "file") == Action(
        "mask", "partial", {"partial_keep": 4, "partial_side": "end"})
    assert policy.resolve("EMAIL", "sql").action == "pseudonymize"
    assert policy.resolve("EMAIL", "postgres").action == "pseudonymize"  # the spec's name
    assert policy.resolve("EMAIL", "file") == Action("redact", "label", {})  # the default
    assert policy.resolve("US_SSN", "file").action == "tokenize"
    assert policy.resolve("US_SSN", "sql").action == "redact"
    assert policy.resolve("DATE_OF_BIRTH", "s3").style == "generalize"
    assert policy.resolve("PERSON", "file", "GDPR").action == "pseudonymize"
    assert policy.resolve("PERSON", "file", "DPDP_INDIA").action == "redact"
    assert policy.resolve("SECRET", "file") == Action("redact", "label", {"label_brackets": "angle"})
    assert policy.reachable("sql") == {"redact", "mask", "pseudonymize", "generalize"}
    assert "tokenize" in policy.reachable("file")


# gap T44: every matching key must hold, and the tier comes from policy.classify.
def test_risk_tier_category_and_the_default(tmp_path):
    policy = _policy(tmp_path, """version: 1
default_action: allow
rules:
  - match: { risk_tier: RESTRICTED, source_type: file }
    action: mask
  - match: { category: pfi }
    action: hash
""")
    assert policy.resolve("US_SSN", "file").action == "mask"       # RESTRICTED
    assert policy.resolve("US_SSN", "sql").action == "allow"       # source type differs
    assert policy.resolve("ROUTING_NUMBER", "sql").action == "hash"  # category pfi
    assert policy.resolve("EMAIL", "file") == Action("allow", None, {})  # kept
    assert _policy(tmp_path, "version: 1\n").resolve("EMAIL", "file").action == "redact"


# gap T44: what each action writes.
@pytest.mark.parametrize("rule, expected", [
    ("action: redact\n    params: { brackets: curly, case: title }",
     Action("redact", "label", {"label_brackets": "curly", "label_case": "title"})),
    ("action: mask", Action("mask", "asterisks", {})),
    ("action: mask\n    params: { mask_char: X, fixed_length: true }",
     Action("mask", "asterisks", {"asterisk_char": "X", "asterisk_fixed": True})),
    ("action: mask\n    params: { keep_first: 2 }",
     Action("mask", "partial", {"partial_keep": 2, "partial_side": "start"})),
    ("action: hash", Action("hash", "hash", {})),
    ("action: pseudonymize", Action("pseudonymize", "pseudonymize", {})),
    ("action: tokenize", Action("tokenize", "tokenize", {})),
    ("action: generalize\n    params: { granularity: year }", Action("generalize", "generalize", {})),
    ("action: allow", Action("allow", None, {})),
])
def test_each_action_and_its_parameters(tmp_path, rule, expected):
    policy = _policy(tmp_path, f"version: 1\nrules:\n  - match: {{ label: EMAIL }}\n    {rule}\n")
    assert policy.resolve("EMAIL", "file") == expected


# gap T44: refused when the file loads, naming the field; never ignored.
@pytest.mark.parametrize("text, code, field", [
    ("version: 1\nrules:\n  - action: pseudonymize\n    params: { format: x }\n",
     "policy_param_not_supported", "rules.0.params.format"),
    ("version: 1\nrules:\n  - action: redact\n    params: { template: '[X]' }\n",
     "policy_param_not_supported", "rules.0.params.template"),
    ("version: 1\nrules:\n  - action: mask\n    params: { keep_last: 4, mask_char: X }\n",
     "policy_param_not_supported", "rules.0.params"),
    ("version: 1\nrules:\n  - action: mask\n    params: { keep_last: 9 }\n",
     "policy_param_not_supported", "rules.0.params"),
    ("version: 1\nrules:\n  - action: generalize\n    params: { granularity: month }\n",
     "policy_param_not_supported", "rules.0.params.granularity"),
    ("version: 1\ndefault_action: fpe\n", "style_not_implemented", "default_action.action"),
    ("version: 1\nrules:\n  - match: { label: NOPE }\n    action: redact\n", "policy_invalid", "rules.0.match"),
    ("version: 1\nrules:\n  - match: { category: secrets }\n    action: redact\n", "policy_invalid", "rules.0.match"),
    ("version: 1\nrules:\n  - match: { source_type: ftp }\n    action: redact\n", "policy_invalid", "rules.0.match"),
    ("version: 1\nrules:\n  - match: { jurisdiction: eu }\n    action: redact\n",
     "policy_invalid", "rules.0.match.jurisdiction"),
    ("version: 1\ntenant_secret_env: X\n", "policy_invalid", "tenant_secret_env"),
    ("version: 1\nrules:\n  - action: shred\n", "policy_invalid", "rules.0.action"),
    ("version: 2\n", "policy_invalid", "version"),
])
def test_what_cannot_be_honoured_is_refused(tmp_path, text, code, field):
    assert _code(tmp_path, text) == (code, [field])


def test_unreadable_and_broken_files(tmp_path):
    with pytest.raises(PolicyError, match="policy_file_unreadable"):
        load_policy(tmp_path / "missing.yaml")
    assert _code(tmp_path, "rules: [")[0] == "policy_file_not_yaml"


# gap T44
def test_the_check_command(tmp_path, monkeypatch, capsys):
    from pii_app import cli

    monkeypatch.setenv("PII_NER_PROVIDER", "none")
    monkeypatch.setattr(sys, "argv", ["privacy-scan", "policy", "check", "--policy", str(EXAMPLE),
                                      "--source-type", "sql", "--jurisdiction", "GDPR"])
    cli.main()
    shown = json.loads(capsys.readouterr().out)
    assert shown["rules"] == 6 and shown["default_action"] == "redact"
    assert shown["actions"]["EMAIL"] == "pseudonymize" and shown["actions"]["PERSON"] == "pseudonymize"
    bad = tmp_path / "bad.yaml"
    bad.write_text("version: 1\nrules:\n  - action: shred\n")
    monkeypatch.setattr(sys, "argv", ["privacy-scan", "policy", "check", "--policy", str(bad)])
    with pytest.raises(SystemExit) as done:
        cli.main()
    assert done.value.code == 2 and "policy_invalid rules.0.action" in capsys.readouterr().err


# Regression (/review of PR #8): a mistyped --source-type or --jurisdiction matched no rule
# and showed the defaults as if they applied.
def test_the_check_command_refuses_an_unknown_source_type_or_jurisdiction(monkeypatch, capsys):
    from pii_app import cli

    monkeypatch.setenv("PII_NER_PROVIDER", "none")
    for flag, value, code in (("--source-type", "sqll", "source_type_invalid"),
                              ("--jurisdiction", "gdpr", "jurisdiction_invalid")):
        monkeypatch.setattr(sys, "argv", ["privacy-scan", "policy", "check", "--policy",
                                          str(EXAMPLE), flag, value])
        with pytest.raises(SystemExit) as done:
            cli.main()
        assert done.value.code == 2 and code in capsys.readouterr().err
