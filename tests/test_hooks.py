"""The Claude Code hook scripts, fed hand-written events on stdin.

They run under the system python3 in Claude Code, so they are exercised with that interpreter
too when it exists.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
HOOKS = ROOT / ".claude" / "hooks"
INTERPRETERS = [sys.executable] + [p for p in ["/usr/bin/python3"] if shutil.which(p)]
EN_DASH = chr(0x2013)


def run_hook(script: str, event: dict, python: str) -> subprocess.CompletedProcess:
    env = {**os.environ, "CLAUDE_PROJECT_DIR": str(ROOT)}
    return subprocess.run(
        [python, str(HOOKS / script)],
        input=json.dumps(event),
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
    )


@pytest.mark.parametrize("python", INTERPRETERS)
@pytest.mark.parametrize(
    "command,blocked",
    [
        ("git commit --no-verify -m 'x'", True),
        ("git commit -nm 'x'", True),
        ("git commit -m 'x'", False),
        ("git commit --amend -m 'x'", False),
        ("git push --force origin main", True),
        ("git push -f origin main", True),
        ("git push --force-with-lease", True),
        ("git push origin +main", True),
        ("git push origin main", False),
        ("ls -la", False),
    ],
)
def test_pre_bash(python, command, blocked):
    result = run_hook(
        "pre_bash.py", {"tool_name": "Bash", "tool_input": {"command": command}}, python
    )
    assert result.returncode == (2 if blocked else 0), result.stderr


@pytest.mark.parametrize("python", INTERPRETERS)
def test_post_edit_flags_dash(tmp_path, python):
    path = tmp_path / "note.md"
    path.write_text(f"a {EN_DASH} b", encoding="utf-8")
    result = run_hook(
        "post_edit.py", {"tool_name": "Write", "tool_input": {"file_path": str(path)}}, python
    )
    assert result.returncode == 2
    assert "en dash" in result.stderr


@pytest.mark.parametrize("python", INTERPRETERS)
def test_post_edit_runs_ruff_on_python(tmp_path, python):
    bad = tmp_path / "bad.py"
    bad.write_text("import os\n", encoding="utf-8")
    good = tmp_path / "good.py"
    good.write_text("print('ok')\n", encoding="utf-8")
    event = {"tool_name": "Edit", "tool_input": {"file_path": str(bad)}}
    assert run_hook("post_edit.py", event, python).returncode == 2
    event = {"tool_name": "Edit", "tool_input": {"file_path": str(good)}}
    assert run_hook("post_edit.py", event, python).returncode == 0


@pytest.mark.parametrize("python", INTERPRETERS)
def test_post_edit_ignores_missing_fields(python):
    assert run_hook("post_edit.py", {}, python).returncode == 0


@pytest.mark.parametrize("python", INTERPRETERS)
def test_stop_hook_returns_at_once_when_active(python):
    result = run_hook(
        "stop_check.py", {"hook_event_name": "Stop", "stop_hook_active": True}, python
    )
    assert result.returncode == 0
