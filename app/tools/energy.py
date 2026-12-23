"""Function 1: total AC energy production.

Energy is the sum of 5-minute AC power readings times the interval:
    energy_kwh = SUM(active_power_kw) * interval_hours
over rows where active_power is not null and >= 0 (negative values are night-time draw).
Duplicate timestamps are counted once. Gaps in the data are not filled, so where coverage is
below 100% this sum undercounts. Each result therefore also carries:
- coverage: 5-minute slots with a power reading against slots in the calendar period, and
- meter_delta_kwh: the change of the cumulative meter (Active_Energy_Delivered_Received) over
  the same rows, with the rollover at 10,000,000 kWh added back. The meter keeps counting
  through gaps, so it is the cross-check for the power sum. It is a net reading, so it also
  includes the small night-time draw.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from pydantic import BaseModel, Field

from app.config import get_settings
from app.database import fetch_all
from app.tools.common import (
    AggregatedRangeInput,
    Bucket,
    Coverage,
    DateRangeInput,
    ToolError,
    ToolSpec,
    check_against_data,
    make_coverage,
    no_rows_error,
    plan_buckets,
    range_params,
    rnd,
)

ENERGY_BY_BUCKET = """
WITH readings AS (
    SELECT DISTINCT ON (ts) *
    FROM solar_readings
    WHERE ts >= %(start)s AND ts < %(end_exclusive)s
    ORDER BY ts, id
)
SELECT date_trunc(%(unit)s::text, ts) AS bucket,
       coalesce(sum(active_power) FILTER (WHERE active_power >= 0), 0) * %(interval_hours)s
           AS energy_kwh,
       count(*) FILTER (WHERE active_power IS NOT NULL) AS intervals_with_power,
       count(*) FILTER (WHERE active_power >= 0) AS intervals_used
FROM readings
GROUP BY 1
"""

# Meter deltas between consecutive non-null readings; a drop of more than half the rollover
# value is a rollover, so the rollover value is added back. Each delta belongs to the bucket of
# its later reading.
METER_BY_BUCKET = """
WITH readings AS (
    SELECT DISTINCT ON (ts) ts, id, active_energy_delivered_received AS meter_kwh
    FROM solar_readings
    WHERE ts >= %(start)s AND ts < %(end_exclusive)s
      AND active_energy_delivered_received IS NOT NULL
    ORDER BY ts, id
),
deltas AS (
    SELECT ts, meter_kwh - lag(meter_kwh) OVER (ORDER BY ts) AS delta_kwh
    FROM readings
)
SELECT date_trunc(%(unit)s::text, ts) AS bucket,
       sum(CASE WHEN delta_kwh < -%(rollover_kwh)s / 2 THEN delta_kwh + %(rollover_kwh)s
                ELSE delta_kwh END) AS meter_delta_kwh
