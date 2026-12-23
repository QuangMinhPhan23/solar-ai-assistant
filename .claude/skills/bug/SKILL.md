---
name: bug
description: Blocking bug workflow. Use for any bug report or wrong number. A failing regression test comes first; no fix is accepted without one.
argument-hint: <description of the bug>
---

# /bug $ARGUMENTS

Follow these steps in order. Do not skip ahead.

1. Restate the bug in one sentence: input, expected result, actual result, with units.
2. Write the smallest test that reproduces it. Put it next to the related tests in `tests/`, with the
   right marker (`db`, `data`, or none). Expected values must be worked out by hand in the test, not
   copied from the code under test.
3. Run only that test and confirm it FAILS for the stated reason. Show the failure. If it passes,
   the reproduction is wrong: go back to step 2.
4. Fix the code. Keep the change as small as the bug.
5. Run the test again and confirm it PASSES, then run `python scripts/check.py`.
6. Propose one line for `.claude/rules/lessons.md` as a diff, naming the test (`path::test_name`).
   If the lesson can be checked mechanically (a grep, a ruff rule), propose adding it to
   `scripts/check.py` or `pyproject.toml` instead.
7. Report: the test, the root cause, the fix, and the check result.
