---
name: add-tool
description: Scaffold a new agent tool with the standard input model, output model, run function and Claude tool definition, register it, and create its test file.
argument-hint: <tool_name in snake_case>
---

# /add-tool $ARGUMENTS

1. Read `app/tools/energy.py` and `app/tools/common.py`: the new tool follows the same shape.
2. Create `app/tools/$ARGUMENTS.py` with:
   - `class <Name>Input(DateRangeInput)` (or `AggregatedRangeInput` if it has a breakdown),
     every field with a description and units.
   - `class <Name>Output(BaseModel)`, with `coverage: Coverage` when it reads readings.
   - `def run(params: <Name>Input) -> <Name>Output | ToolError`: SQL only through `fetch_all`
     with parameters, rounding in Python, a `ToolError` for empty ranges.
   - `TOOL = ToolSpec(name="$ARGUMENTS", description=..., input_model=..., run=run)`.
     The description says what the tool computes, its filter, and its units.
3. Register it in `app/tools/registry.py` (`TOOLS`).
4. Create `tests/test_$ARGUMENTS.py`: a unit test for input validation and a `db` test against the
   hand-built fixture in `tests/fixtures/`, expected values worked out by hand.
5. Add the tool to the system prompt guidance in `app/agent.py` if the model needs a hint on when to call it.
6. Run `python scripts/check.py` and `pytest -m db -k $ARGUMENTS`.
