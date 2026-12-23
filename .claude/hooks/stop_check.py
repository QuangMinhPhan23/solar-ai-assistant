"""Stop hook: runs scripts/check.py and exits 2 on failure, so a session cannot end with
failing lint or unit tests. Returns at once when stop_hook_active is true, to avoid loops."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import PROJECT_DIR, block, read_event, venv_bin  # noqa: E402


def main() -> None:
    event = read_event()
    if event.get("stop_hook_active"):
        return
    result = subprocess.run(
        [venv_bin("python"), "scripts/check.py"],
        cwd=PROJECT_DIR,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        output = (result.stdout + result.stderr).strip().splitlines()
        tail = "\n".join(output[-60:])
        block("scripts/check.py failed. Fix it before finishing:\n" + tail)


if __name__ == "__main__":
    main()
