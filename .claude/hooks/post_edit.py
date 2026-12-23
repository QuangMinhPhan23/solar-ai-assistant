"""PostToolUse hook for Edit, MultiEdit and Write.

Reads tool_input.file_path, reads the file from disk, and exits 2 with a message when the file
contains an en dash or an em dash, or when a .py file fails ruff check. The edit has already
happened, so the message goes straight back to Claude to fix.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import PROJECT_DIR, block, read_event, venv_bin  # noqa: E402

sys.path.insert(0, str(PROJECT_DIR))
from scripts.check import find_dashes_in_file  # noqa: E402


def main() -> None:
    event = read_event()
    tool_input = event.get("tool_input") or {}
    file_path = tool_input.get("file_path") or tool_input.get("notebook_path")
    if not file_path:
        return
    path = Path(file_path)
    if not path.is_absolute():
        path = Path(event.get("cwd") or PROJECT_DIR) / path
    if not path.is_file():
        return

    problems = [
        f"{path}:{line}:{col}: {name}; use a hyphen, comma or colon"
        for line, col, name in find_dashes_in_file(path)
    ]

    if path.suffix == ".py":
        result = subprocess.run(
            [venv_bin("ruff"), "check", "--quiet", str(path)],
            cwd=PROJECT_DIR,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            problems.append("ruff check failed:\n" + (result.stdout + result.stderr).strip())

    if problems:
        block("Fix these before going on:\n" + "\n".join(problems))


if __name__ == "__main__":
    main()
