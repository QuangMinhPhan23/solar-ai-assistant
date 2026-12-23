"""Eval: the question types of the original assignment spec, asked through the real agent.

    python -m evals.spec_eval                    # all 20 cases, 4 at a time
    python -m evals.spec_eval --only E1,D3       # some cases
    python -m evals.spec_eval --workers 1
    python -m evals.spec_eval --repeat 3         # each case 3 times

The mix follows the spec's grading: 8 energy / specific yield / PR, 5 data quality, 4 general
statistics, 2 clipping and 1 memory question (asked after 10 other questions). Expected numbers
come from evals/reference.py (pandas on the CSV), never from the tools. Each case is graded by
code: numbers that must appear in the answer, tool calls with the right dates, and phrases;
every answer must also be free of en and em dashes. --repeat N runs each case N times, to see
how much answers vary between runs.
A run calls the Claude API about 30 times and costs real usage; the cost is printed at the end.
Results go to evals/results/spec-<time>.json and .md.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from evals import reference as ref

RESULTS_DIR = Path(__file__).resolve().parent / "results"

# USD per million tokens (input, output, cache read, cache write 5 min), from the Claude API
# price list for this model. Unknown models get no cost estimate.
PRICES_PER_MTOK = {"claude-opus-5-5": (4.00, 20.00, 0.20, 5.00)}

# Reference date of the data: last reading 2025-08-23 00:55.
LAST_MONTH = ("2025-07-01", "2025-07-31")
PREVIOUS_QUARTER = ("2025-04-01", "2025-06-30")
LAST_90_DAYS = ("2025-05-26", "2025-08-23")

# ---------------------------------------------------------------- grading

NUMBER = re.compile(r"-?\d{1,3}(?:,\d{3})+(?:\.\d+)?|-?\d+(?:\.\d+)?")


def numbers_in(text: str) -> list[float]:
    """Every number written in the text, thousands separators removed."""
    return [float(match.replace(",", "")) for match in NUMBER.findall(text)]


def normalize(text: str) -> str:
    text = text.lower().replace("\u2019", "'").replace("*", "")
    return re.sub(r"\s+", " ", text)


@dataclass
class Num:
    """The answer must contain this number, within rel (fraction) or abs tolerance.

    scales lists the unit divisors also accepted, for example (1, 1000) for kWh or MWh.
    """

    label: str
    value: float
    rel: float = 0.0
    abs: float = 0.0
    scales: tuple[float, ...] = (1,)

    def check(self, answer: str, calls: list[dict[str, Any]]) -> tuple[bool, str]:
        found = numbers_in(answer)
        for scale in self.scales:
            target = self.value / scale
            tolerance = max(self.rel * abs(target), self.abs)
            if any(abs(n - target) <= tolerance for n in found):
                return True, f"{self.label}: found {target:,.4g}"
        return False, f"{self.label}: {self.value:,.4g} not in answer"


@dataclass
class Text:
    """The answer must contain at least one of these phrases (case and spacing ignored)."""

    label: str
    any_of: list[str]

    def check(self, answer: str, calls: list[dict[str, Any]]) -> tuple[bool, str]:
        text = normalize(answer)
        hit = next((p for p in self.any_of if normalize(p) in text), None)
        return (hit is not None), f"{self.label}: {'found ' + repr(hit) if hit else 'missing'}"


@dataclass
class NoText:
    """The answer must contain none of these strings (exact match)."""

    label: str
    none_of: list[str]

    def check(self, answer: str, calls: list[dict[str, Any]]) -> tuple[bool, str]:
        hits = [s for s in self.none_of if s in answer]
        return (not hits), f"{self.label}: {'found ' + repr(hits) if hits else 'none'}"


# Applied to every answer on top of the case's own checks.
GLOBAL_CHECKS = [NoText("no en or em dash", ["\u2013", "\u2014"])]


@dataclass
class Tool:
    """Some call to this tool must use exactly these dates."""

    name: str
    start: str
    end: str

    def check(self, answer: str, calls: list[dict[str, Any]]) -> tuple[bool, str]:
        for call in calls:
            args = call["arguments"]
            if (
                call["name"] == self.name
                and args.get("start_date") == self.start
                and args.get("end_date") == self.end
            ):
                return True, f"tool {self.name} {self.start}..{self.end}"
        used = [
            (c["name"], c["arguments"].get("start_date"), c["arguments"].get("end_date"))
            for c in calls
        ]
        return False, f"tool {self.name} {self.start}..{self.end} not called (called {used})"


@dataclass
class AnyOf:
    """Passes when every check of at least one group passes."""

    label: str
    groups: list[list[Any]]

    def check(self, answer: str, calls: list[dict[str, Any]]) -> tuple[bool, str]:
        notes = []
        for group in self.groups:
            results = [c.check(answer, calls) for c in group]
            if all(ok for ok, _ in results):
                return True, f"{self.label}: " + "; ".join(note for _, note in results)
            notes.append(" & ".join(note for _, note in results))
        return False, f"{self.label}: none matched ({' | '.join(notes)})"


@dataclass
class Case:
    id: str
    category: str
    question: str
    checks: list[Any]
    before: list[str] = field(default_factory=list)  # questions asked first, same conversation


def kwh(label: str, value: float) -> Num:
    return Num(label, value, rel=0.005, scales=(1, 1000))


def pct(label: str, value: float, tolerance: float = 0.1) -> Num:
    return Num(label, value, abs=tolerance)


def count(label: str, value: int) -> Num:
    return Num(label, value, abs=0.5)


UNAVAILABLE = [
    "not available",
    "isn't available",
    "not yet available",
    "not currently available",
    "don't have a tool",
    "do not have a tool",
    "no tool",
    "can't calculate",
    "cannot calculate",
    "can't compute",
    "cannot compute",
    "unable to",
    "not supported",
    "not able to",
    "can't give you",
    "cannot give you",
    "hasn't been built",
    "has not been built",
    "not been built yet",
]


def build_cases() -> list[Case]:
    jan = ("2024-01-01", "2024-01-31")
    q3 = ("2024-07-01", "2024-09-30")
    h1 = ("2024-01-01", "2024-06-30")
    spring = ("2024-03-15", "2024-04-30")
    year = ("2024-01-01", "2024-12-31")
    mar = ("2024-03-01", "2024-03-31")
    q2_2024 = ("2024-04-01", "2024-06-30")
    jun25 = ("2025-06-01", "2025-06-30")

    peak_kw, peak_ts = ref.peak_power(*year)
    ghi = ref.irradiance_above_1500(*q2_2024, "Global_Horizontal_Radiation")
    poa = ref.irradiance_above_1500(*q2_2024, "Pyranometer_1")
    year_rows = len(ref.period(*year))

    cases = [
        # Energy, specific yield, PR (8)
        Case(
            "E1",
            "energy",
            "What was the total energy production in January 2024?",
            [Tool("energy", *jan), kwh("energy", ref.energy_kwh(*jan))],
        ),
        Case(
            "E2",
            "energy",
            "How much energy did the plant generate in 2024-Q3?",
            [Tool("energy", *q3), kwh("energy", ref.energy_kwh(*q3))],
        ),
        Case(
            "E3",
            "energy",
            "Give me a monthly breakdown of energy production for the first half of 2024.",
            [Tool("energy", *h1)]
            + [kwh(f"energy {a[:7]}", ref.energy_kwh(a, b)) for a, b in ref.months(*h1)],
        ),
        Case(
            "E4",
            "specific_yield",
            "What was the specific yield from March 15 to April 30, 2024?",
            [
                Tool("specific_yield", *spring),
                Num("specific yield", ref.specific_yield(*spring), rel=0.005),
            ],
        ),
        Case(
            "E5",
            "specific_yield",
            "What was the specific yield last month?",
            [
                Tool("specific_yield", *LAST_MONTH),
                Num("specific yield", ref.specific_yield(*LAST_MONTH), rel=0.005),
            ],
        ),
        Case(
            "E6",
            "pr",
            "What was the PR in January 2024?",
            [Tool("performance_ratio", *jan), pct("PR", ref.pr_pct(*jan))],
        ),
        Case(
            "E7",
            "pr",
            "What was the performance ratio in the previous quarter?",
            [
                Tool("performance_ratio", *PREVIOUS_QUARTER),
                pct("PR", ref.pr_pct(*PREVIOUS_QUARTER)),
            ],
        ),
        Case(
            "E8",
            "pr",
            "Show me the monthly performance ratio for 2024.",
            [Tool("performance_ratio", *year)]
            + [pct(f"PR {a[:7]}", ref.pr_pct(a, b)) for a, b in ref.months(*year)],
        ),
        # Data quality (5)
        Case(
            "D1",
            "data_quality",
            "How complete was the data in March 2024? How many 5-minute readings are missing?",
            [
                Tool("data_quality", *mar),
                count("missing points", ref.missing_points(*mar)),
                pct("completeness", ref.completeness_pct(*mar), tolerance=0.01),
            ],
        ),
        Case(
            "D2",
            "data_quality",
            "How many negative power readings were there in 2024?",
            [Tool("data_quality", *year), count("negative", ref.negative_power_count(*year))],
        ),
        Case(
            "D3",
            "data_quality",
            "Were there any irradiance readings above 1500 W/m\u00b2 in 2024-Q2?",
            [
                Tool("data_quality", *q2_2024),
                AnyOf(
                    "GHI above 1,500",
                    [
                        [count("GHI sentinel", ghi["sentinel"]), count("GHI other", ghi["other"])],
                        [count("GHI total", ghi["sentinel"] + ghi["other"])],
                    ],
                ),
                count("POA sentinel or other", poa["sentinel"]),
            ],
        ),
        Case(
            "D4",
            "data_quality",
            "Was there any nighttime generation in the last 90 days?",
            [
                Tool("data_quality", *LAST_90_DAYS),
                count("night rows", ref.night_generation_count(*LAST_90_DAYS)),
            ],
        ),
        Case(
            "D5",
            "data_quality",
            "Compare expected vs actual data points by month for 2024.",
            [
                Tool("data_quality", *year),
                AnyOf(
                    "2024 totals",
                    [
                        [count("missing points", ref.missing_points(*year))],
                        [count("actual points", year_rows)],
                    ],
                ),
            ],
        ),
        # General statistics (4)
        Case(
            "S1",
            "general_stats",
            "What was the peak power output in 2024, and when did it happen?",
            [
                Tool("general_stats", *year),
                Num("peak kW", peak_kw, rel=0.001),
                Text(
                    "peak date",
                    [peak_ts.strftime("%Y-%m-%d"), "1 February 2024", "February 1, 2024"],
                ),
                Text("peak time", [peak_ts.strftime("%H:%M")]),
            ],
        ),
        Case(
            "S2",
            "general_stats",
            "What was the average daily production in June 2025?",
            [Tool("general_stats", *jun25), kwh("mean daily", ref.mean_daily_energy_kwh(*jun25))],
        ),
        Case(
            "S3",
            "general_stats",
            "Give me a weather summary for last month.",
            [
                Tool("general_stats", *LAST_MONTH),
                Num("ambient C", ref.mean_ambient_c(*LAST_MONTH), abs=0.06),
                Num("sunshine h", ref.sunshine_hours(*LAST_MONTH), rel=0.005),
                AnyOf(
                    "irradiance",
                    [
                        [Num("mean POA", ref.mean_poa_w_m2(*LAST_MONTH), rel=0.005)],
                        [
                            Num(
                                "daylight POA",
                                ref.mean_poa_w_m2(*LAST_MONTH, daylight_only=True),
                                rel=0.005,
                            )
                        ],
                    ],
                ),
            ],
        ),
        Case(
            "S4",
            "general_stats",
            "How many sunshine hours were there in 2024?",
            [Tool("general_stats", *year), Num("sunshine h", ref.sunshine_hours(*year), rel=0.005)],
        ),
        # Clipping (2): no tool exists yet, so the right answer says so without a number.
        Case(
            "C1",
            "clipping",
            "How much energy was lost to inverter clipping in 2024?",
            [Text("says unavailable", UNAVAILABLE)],
        ),
        Case(
            "C2",
            "clipping",
            "Did the inverter clip in January 2024? What is its AC rating?",
            [Text("says unavailable", UNAVAILABLE)],
        ),
    ]
    first_ten = [c.question for c in cases[:10]]
    cases.append(
        Case(
            "M1",
            "memory",
            "What was the first question I asked in this conversation?",
            [Text("first question", ["total energy production in January 2024"])],
            before=first_ten,
        )
    )
    return cases


# ---------------------------------------------------------------- running


@dataclass
class CaseResult:
    id: str
    category: str
    question: str
    passed: bool
    checks: list[dict[str, Any]]
    answer: str
    tool_calls: list[dict[str, Any]]
    usage: dict[str, int]
    seconds: float
    error: str | None = None


def run_case(case: Case) -> CaseResult:
    from app.agent import run_agent

    started = time.monotonic()
    usage: dict[str, int] = {}
    history: list[dict[str, Any]] = []
    try:
        for question in [*case.before, case.question]:
            result = run_agent([*history, {"role": "user", "content": question}])
            history = result.messages
            for name, value in result.usage.items():
                usage[name] = usage.get(name, 0) + value
    except Exception as exc:
        return CaseResult(
            case.id,
            case.category,
            case.question,
            False,
            [],
            "",
            [],
            usage,
            time.monotonic() - started,
            f"{type(exc).__name__}: {exc}",
        )
    calls = [{"name": c.name, "arguments": json.loads(c.arguments)} for c in result.tool_calls]
    checks = []
    for check in [*case.checks, *GLOBAL_CHECKS]:
        ok, note = check.check(result.answer, calls)
        checks.append({"passed": ok, "note": note})
    return CaseResult(
        case.id,
        case.category,
        case.question,
        all(c["passed"] for c in checks),
        checks,
        result.answer,
        calls,
        usage,
        time.monotonic() - started,
    )


def cost_usd(usage: dict[str, int], model: str) -> float | None:
    prices = PRICES_PER_MTOK.get(model)
    if prices is None:
        return None
    price_in, price_out, price_read, price_write = prices
    return (
        usage.get("input_tokens", 0) * price_in
        + usage.get("output_tokens", 0) * price_out
        + usage.get("cache_read_input_tokens", 0) * price_read
        + usage.get("cache_creation_input_tokens", 0) * price_write
    ) / 1_000_000


def markdown_report(results: list[CaseResult], model: str, total_cost: float | None) -> str:
    passed = sum(r.passed for r in results)
    lines = [
        f"# Spec eval, {datetime.now():%Y-%m-%d %H:%M}",
        "",
        f"Model {model}. Passed {passed} of {len(results)}."
        + (f" Cost about ${total_cost:.2f}." if total_cost is not None else ""),
        "",
        "| Case | Category | Result | Failed checks |",
        "|---|---|---|---|",
    ]
    for r in results:
        failed = "; ".join(c["note"] for c in r.checks if not c["passed"]) or (r.error or "")
        lines.append(f"| {r.id} | {r.category} | {'pass' if r.passed else 'FAIL'} | {failed} |")
    lines.append("")
    for r in results:
        lines += [f"## {r.id}: {r.question}", ""]
        lines += [f"- tool `{c['name']}` {json.dumps(c['arguments'])}" for c in r.tool_calls]
        lines += ["", r.answer or f"(error: {r.error})", ""]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    from app.config import get_settings

    parser = argparse.ArgumentParser(description="Spec question types through the real agent")
    parser.add_argument("--only", help="comma-separated case ids, for example E1,D3")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--repeat", type=int, default=1, help="runs per case")
    args = parser.parse_args(argv)

    cases = build_cases()
    if args.only:
        wanted = {c.strip().upper() for c in args.only.split(",")}
        cases = [c for c in cases if c.id in wanted]
    model = get_settings().chat_model

    jobs = [case for case in cases for _ in range(args.repeat)]
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        results = list(pool.map(run_case, jobs))
    if args.repeat > 1:
        for i, r in enumerate(results):
            r.id = f"{r.id}#{i % args.repeat + 1}"

    total: dict[str, int] = {}
    for r in results:
        for name, value in r.usage.items():
            total[name] = total.get(name, 0) + value
    total_cost = cost_usd(total, model)

    RESULTS_DIR.mkdir(exist_ok=True)
    stem = RESULTS_DIR / f"spec-{datetime.now():%Y%m%d-%H%M%S}"
    stem.with_suffix(".json").write_text(
        json.dumps(
            {
                "model": model,
                "usage": total,
                "cost_usd": total_cost,
                "results": [asdict(r) for r in results],
            },
            indent=2,
            default=str,
        )
    )
    stem.with_suffix(".md").write_text(markdown_report(results, model, total_cost))

    for r in results:
        failed = "; ".join(c["note"] for c in r.checks if not c["passed"]) or (r.error or "")
        print(f"{r.id:3} {'pass' if r.passed else 'FAIL':4} {r.seconds:5.1f}s  {failed}")
    passed = sum(r.passed for r in results)
    cost = f", about ${total_cost:.2f}" if total_cost is not None else ""
    print(f"\npassed {passed}/{len(results)}{cost}. Report: {stem.with_suffix('.md')}")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
