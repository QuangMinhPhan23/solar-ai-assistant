# Solar AI Assistant

A chat assistant for solar plant owners. Ask about your plant in plain English and get a short answer with a chart, backed by the plant's own data.

```
> How much energy did the plant make in 2024?

The plant made 881,332 kWh of energy from 1 January to 31 December 2024.
[bar chart: energy per month]

Suggested questions:
- Which month in 2024 produced the most energy?
- How does 2025 so far compare with the same months in 2024?
```

The AI never does the maths itself. It picks the right tool, the tool works out the number from the database, and the AI explains it in everyday words.

**Live demo:** https://solar-ai-assistant.fly.dev (password protected, ask for access)

## What you can ask

- How much energy the plant made, by hour, day, month or year
- Energy per kW of panels, to compare with other plants
- Performance ratio: how much of the sunlight became electricity
- Best and worst days or months
- How complete the data is: gaps, faulty sensors, power at night
- Peak power, sunlight and temperatures
- Questions about the plant itself, answered from its documents

## How it works

- **Tools, not guesses.** Six tools turn questions into database queries. Every figure in an answer comes from one of them.
- **Document search.** Plant documents are split into short passages and searched by meaning and by keyword.
- **Web page.** A sign-in page, the chat, charts and follow-up question buttons.
- **MCP server.** The same tools can be used from Claude Desktop, Claude Code or any MCP app.
- **Tests.** 50 real questions are checked against figures worked out separately from the raw data.

Built with Python, FastAPI, Postgres with pgvector, and the Claude API.

## Getting started

You need Python 3.12 or newer, Docker, and an [Anthropic API key](https://console.anthropic.com/).

```sh
git clone git@github.com:QuangMinhPhan23/solar-ai-assistant.git
cd solar-ai-assistant
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env
```

In `.env`, add your `ANTHROPIC_API_KEY`, and set `LANGFUSE_NEXTAUTH_SECRET` and `LANGFUSE_SALT` to random strings (`openssl rand -hex 32`).

The project comes set up for an example plant: the Desert Gardens array near Uluru, using free data from the [DKA Solar Centre](https://dkasolarcentre.com.au/download). Save its CSV as `data/5-Site_DG-PV1-DB-DG-M1A.csv`, then:

```sh
docker compose up -d
python -m app.load_data --csv data/5-Site_DG-PV1-DB-DG-M1A.csv
python -m app.retrieval.ingest
uvicorn app.web:app --port 8000
```

Open http://127.0.0.1:8000 and start asking. Or chat in the terminal with `python -m app.agent`.

## Using your own plant

1. Set the plant's size and panel details in `app/config.py`.
2. Load its readings. `app/load_data.py` reads the DKA format; other formats need their columns mapped to the same table.
3. Put the plant's documents in `docs/` and run `python -m app.retrieval.ingest`.
4. Update the plant name in the assistant's instructions (`app/agent.py`) and on the page (`app/static`).

## Putting it online

The `Dockerfile` builds the web server and `fly.toml` deploys it to [Fly.io](https://fly.io). Set these as secrets:

- `ANTHROPIC_API_KEY`
- `DATABASE_URL`
- `DEMO_PASSWORD`: visitors need it to sign in. Ten wrong tries block that address for 15 minutes.

`DEMO_DAILY_QUESTION_LIMIT` (default 200) caps the questions answered each day, so costs stay predictable.

## Use the tools from other AI apps (MCP)

```sh
python -m app.mcp_server            # for desktop apps
python -m app.mcp_server --http     # over HTTP, on port 8001
```

For Claude Code: `claude mcp add solar -- /path/to/.venv/bin/python -m app.mcp_server` (run from the project folder).

## Tests

```sh
python scripts/check.py      # formatting, key scan and unit tests
python -m evals.spec_eval    # 20 questions checked against the raw data
python -m evals.client_eval  # 30 more, written separately
```

The two question sets call the real API and cost about US$3 together.

## Data

The example data is provided by the [DKA Solar Centre](https://dkasolarcentre.com.au/) and is not included in this repository. Read their [terms](https://dkasolarcentre.com.au/download/terms-conditions) before using or sharing it.
