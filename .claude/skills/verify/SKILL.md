---
name: verify
description: Full verification of the build. Runs the check script, the db and data tests, and the end-to-end steps, and reports each result.
---

# /verify

Run each step, and report PASS or FAIL with the key output line for each. Do not stop at the first
failure: run every step, then summarise.

1. `docker compose ps`: postgres healthy, langfuse up on port 3000.
2. `docker compose exec postgres psql -U postgres -c "\l"`: lists `solar_assistant` and `langfuse`.
3. `python scripts/check.py`
4. `python -m app.load_data --csv data/5-Site_DG-PV1-DB-DG-M1A.csv`: 164,484 rows,
   2024-01-01 00:00 to 2025-08-23 00:55, no NaN, 0 duplicates. Skip if already loaded with those counts.
5. `pytest -m db`, `pytest -m data` and `pytest -m model`
6. `python -m app.retrieval.ingest`, then a hybrid search for "DC capacity" returns a chunk from
   `docs/system_overview.md`. Runs locally, no key.
7. `python -m app.agent "What was the PR in January 2024?"` calls `performance_ratio` and repeats its
   number (expected about 54%). A data quality question calls `data_quality`. A question with no
   period uses July 2025. Needs Claude API credentials (`ant auth login` or
   ANTHROPIC_API_KEY) and costs usage: ask before running.
8. `pytest -m llm` (Claude API credentials; costs usage: ask before running).

Summarise as a table: step, result, evidence.
