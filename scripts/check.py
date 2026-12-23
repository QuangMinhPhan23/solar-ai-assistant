"""The single project check, called by the Claude Code Stop hook, the git pre-commit hook and CI.

Runs, in order, and exits non-zero on the first failure:
  1. the dash check: no en dash (U+2013) or em dash (U+2014) in any tracked text file
  2. the secret check: no API key, token or private key in any file git would commit
  3. ruff check (rule S608 flags SQL built by string formatting)
  4. ruff format --check
  5. pytest -m "not db and not llm and not data and not model"

Usage: python scripts/check.py [--no-tests]
"""

from __future__ import annotations

import re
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


def _read_text(path: Path) -> str | None:
    """A file's text, or None for skipped suffixes and binary files (not UTF-8, or with NUL)."""
    if path.suffix.lower() in SKIP_SUFFIXES:
        return None
    try:
        raw = path.read_bytes()
    except OSError:
        return None
    if b"\x00" in raw:
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return None


def find_dashes_in_file(path: Path) -> list[tuple[int, int, str]]:
    """Dash hits in one file. Binary files (not UTF-8, or containing NUL) are skipped."""
    text = _read_text(path)
    return [] if text is None else find_dashes_in_text(text)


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


# Each pattern needs real key material after the prefix, so placeholders like "sk-ant-..." pass.
SECRET_PATTERNS = {
    "Anthropic API key": re.compile(r"sk-ant-[A-Za-z0-9_-]{20,}"),
    "Langfuse secret key": re.compile(r"sk-lf-[A-Za-z0-9-]{20,}"),
    "OpenAI API key": re.compile(r"sk-(?:proj-|svcacct-)?[A-Za-z0-9_]{20,}"),
    "GitHub token": re.compile(r"(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,})"),
    "AWS access key": re.compile(r"AKIA[0-9A-Z]{16}"),
    "private key": re.compile(r"-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----"),
}


def find_secrets_in_text(text: str) -> list[tuple[int, str]]:
    """Return (line, kind) for every secret-looking string; never the secret itself."""
    hits = []
    for line_no, line in enumerate(text.splitlines(), start=1):
        for kind, pattern in SECRET_PATTERNS.items():
            if pattern.search(line):
                hits.append((line_no, kind))
                break
    return hits


def secret_check(paths: list[Path]) -> list[str]:
    """One message per secret found. Messages name the file, line and kind, not the value."""
    messages = []
    for path in paths:
        text = _read_text(path)
        if text is None:
            continue
        for line_no, kind in find_secrets_in_text(text):
            rel = path.relative_to(ROOT) if path.is_relative_to(ROOT) else path
            messages.append(f"{rel}:{line_no}: looks like a {kind}; move it to .env")
    return messages


def _tool(name: str) -> list[str]:
    """Run a tool from the interpreter that runs this script, so the venv is used."""
    return [sys.executable, "-m", name]


def main(argv: list[str]) -> int:
    run_tests = "--no-tests" not in argv

    files = project_text_files()
    print("check 1/5: dash check")
    problems = dash_check(files)
    if problems:
        print("\n".join(problems))
        print(f"FAILED: {len(problems)} forbidden dash(es)")
        return 1

    print("check 2/5: secret check")
    problems = secret_check(files)
    if problems:
        print("\n".join(problems))
        print(f"FAILED: {len(problems)} possible secret(s)")
        return 1

    steps = [
        ("check 3/5: ruff check", [*_tool("ruff"), "check", "."]),
        ("check 4/5: ruff format --check", [*_tool("ruff"), "format", "--check", "."]),
    ]
    if run_tests:
        steps.append(
            (
                "check 5/5: unit tests",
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
