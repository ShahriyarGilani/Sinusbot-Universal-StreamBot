#!/usr/bin/env python3
"""Run the synthetic suite with a separate bounded timeout for each test."""
from pathlib import Path
import os
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
SUITE = [
    ([sys.executable, "test_preflight.py"], 15),
    ([sys.executable, "test_quality.py"], 30),
    ([sys.executable, "test_multisource.py"], 60),
    ([sys.executable, "test_probe.py"], 30),
    (["node", "test_plugin.js"], 60),
    ([sys.executable, "test_telegram.py"], 120),
    ([sys.executable, "test_engine.py"], 240),
]

def main():
    env = {**os.environ, "PYTHONPATH": str(ROOT / "new"), "PYTHONDONTWRITEBYTECODE": "1"}
    # Never inherit real systemd credential locations for fixture tests.
    env.pop("CREDENTIALS_DIRECTORY", None)
    failures = 0
    for cmd, limit in SUITE:
        print("TEST:", cmd[-1], flush=True)
        try:
            result = subprocess.run(cmd, cwd=ROOT, env=env, timeout=limit, check=False)
            ok = result.returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            ok = False
        print(("PASS: " if ok else "FAIL/TIMEOUT: ") + cmd[-1], flush=True)
        failures += not ok
    print("ALL TESTS PASSED" if not failures else f"{failures} TEST GROUP(S) FAILED OR TIMED OUT")
    return int(bool(failures))

if __name__ == "__main__":
    raise SystemExit(main())
