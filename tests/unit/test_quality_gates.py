"""The quality gates (gap T50; engine plan R-NFR-4): `mypy` with --strict over src/, with a
list of older modules not yet converted that may only shrink, and coverage of 85% or more
(pyproject: [tool.mypy], [tool.coverage]; CI runs both)."""

import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CONFIG = tomllib.loads((ROOT / "pyproject.toml").read_text())
NOT_YET_STRICT_LIMIT = 34  # 2026-11-19 (was 49); lower it as modules are converted, never raise it


def _not_yet_strict() -> list[str]:
    [override] = [o for o in CONFIG["tool"]["mypy"]["overrides"] if o.get("ignore_errors")]
    return override["module"]


def _module_path(module: str) -> Path:
    base = ROOT / "src" / Path(*module.split("."))
    return base.with_suffix(".py") if base.with_suffix(".py").exists() else base / "__init__.py"


# gap T50
def test_strict_is_on_and_the_exceptions_only_shrink():
    mypy = CONFIG["tool"]["mypy"]
    assert mypy["strict"] is True and mypy["files"] == ["src/pii_app"]
    listed = _not_yet_strict()
    assert len(listed) <= NOT_YET_STRICT_LIMIT
    assert len(set(listed)) == len(listed)
    for module in listed:  # no stale names: a converted or removed module leaves the list
        assert _module_path(module).exists(), module
    # Modules added with the engine spec gaps are strict from their first commit.
    for module in ("pii_app.transform.folder", "pii_app.eval.spans", "pii_app.policy.engine",
                   "pii_app.resolution.columns", "pii_app.extract.properties"):
        assert module not in listed


def test_coverage_floor():
    assert CONFIG["tool"]["coverage"]["report"]["fail_under"] >= 85


# gap T50: the type check itself (skipped where mypy is not installed).
@pytest.mark.skipif(shutil.which("mypy") is None and not (
        Path(sys.executable).parent / "mypy").exists(), reason="mypy is not installed")
def test_mypy_passes():
    done = subprocess.run([sys.executable, "-m", "mypy"], cwd=ROOT, capture_output=True,
                          text=True, timeout=600)
    assert done.returncode == 0, done.stdout[-2000:]
