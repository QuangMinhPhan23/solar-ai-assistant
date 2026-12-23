# Solar AI Assistant

Ask a solar power plant questions in plain English and get answers backed by its real data.

It works on readings from the Desert Gardens array, a 1 MW solar plant near Uluru in Central Australia, logged every 5 minutes from January 2024 to August 2025.

```
> What was the total energy production in January 2024?

For January 2024 (2024-01-01 to 2024-01-31), the plant produced about 89,490 kWh,
based on the sum of its 5-minute power readings.

That number is too low. Power readings cover only 80.9% of the 5-minute slots in
the month (7,221 of 8,928), and the missing slots aren't filled in. The energy
meter, which doesn't depend on those readings, went up by 103,197 kWh over the
same period. That's the better estimate of actual production.
```

The AI never does the maths itself. It picks the right tool, the tool queries the database, and the AI explains the result, including how complete the data was.

## What you can ask

- Energy produced, by day, month or year
- Energy per kW of panels (specific yield)
- Performance ratio: how much of the sunlight became electricity
- Data quality: missing readings, faulty sensors, power at night
- Peak power, sunlight, temperatures
- Questions about the plant itself, from its documentation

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

Download the Yulara Desert Gardens data from the [DKA Solar Centre](https://dkasolarcentre.com.au/download) and save it as `data/5-Site_DG-PV1-DB-DG-M1A.csv`. Then:

```sh
docker compose up -d
python -m app.load_data --csv data/5-Site_DG-PV1-DB-DG-M1A.csv
python -m app.retrieval.ingest
python -m app.agent "What was the PR in January 2024?"
```

Run `python -m app.agent` with no question to start a chat.

## Web page

```sh
uvicorn app.web:app --port 8000
```

Then open http://127.0.0.1:8000. To put it online, set `DEMO_PASSWORD` so visitors need a password. `DEMO_DAILY_QUESTION_LIMIT` (default 200) caps how many questions it answers a day. The `Dockerfile` builds the same server for hosting.

## Use the tools from other AI apps (MCP)

The six tools also run as an MCP server, so Claude Desktop, Claude Code or any MCP client can use them directly:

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

Plant data is provided by the [DKA Solar Centre](https://dkasolarcentre.com.au/) and is not included in this repository. Read their [terms](https://dkasolarcentre.com.au/download/terms-conditions) before using or sharing it.
