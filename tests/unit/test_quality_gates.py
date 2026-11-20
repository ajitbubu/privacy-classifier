"""The quality gates (gap T50, T50b; engine plan R-NFR-4): `mypy` with --strict over all of
src/, no module exempted, and coverage of 85% or more (pyproject: [tool.mypy], [tool.coverage];
CI runs both)."""

import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CONFIG = tomllib.loads((ROOT / "pyproject.toml").read_text())
# gap T50b: every module was converted on 2026-11-19; none may be exempted again.


# gap T50, T50b
def test_strict_is_on_with_no_exceptions():
    mypy = CONFIG["tool"]["mypy"]
    assert mypy["strict"] is True and mypy["files"] == ["src/pii_app"]
    for override in mypy.get("overrides", []):  # only third-party packages without types
        assert "ignore_errors" not in override
        assert not any(module.startswith("pii_app") for module in override["module"])


def test_coverage_floor():
    assert CONFIG["tool"]["coverage"]["report"]["fail_under"] >= 85


# gap T50: the type check itself (skipped where mypy is not installed).
@pytest.mark.skipif(shutil.which("mypy") is None and not (
        Path(sys.executable).parent / "mypy").exists(), reason="mypy is not installed")
def test_mypy_passes():
    done = subprocess.run([sys.executable, "-m", "mypy"], cwd=ROOT, capture_output=True,
                          text=True, timeout=600)
    assert done.returncode == 0, done.stdout[-2000:]
