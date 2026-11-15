"""scripts/start-local launches the web proxy so cleanup can stop it.

Regression: `(cd web && npx vite) &` kept the subshell's PID, so killing it could
leave Vite (which holds PII_UI_API_KEY) running. Found by /review on 2026-11-14
(PR #1). A static check: starting the real stack needs the full environment.
"""

import subprocess
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "start-local"


def test_script_parses():
    subprocess.run(["bash", "-n", str(SCRIPT)], check=True)


def test_vite_is_execed_so_its_pid_is_the_one_killed():
    launches = [line for line in SCRIPT.read_text().splitlines() if "vite" in line and "&" in line]
    assert len(launches) == 2  # dev and preview
    for line in launches:
        assert "exec ./node_modules/.bin/vite" in line, line
        assert "npx vite" not in line, line