FROM deltas
WHERE delta_kwh IS NOT NULL
GROUP BY 1
"""


METER_ROLLOVERS = """
WITH readings AS (
    SELECT DISTINCT ON (ts) ts, id, active_energy_delivered_received AS meter_kwh
    FROM solar_readings
    WHERE ts >= %(start)s AND ts < %(end_exclusive)s
      AND active_energy_delivered_received IS NOT NULL
    ORDER BY ts, id
),
deltas AS (
    SELECT ts, meter_kwh - lag(meter_kwh) OVER (ORDER BY ts) AS delta_kwh
    FROM readings
)
SELECT ts FROM deltas WHERE delta_kwh < -%(rollover_kwh)s / 2 ORDER BY ts
"""


class EnergyInput(AggregatedRangeInput):
    pass


class EnergyRow(BaseModel):
    period: str
    energy_kwh: float = Field(description="Sum of 5-minute power, kWh.")
    meter_delta_kwh: float | None = Field(description="Cumulative meter change, kWh.")
    coverage_pct: float
    intervals_with_power: int
    intervals_expected: int


class EnergyOutput(BaseModel):
    start_date: str
    end_date: str
    aggregation: str
    total_energy_kwh: float = Field(description="Sum of 5-minute AC power readings, kWh.")
    meter_delta_kwh: float | None = Field(
        description="Cumulative meter change over the same period, kWh (cross-check)."
    )
    power_sum_vs_meter_pct: float | None = Field(
        description="total_energy_kwh / meter_delta_kwh * 100; well below 100 means gaps."
    )
    meter_rollovers: list[datetime] = Field(
        default_factory=list,
        description=(
            "Times the cumulative meter wrapped from 10,000,000 kWh back to 0 in the period. "
            "meter_delta_kwh already adds each wrap back."
        ),
    )
    coverage: Coverage
    breakdown: list[EnergyRow] | None = None
    method: str = (
        "energy_kwh = SUM(active_power_kw >= 0) * 5/60 h; gaps are not filled, so coverage "
        "below 100% means an undercount; meter_delta_kwh is the gap-free cross-check."
    )


@dataclass(frozen=True)
class BucketEnergy:
    bucket: Bucket
    energy_kwh: float
    meter_delta_kwh: float | None
    intervals_with_power: int
    intervals_used: int


def compute_energy(params: AggregatedRangeInput) -> list[BucketEnergy] | ToolError:
    """Energy, meter delta and counts for every bucket of the range (empty buckets included)."""
    error = check_against_data(params)
    if error:
        return error
    buckets = plan_buckets(params.start, params.end_exclusive, params.unit)
    if isinstance(buckets, ToolError):
        return buckets

    settings = get_settings()
    sql_params = range_params(
        params,
        unit=params.unit,
        interval_hours=settings.interval_hours,
        rollover_kwh=settings.meter_rollover_kwh,
    )
    energy_rows = {r["bucket"]: r for r in fetch_all(ENERGY_BY_BUCKET, sql_params)}
    meter_rows = {r["bucket"]: r for r in fetch_all(METER_BY_BUCKET, sql_params)}

    result = []
    for bucket in buckets:
        row = energy_rows.get(bucket.key)
        meter = meter_rows.get(bucket.key)
        result.append(
            BucketEnergy(
                bucket=bucket,
                energy_kwh=float(row["energy_kwh"]) if row else 0.0,
                meter_delta_kwh=float(meter["meter_delta_kwh"]) if meter else None,
                intervals_with_power=row["intervals_with_power"] if row else 0,
                intervals_used=row["intervals_used"] if row else 0,
            )
        )
    if sum(b.intervals_used for b in result) == 0:
        return no_rows_error(params, "valid power readings")
    return result


def total_meter_delta(rows: list[BucketEnergy]) -> float | None:
    deltas = [r.meter_delta_kwh for r in rows if r.meter_delta_kwh is not None]
    return sum(deltas) if deltas else None


def meter_rollovers(params: DateRangeInput) -> list[datetime]:
    """Timestamps where the cumulative meter wrapped back to 0 within the period."""
    sql_params = range_params(params, rollover_kwh=get_settings().meter_rollover_kwh)
    return [r["ts"] for r in fetch_all(METER_ROLLOVERS, sql_params)]


def run(params: EnergyInput) -> EnergyOutput | ToolError:
    rows = compute_energy(params)
    if isinstance(rows, ToolError):
        return rows

    total = sum(r.energy_kwh for r in rows)
    meter = total_meter_delta(rows)
    breakdown = None
    if params.unit is not None:
        breakdown = [
            EnergyRow(
                period=r.bucket.label,
                energy_kwh=rnd(r.energy_kwh),
                meter_delta_kwh=rnd(r.meter_delta_kwh),
                coverage_pct=make_coverage(
                    r.intervals_with_power, r.bucket.intervals_expected
                ).coverage_pct,
                intervals_with_power=r.intervals_with_power,
                intervals_expected=r.bucket.intervals_expected,
            )
            for r in rows
        ]
    return EnergyOutput(
        start_date=str(params.start_date),
        end_date=str(params.end_date),
        aggregation=params.aggregation,
        total_energy_kwh=rnd(total),
        meter_delta_kwh=rnd(meter),
        power_sum_vs_meter_pct=rnd(100 * total / meter) if meter else None,
        coverage=make_coverage(
            sum(r.intervals_with_power for r in rows),
            sum(r.bucket.intervals_expected for r in rows),
        ),
        meter_rollovers=meter_rollovers(params),
        breakdown=breakdown,
    )


TOOL = ToolSpec(
    name="energy",
    description=(
        "Total AC energy production in kWh for a date range, optionally broken down hourly, "
        "daily, monthly or yearly. Computed as the sum of 5-minute power readings (negative "
        "night draw excluded). Also returns data coverage and the cumulative meter delta as a "
        "cross-check: when coverage is below 100% the power sum undercounts."
    ),
    input_model=EnergyInput,
    run=run,
)
