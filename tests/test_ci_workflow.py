"""The CI workflow (.github/workflows/ci.yml, decided 2026-11-14) keeps its safety
properties: read-only token, actions pinned to release versions, no untrusted
event text in shell steps, and every check the repo relies on."""

import re
from pathlib import Path

import yaml

WORKFLOW = Path(__file__).resolve().parents[1] / ".github/workflows/ci.yml"


def _workflow() -> dict:
    return yaml.safe_load(WORKFLOW.read_text())


def _steps(workflow: dict):
    for job in workflow["jobs"].values():
        yield from job["steps"]


def test_the_token_is_read_only():
    assert _workflow()["permissions"] == {"contents": "read"}


def test_actions_are_pinned_to_release_versions():
    uses = [step["uses"] for step in _steps(_workflow()) if "uses" in step]
    assert uses
    for action in uses:
        name, _, version = action.partition("@")
        assert re.fullmatch(r"v\d+\.\d+\.\d+|[0-9a-f]{40}", version), action  # not a branch


def test_no_untrusted_event_text_reaches_a_shell():
    for step in _steps(_workflow()):
        assert "github.event" not in step.get("run", ""), step
        assert "github.head_ref" not in step.get("run", ""), step


def test_every_check_runs():
    runs = " ".join(step.get("run", "") for step in _steps(_workflow()))
    for command in ("ruff check .", "pytest", "npx tsc --noEmit", "npm test", "npm run build",
                    "npm run check:bundle", "npx playwright test"):
        assert command in runs, command
    assert "PII_TEST_POSTGRES_URL" in _workflow()["jobs"]["python"]["env"]
