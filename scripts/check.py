"""The single project check, called by the Claude Code Stop hook, the git pre-commit hook and CI.

Runs, in order, and exits non-zero on the first failure:
  1. the dash check: no en dash (U+2013) or em dash (U+2014) in any tracked text file
  2. ruff check (rule S608 flags SQL built by string formatting)
  3. ruff format --check
  4. pytest -m "not db and not llm and not data and not model"

Usage: python scripts/check.py [--no-tests]
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Written as escapes so this file does not trip its own check.
FORBIDDEN_CHARS = {"\u2013": "en dash (U+2013)", "\u2014": "em dash (U+2014)"}

# Files never scanned: binary inputs that are not ours to edit.
SKIP_SUFFIXES = {".pdf", ".png", ".jpg", ".jpeg", ".gif", ".ico", ".csv", ".parquet", ".duckdb"}


def find_dashes_in_text(text: str) -> list[tuple[int, int, str]]:
    """Return (line, column, name) for every forbidden dash, 1-based line and column."""
    hits = []
    for line_no, line in enumerate(text.splitlines(), start=1):
        for col_no, char in enumerate(line, start=1):
            if char in FORBIDDEN_CHARS:
                hits.append((line_no, col_no, FORBIDDEN_CHARS[char]))
    return hits


def find_dashes_in_file(path: Path) -> list[tuple[int, int, str]]:
    """Dash hits in one file. Binary files (not UTF-8, or containing NUL) are skipped."""
    if path.suffix.lower() in SKIP_SUFFIXES:
        return []
    try:
        raw = path.read_bytes()
    except OSError:
        return []
    if b"\x00" in raw:
        return []
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return []
    return find_dashes_in_text(text)


def project_text_files() -> list[Path]:
    """Tracked files plus untracked files that git does not ignore, so new files are checked too."""
    result = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
        cwd=ROOT,
        capture_output=True,
        check=True,
    )
    names = [n for n in result.stdout.decode("utf-8").split("\0") if n]
    return [ROOT / n for n in names if (ROOT / n).is_file()]


def dash_check(paths: list[Path]) -> list[str]:
    """One message per forbidden dash found in the given files."""
    messages = []
    for path in paths:
        for line_no, col_no, name in find_dashes_in_file(path):
            rel = path.relative_to(ROOT) if path.is_relative_to(ROOT) else path
            messages.append(f"{rel}:{line_no}:{col_no}: {name}; use a hyphen, comma or colon")
    return messages


def _tool(name: str) -> list[str]:
    """Run a tool from the interpreter that runs this script, so the venv is used."""
    return [sys.executable, "-m", name]


def main(argv: list[str]) -> int:
    run_tests = "--no-tests" not in argv

    print("check 1/4: dash check")
    problems = dash_check(project_text_files())
    if problems:
        print("\n".join(problems))
        print(f"FAILED: {len(problems)} forbidden dash(es)")
        return 1

    steps = [
        ("check 2/4: ruff check", [*_tool("ruff"), "check", "."]),
        ("check 3/4: ruff format --check", [*_tool("ruff"), "format", "--check", "."]),
    ]
    if run_tests:
        steps.append(
            (
                "check 4/4: unit tests",
                [*_tool("pytest"), "-q", "-m", "not db and not llm and not data and not model"],
            )
        )
    for label, cmd in steps:
        print(label)
        if subprocess.run(cmd, cwd=ROOT).returncode != 0:
            print(f"FAILED: {label}")
            return 1

    print("all checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
