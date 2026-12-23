"""Shared helpers for the Claude Code hooks. Runs under the system python3 (3.9 or newer),
so it uses only the standard library and no syntax newer than 3.9."""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

PROJECT_DIR = Path(os.environ.get("CLAUDE_PROJECT_DIR") or Path(__file__).resolve().parents[2])
LOG_FILE = PROJECT_DIR / ".claude" / "hooks" / "hook_log.jsonl"


def read_event() -> dict:
    """Parse the hook event from stdin. Returns {} when stdin is empty or not JSON.

    Set SOLAR_HOOK_DEBUG=1 to append every raw event to .claude/hooks/hook_log.jsonl,
    which is how the stdin shape was meant to be confirmed on the installed version.
    """
    raw = sys.stdin.read()
    if os.environ.get("SOLAR_HOOK_DEBUG") == "1":
        with LOG_FILE.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"time": time.time(), "raw": raw}) + "\n")
    try:
        event = json.loads(raw) if raw.strip() else {}
    except json.JSONDecodeError:
        return {}
    return event if isinstance(event, dict) else {}


def venv_bin(name: str) -> str:
    """Path of a tool in the project virtualenv, falling back to the bare name on PATH."""
    candidate = PROJECT_DIR / ".venv" / "bin" / name
    return str(candidate) if candidate.exists() else name


def block(message: str) -> None:
    """Exit 2: Claude Code feeds stderr back to Claude."""
    sys.stderr.write(message.rstrip() + "\n")
    sys.exit(2)
