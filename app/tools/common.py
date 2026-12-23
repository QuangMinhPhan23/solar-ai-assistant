"""Shared pieces for every tool: input models, aggregation whitelist, time buckets, coverage,
structured errors, and the ToolSpec that turns a tool into a Claude tool definition.

Rules every tool follows:
- A range covers start_date 00:00 up to but not including end_date + 1 day, so the last day is
  fully included.
- Aggregation goes through AGGREGATION_UNITS, a whitelist, to a date_trunc unit that is passed to
  SQL as a parameter.
- A breakdown has at most MAX_BREAKDOWN_ROWS rows; a longer one is a ToolError asking for a
  narrower range or a coarser aggregation, checked before any query runs.
- Expected intervals come from the calendar (one per 5 minutes), not from the data, so missing
  periods show up as low coverage.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from functools import lru_cache
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

from app.database import fetch_one

INTERVAL = timedelta(minutes=5)
MAX_BREAKDOWN_ROWS = 400

# Irradiance thresholds, W/m2
POA_DAYLIGHT_MIN_W_M2 = 10.0  # below this, a sample counts as night (spec)
IRRADIANCE_MAX_W_M2 = 1500.0  # above this, irradiance is physically unrealistic (spec)
SENTINEL_MIN_W_M2 = 99999.0  # the logger writes 99999.9 (stored as 99999.898) for a dead sensor
SUNSHINE_MIN_W_M2 = 120.0  # WMO sunshine threshold (defined on direct beam irradiance)

Aggregation = Literal["default", "hourly", "daily", "monthly", "yearly"]

# Whitelist: aggregation name -> Postgres date_trunc unit. "default" means no breakdown.
AGGREGATION_UNITS: dict[str, str | None] = {
    "default": None,
    "hourly": "hour",
    "daily": "day",
    "monthly": "month",
    "yearly": "year",
}

PERIOD_LABEL_FORMATS = {
    "hour": "%Y-%m-%d %H:00",
    "day": "%Y-%m-%d",
    "month": "%Y-%m",
    "year": "%Y",
}


class DateRangeInput(BaseModel):
    start_date: date = Field(description="First day of the period, inclusive, YYYY-MM-DD.")
    end_date: date = Field(description="Last day of the period, inclusive, YYYY-MM-DD.")

    @model_validator(mode="after")
    def _ordered(self) -> DateRangeInput:
        if self.end_date < self.start_date:
            raise ValueError(
                f"end_date {self.end_date} is before start_date {self.start_date}; swap them"
            )
        return self

    @property
    def start(self) -> datetime:
        return datetime.combine(self.start_date, time.min)

    @property
    def end_exclusive(self) -> datetime:
        """Midnight after end_date: queries use ts < end_exclusive."""
        return datetime.combine(self.end_date + timedelta(days=1), time.min)


class AggregatedRangeInput(DateRangeInput):
    aggregation: Aggregation = Field(
        default="default",
        description=(
            "Breakdown: 'default' returns only the total for the period; 'hourly', 'daily', "
            "'monthly' or 'yearly' add one row per period (at most 400 rows)."
        ),
    )

    @property
    def unit(self) -> str | None:
        return AGGREGATION_UNITS[self.aggregation]


class ToolError(BaseModel):
    """A structured error returned to the model instead of raising."""

    error: str = Field(description="Machine-readable code.")
    message: str
    hint: str | None = None


class Coverage(BaseModel):
    intervals_expected: int = Field(description="5-minute slots in the period, from the calendar.")
    intervals_with_power: int = Field(description="Slots with a non-null power reading.")
    coverage_pct: float = Field(
        description=(
            "intervals_with_power / intervals_expected * 100: the share of 5-minute slots with "
            "a power value. Not the share of rows that exist (data_quality completeness_pct)."
        )
    )


def make_coverage(with_power: int, expected: int) -> Coverage:
    pct = 100.0 * with_power / expected if expected else 0.0
    return Coverage(
        intervals_expected=expected,
        intervals_with_power=with_power,
        coverage_pct=round(pct, 2),
    )


# ---------------------------------------------------------------- time buckets


def truncate(ts: datetime, unit: str) -> datetime:
    """Python twin of Postgres date_trunc for the whitelisted units."""
    if unit == "hour":
        return ts.replace(minute=0, second=0, microsecond=0)
    if unit == "day":
        return datetime.combine(ts.date(), time.min)
    if unit == "month":
        return datetime(ts.year, ts.month, 1)
    if unit == "year":
        return datetime(ts.year, 1, 1)
    raise ValueError(f"unit not in whitelist: {unit!r}")


def next_bucket(ts: datetime, unit: str) -> datetime:
    """Start of the bucket after the one starting at ts."""
    if unit == "hour":
        return ts + timedelta(hours=1)
    if unit == "day":
        return ts + timedelta(days=1)
    if unit == "month":
        return datetime(ts.year + ts.month // 12, ts.month % 12 + 1, 1)
    if unit == "year":
        return datetime(ts.year + 1, 1, 1)
    raise ValueError(f"unit not in whitelist: {unit!r}")


def count_buckets(start: datetime, end_exclusive: datetime, unit: str | None) -> int:
    """Number of buckets a range splits into, computed arithmetically (no list is built)."""
    if unit is None:
        return 1
    if unit == "hour":
        span = end_exclusive - truncate(start, "hour")
        return -(-span // timedelta(hours=1))
    if unit == "day":
        return (end_exclusive.date() - start.date()).days + (end_exclusive.time() != time.min)
    last = end_exclusive - INTERVAL
    if unit == "month":
        return (last.year - start.year) * 12 + last.month - start.month + 1
    if unit == "year":
        return last.year - start.year + 1
    raise ValueError(f"unit not in whitelist: {unit!r}")


@dataclass(frozen=True)
class Bucket:
    key: datetime | None  # date_trunc value as SQL returns it; None for the single default bucket
    label: str
    start: datetime  # clipped to the requested range
    end_exclusive: datetime  # clipped to the requested range

    @property
    def intervals_expected(self) -> int:
        return (self.end_exclusive - self.start) // INTERVAL


def plan_buckets(
    start: datetime, end_exclusive: datetime, unit: str | None
) -> list[Bucket] | ToolError:
    """Every bucket of the range, empty ones included, or a ToolError beyond the row cap."""
    if unit is None:
        label = f"{start.date()} to {(end_exclusive - timedelta(days=1)).date()}"
        return [Bucket(None, label, start, end_exclusive)]
    n = count_buckets(start, end_exclusive, unit)
    if n > MAX_BREAKDOWN_ROWS:
        return too_many_rows(n, unit)
    buckets = []
    cursor = truncate(start, unit)
    while cursor < end_exclusive:
        nxt = next_bucket(cursor, unit)
        buckets.append(
            Bucket(
                key=cursor,
                label=cursor.strftime(PERIOD_LABEL_FORMATS[unit]),
                start=max(cursor, start),
                end_exclusive=min(nxt, end_exclusive),
            )
        )
        cursor = nxt
    return buckets


# ---------------------------------------------------------------- rankings

RANK_SIZE = 5


class RankedPeriod(BaseModel):
    rank: int = Field(description="1 is the highest in `highest` and the lowest in `lowest`.")
    period: str
    value: float
    coverage_pct: float = Field(description="Share of the period's 5-minute slots with power.")


class Ranking(BaseModel):
    measure: str = Field(description="The breakdown field that was ranked.")
    highest: list[RankedPeriod] = Field(description="Up to 5 periods, highest value first.")
    lowest: list[RankedPeriod] = Field(description="Up to 5 periods, lowest value first.")
    ranked_periods: int = Field(description="How many periods took part in the ranking.")
    left_out: list[str] = Field(
        description=(
            "Periods not ranked: the data starts or ends inside them, the requested range cuts "
            "them, they have no value, or (meter rankings) their meter change also covers an "
            "earlier gap. Say so when one would change the answer."
        )
    )


def is_whole_period(bucket: Bucket, unit: str, data: DataRange) -> bool:
    """True when the bucket is a full calendar period and the data spans all of it."""
    if bucket.key is None:
        return False
    period_end = next_bucket(bucket.key, unit)
    return (
        bucket.start == bucket.key
        and bucket.end_exclusive == period_end
        and data.first_ts <= bucket.key
        and data.last_ts >= period_end - INTERVAL
    )


def rank_periods(
    items: list[tuple[Bucket, float | None, float]],
    unit: str | None,
    measure: str,
    data: DataRange | None,
    size: int = RANK_SIZE,
) -> Ranking | None:
    """Top and bottom periods by value, from (bucket, value, coverage_pct) items.

    Only whole periods with a value are ranked; the rest are listed in left_out. Equal values
    keep time order. None when there is no breakdown or fewer than two periods to rank.
    """
    if unit is None or data is None:
        return None
    ranked, left_out = [], []
    for bucket, value, coverage in items:
        if value is None or not is_whole_period(bucket, unit, data):
            left_out.append(bucket.label)
        else:
            ranked.append((bucket.label, value, coverage))
    if len(ranked) < 2:
        return None

    def take(order: list[tuple[str, float, float]]) -> list[RankedPeriod]:
        return [
            RankedPeriod(rank=i, period=label, value=value, coverage_pct=coverage)
            for i, (label, value, coverage) in enumerate(order[:size], start=1)
        ]

    return Ranking(
        measure=measure,
        highest=take(sorted(ranked, key=lambda r: -r[1])),
        lowest=take(sorted(ranked, key=lambda r: r[1])),
        ranked_periods=len(ranked),
        left_out=left_out,
    )


RANKINGS_DESCRIPTION = (
    "Highest and lowest periods of the breakdown, worked out in code. Use these for best, "
    "worst, top-N, runner-up and lowest questions instead of sorting the breakdown yourself."
)


UNIT_ADJECTIVES = {"hour": "An hourly", "day": "A daily", "month": "A monthly", "year": "A yearly"}


def too_many_rows(n: int, unit: str) -> ToolError:
    """unit is a date_trunc unit: hour, day, month or year."""
    return ToolError(
        error="breakdown_too_large",
        message=(
            f"{UNIT_ADJECTIVES[unit]} breakdown of this range has {n} rows; "
            f"the limit is {MAX_BREAKDOWN_ROWS}."
        ),
        hint="Use a narrower date range or a coarser aggregation (daily, monthly or yearly).",
    )


# ---------------------------------------------------------------- data range checks


@dataclass(frozen=True)
class DataRange:
    first_ts: datetime
    last_ts: datetime
    row_count: int


@lru_cache(maxsize=1)
def get_data_range() -> DataRange | None:
    """First and last timestamp in solar_readings, read once and cached. None if empty."""
    row = fetch_one(
        "SELECT min(ts) AS first_ts, max(ts) AS last_ts, count(*) AS row_count FROM solar_readings"
    )
    if not row or row["row_count"] == 0:
        return None
    return DataRange(row["first_ts"], row["last_ts"], row["row_count"])


def check_against_data(params: DateRangeInput) -> ToolError | None:
    """A ToolError when the table is empty or the range lies wholly outside the data."""
    data = get_data_range()
    if data is None:
        return ToolError(
            error="no_data_loaded",
            message="solar_readings is empty.",
            hint="Run: python -m app.load_data --csv data/5-Site_DG-PV1-DB-DG-M1A.csv",
        )
    if params.end_exclusive <= data.first_ts or params.start > data.last_ts:
        return ToolError(
            error="outside_data_range",
            message=(
                f"No data between {params.start_date} and {params.end_date}. "
                f"Data covers {data.first_ts} to {data.last_ts}."
            ),
            hint="Ask for a period inside the data range.",
        )
    return None


def no_rows_error(params: DateRangeInput, what: str) -> ToolError:
    return ToolError(
        error="no_valid_rows",
        message=f"No {what} between {params.start_date} and {params.end_date}.",
        hint="The period may fall in a data gap; try a wider range or call data_quality.",
    )


# ---------------------------------------------------------------- helpers


def rnd(value: float | None, digits: int = 2) -> float | None:
    """Round in Python (Postgres has no round(double precision, int)). None stays None."""
    return None if value is None else round(float(value), digits)


def range_params(params: DateRangeInput, **extra: Any) -> dict[str, Any]:
    """The SQL parameters every range query uses, plus any extra ones."""
    return {"start": params.start, "end_exclusive": params.end_exclusive, **extra}


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    input_model: type[BaseModel]
    run: Callable[[Any], BaseModel]

    def claude_definition(self) -> dict[str, Any]:
        """The tool as the Messages API takes it: name, description and a JSON Schema."""
        return {
            "name": self.name,
            "description": self.description,
            "input_schema": self.input_model.model_json_schema(),
        }
