# Lessons

One line per lesson, each naming the regression test that guards it. When a lesson can be checked by a
machine, move it into `scripts/check.py` or a ruff rule and delete the line here. Propose edits to this
file as a diff for the user to approve; do not append silently.

- Chunk size and overlap are both characters (tests/test_chunking.py::test_overlap_is_characters).
- Each response's content goes back unchanged, thinking blocks included (tests/test_agent.py::test_response_content_goes_back_unchanged_with_thinking_blocks).
- PR divides by the same 5-minute interval in numerator and denominator (tests/test_tools_db.py::test_performance_ratio_by_hand).
- Compose has no `version:` key and Langfuse has its own database (tests/test_compose.py).
- The connection pool is closed at exit, or every CLI command hangs about 20 s (tests/test_database_db.py::test_process_exits_promptly_after_using_the_pool).
- DB fixtures are module-scoped so real-data tests read public, not the throwaway schema (pytest -m "db or data" together).
