# Solar Operations AI Assistant

Chat assistant for one solar PV plant. The plant's name, details, data source and constants live in `app/config.py`; nothing else should name the plant (the example is DKASC Desert Gardens, Yulara, 1,058.4 kWp).
PostgreSQL + pgvector holds raw 5-minute readings and document chunks; six tools query it;
a plain Claude Messages API tool-calling loop (`app/agent.py`, Claude Opus 5.5) sits on top.
Embeddings are local (fastembed, `BAAI/bge-small-en-v1.5`, 384 dimensions): no OpenAI anywhere.

## Run

```sh
docker compose up -d                    # postgres (pgvector) on 5432, Langfuse on 3000
source .venv/bin/activate               # Python 3.13; deps: pip install -r requirements-dev.txt
cp .env.example .env                    # optional: ANTHROPIC_API_KEY, Langfuse keys
ant auth login                          # or set ANTHROPIC_API_KEY; billed to a Console org
python -m app.load_data   # reads data/readings.csv; scope 2024-01-01..2025-08-31; --all for 2016 on
python -m app.retrieval.ingest          # embeds docs/*.md locally (first run downloads ~70 MB)
python -m app.agent "What was the PR in January 2024?"           # no argument: interactive chat
```

After editing `db/init.sql` or `db/schema.sql`: `docker compose down -v && docker compose up -d`, then reload.

## Check and test

- `python scripts/check.py` is the one gate: dash check, secret check (no keys or tokens in any committable file), ruff check, ruff format --check, unit tests.
  The Stop hook, the git pre-commit hook and CI all call it. Never bypass it.
- `pytest -m db` needs Docker Postgres (uses a throwaway schema). `pytest -m data` needs the real CSV
  loaded. `pytest -m model` runs the local embedding model. `pytest -m llm` calls the Claude API
  (costs usage).
- `ruff format .` fixes formatting.

## Hard conventions

- No en dashes or em dashes anywhere, in code, comments, docs or messages. Use a hyphen, comma or colon.
- SQL values are always query parameters (`%(name)s`). Never build SQL with f-strings, `%` or `.format`.
  Identifiers that must vary go through `psycopg.sql.Identifier`. Ruff rule S608 enforces this.
- Docstrings describe exactly what the code does, not what it was meant to do.
- State units in every name or comment: `_kwh`, `_kw`, `_w_m2`, `_c`, `_pct`, `_hours`.
- No AI attribution in commits or pull requests (`.githooks/commit-msg` rejects it).
- Raw data is never cleaned in the table. Each tool applies its own filter and reports coverage.
  Do not add one shared "clean" filter: on this data it drops 64% of rows and 23% of energy.

## Data facts (details in `docs/system_overview.md`)

- 5-minute grid, local time without zone, last timestamp 2025-08-23 00:55; latest complete month July 2025.
- 326 gaps: the power sum undercounts energy; the meter delta is the cross-check.
- Meter rolls over at 10,000,000 kWh (2025-06-18).
- GHI is stuck at 99999.9 for 13,524 rows: never filter energy or PR on GHI. POA is reliable.
- Nulls are empty CSV fields; they must load as NULL, never NaN.

## Claude API rules (Claude Opus 5.5)

- Never send `temperature`, `top_p`, `top_k`, a thinking budget or `thinking: disabled`: all 400.
  Control depth with `output_config.effort` (setting `effort`).
- Never force a tool (`tool_choice` `any` or `tool`): 400 on this model. `auto` and `none` only.
- Append each response's `content` back unchanged; never edit or drop earlier messages.
- Check `stop_reason` before reading content (`refusal`, `max_tokens`).

## Workflow

- Bugs go through `/bug`: failing test first, then fix, then one line in `.claude/rules/lessons.md`.
- New tools go through `/add-tool <name>`.
- `/verify` runs the full end-to-end verification.
