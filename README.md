# Solar AI Assistant

Ask a solar power plant questions in plain English and get answers backed by its real data.

It works on real readings from the Desert Gardens array, a 1 MW solar plant at Yulara near Uluru in Central Australia, logged every 5 minutes from January 2024 to August 2025. Ask how much energy it made last March, whether the data has gaps, or how hot it got in summer. It looks up the numbers, does the maths, and tells you how far to trust the result.

```
> What was the total energy production in January 2024?

For January 2024 (2024-01-01 to 2024-01-31), the plant produced about 89,490 kWh,
based on the sum of its 5-minute power readings.

That number is too low. Power readings cover only 80.9% of the 5-minute slots in
the month (7,221 of 8,928), and the missing slots aren't filled in. The energy
meter, which doesn't depend on those readings, went up by 103,197 kWh over the
same period. That's the better estimate of actual production.
```

That answer is a real one, copied from a test run. Notice that it doesn't just give a number. It says the number is low and why, and offers a better one.

## Why this exists

Most chatbots will happily make up a figure when they don't know. For anyone running a solar plant, a confident wrong number is worse than no answer at all.

This assistant is built the other way round. The AI model never does the maths itself. It picks the right tool, the tool runs a database query, and the model explains the result. Every answer says which period it covers and how complete the data was. If it can't answer something, it says so.

## What you can ask

| Topic | Example question |
|---|---|
| Energy | How much energy did the plant make in 2024, month by month? |
| Yield | What was the energy per kW of panels in Q3 2024? |
| Performance | What was the performance ratio last quarter? (how much of the sunlight's potential became electricity) |
| Data quality | Which months have the most missing readings? |
| General stats | What was the peak power in January, and when? How hot did it get? |
| The plant itself | What kind of panels does it use, and how are they mounted? |

It also understands follow-up questions ("and the month after?") and dates like "last quarter" or "the previous month".

## How it works

```
your question
     |
     v
  Claude (AI model)  --picks a tool-->  6 tools  --query-->  Postgres database
     ^                                     |                  (readings + documents)
     |                                     |
     +--------- numbers and coverage ------+
     |
     v
  plain-English answer
```

- **The data** is stored untouched in a Postgres database, one row per 5-minute reading. Each tool decides for itself which readings to skip, and reports how many it used.
- **The tools** are ordinary Python functions: energy, specific yield, performance ratio, data quality, general stats and document search.
- **Document search** finds passages in the plant's documentation. It matches both meaning and exact words, using an embedding model that runs on your own computer.
- **The AI model** is Claude Opus 5.5, called through the Anthropic API.

## Getting started

You need Python 3.12 or newer, Docker, and an [Anthropic API key](https://console.anthropic.com/).

**1. Install**

```sh
git clone git@github.com:QuangMinhPhan23/solar-ai-assistant.git
cd solar-ai-assistant
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

**2. Add your settings**

```sh
cp .env.example .env
```

Open `.env` and fill in:

- `ANTHROPIC_API_KEY`: your key
- `LANGFUSE_NEXTAUTH_SECRET` and `LANGFUSE_SALT`: any long random strings. Run `openssl rand -hex 32` once for each.

`.env` is ignored by git, so your key stays on your machine.

**3. Start the database**

```sh
docker compose up -d
```

This starts Postgres, plus Langfuse, an optional dashboard where you can see each step the assistant took. Both are only reachable from your own computer.

**4. Get the data**

The readings come from the [DKA Solar Centre](https://dkasolarcentre.com.au/download). Download the Yulara Desert Gardens file, save it as `data/5-Site_DG-PV1-DB-DG-M1A.csv`, then load it:

```sh
python -m app.load_data --csv data/5-Site_DG-PV1-DB-DG-M1A.csv
python -m app.retrieval.ingest
```

By default only January 2024 to August 2025 is loaded. Add `--all` to load everything back to 2016.

The second command reads the plant documents in `docs/` so they can be searched. The first time, it downloads a small embedding model (about 70 MB).

**5. Ask something**

```sh
python -m app.agent "What was the PR in January 2024?"
```

Run `python -m app.agent` with no question to start a chat.

## How we know it's right

Two sets of test questions are run against the real assistant, and each answer is checked in two ways.

1. **Code checks.** Every figure in the answer is compared with the same figure worked out separately from the raw CSV. The checks also confirm it used the right dates and the right tool.
2. **A second AI as reviewer.** It reads the answer next to the raw tool output and flags any claim the data doesn't support.

| Question set | Questions | Passed code checks | Passed review |
|---|---|---|---|
| Core questions | 20 | 20 | 19 |
| Real-world questions, written separately | 30 | 30 | 25 |

The real-world set includes casual wording, dates outside the data, questions about other plants, requests for forecasts, and attempts to talk it into inventing a number. The remaining review flags are small wording issues, such as getting the runner-up wrong when ranking a long list. None of them were wrong headline figures.

Running both sets costs about US$3.20 in API usage:

```sh
python -m evals.spec_eval
python -m evals.client_eval
```

Day-to-day checks are free and take a few seconds:

```sh
python scripts/check.py
```

This runs the formatting rules, a scan that blocks API keys from being committed, and the unit tests. To run it automatically before every commit:

```sh
git config core.hooksPath .githooks
```

## Project layout

```
app/
  agent.py          the chat loop: question in, answer out
  tools/            one file per tool (energy, yield, performance ratio, ...)
  retrieval/        document search
  load_data.py      loads the CSV into Postgres
db/                 database tables
docs/               plant documentation the assistant can search
evals/              the test question sets and the reviewer
tests/              unit tests
scripts/check.py    the one command that checks everything
```

## Limits

Some things it can't do yet:

- It knows one plant. The tools assume Desert Gardens' size and sensors.
- There is no web page yet. You use it from the terminal.
- It can't estimate energy lost when the inverter hits its output limit (clipping), and it won't pretend to.
- Its document library is small: one overview of the plant.
- It doesn't forecast. It only reports what already happened.

## Data and credits

Plant data is provided by the [DKA Solar Centre](https://dkasolarcentre.com.au/), Alice Springs. The data is not included in this repository. Please read their [terms](https://dkasolarcentre.com.au/download/terms-conditions) before you download or share it. Larger extracts need their written consent, and any publication must credit the Centre.

This project does not have a license yet.
