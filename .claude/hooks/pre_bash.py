"""PreToolUse hook for Bash: denies commands that skip the project's safety nets.

Blocked: git commit with --no-verify or -n (skips the pre-commit check), and any force push
(--force, -f, --force-with-lease, or a +refspec).
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import block, read_event  # noqa: E402

RULES = [
    (
        re.compile(r"\bgit\b[^;&|\n]*\bcommit\b[^;&|\n]*(--no-verify\b|\s-[a-zA-Z]*n[a-zA-Z]*\b)"),
        "git commit --no-verify is not allowed: the pre-commit check must run. Fix the failure.",
    ),
    (
        re.compile(r"\bgit\b[^;&|\n]*\bpush\b[^;&|\n]*(--force\b|--force-with-lease|\s-[a-zA-Z]*f\b|\s\+\S)"),
        "Force pushes are not allowed in this project. Ask the user to do it themselves.",
    ),
]


def main() -> None:
    event = read_event()
    command = (event.get("tool_input") or {}).get("command") or ""
    for pattern, message in RULES:
        if pattern.search(command):
            block(message)


if __name__ == "__main__":
    main()
