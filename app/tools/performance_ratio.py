"""Function 3: temperature-corrected performance ratio, percent.

    PR_temp = SUM(P_AC * dt) / SUM(P_STC * G_POA / G_ref * dt * (1 + gamma * (T_cell - 25))) * 100

P_AC is active_power (kW), G_POA is pyranometer_1 (plane-of-array irradiance, W/m2), T_cell is
temperature_probe_1 (module temperature, degrees C), dt is 5/60 h, P_STC is 1,058.4 kW,
G_ref is 1,000 W/m2 and gamma is -0.004 per degree C. Numerator and denominator are summed over
the same rows: power not null and >= 0, POA between 10 and 1,500 W/m2 (daylight, and below the
physical limit, which also drops the 99999.9 sentinel), and module temperature not null.
Duplicate timestamps are counted once. GHI is never used: it is stuck at a sentinel for weeks.

The module probe reads about 17.5 degrees C above ambient at night, so it is a module
temperature rather than a true cell temperature; by day it is used as T_cell, as the spec says.
A low PR (monthly 23% to 67%, about 42% overall) is what this data shows, likely including
curtailment; it is not a calculation error.
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.config import get_settings
from app.database import fetch_all
from app.tools.common import (
    IRRADIANCE_MAX_W_M2,
    POA_DAYLIGHT_MIN_W_M2,
    RANKINGS_DESCRIPTION,
    AggregatedRangeInput,
    Coverage,
    Ranking,
    ToolError,
    ToolSpec,
    check_against_data,
    get_data_range,
    make_coverage,
    no_rows_error,
    plan_buckets,
    range_params,
    rank_periods,
    rnd,
)

PR_BY_BUCKET = """
WITH readings AS (
    SELECT DISTINCT ON (ts) *
    FROM solar_readings
    WHERE ts >= %(start)s AND ts < %(end_exclusive)s
    ORDER BY ts, id
),
flagged AS (
    SELECT ts, active_power, pyranometer_1, temperature_probe_1,
           (active_power >= 0
            AND pyranometer_1 BETWEEN %(poa_min)s AND %(irradiance_max)s
            AND temperature_probe_1 IS NOT NULL) AS pr_valid
    FROM readings
)
SELECT date_trunc(%(unit)s::text, ts) AS bucket,
       coalesce(sum(active_power * %(interval_hours)s) FILTER (WHERE pr_valid), 0)
           AS actual_kwh,
       coalesce(sum(%(p_stc_kw)s * (pyranometer_1 / %(g_ref_w_m2)s) * %(interval_hours)s
                    * (1 + %(gamma_per_c)s * (temperature_probe_1 - 25)))
                FILTER (WHERE pr_valid), 0) AS reference_kwh,
       count(*) FILTER (WHERE pr_valid) AS intervals_used,
       count(*) FILTER (WHERE active_power IS NOT NULL) AS intervals_with_power
FROM flagged
GROUP BY 1
"""


class PerformanceRatioInput(AggregatedRangeInput):
    pass


class PerformanceRatioRow(BaseModel):
    period: str
    pr_pct: float | None = Field(description="None when the period has no valid daylight rows.")
    intervals_used: int
    coverage_pct: float


class PerformanceRatioOutput(BaseModel):
    start_date: str
    end_date: str
    aggregation: str
    pr_pct: float = Field(description="Temperature-corrected performance ratio, percent.")
    actual_energy_kwh: float = Field(
        description=(
            "Numerator: AC energy on the rows PR uses only, kWh. Not the period's production: "
            "use the energy tool for that."
        )
    )
    reference_energy_kwh: float = Field(
        description="Denominator: temperature-corrected expected energy on the same rows, kWh."
    )
    intervals_used: int = Field(description="Daylight 5-minute rows that passed the PR filter.")
    coverage: Coverage
    breakdown: list[PerformanceRatioRow] | None = None
    rankings: list[Ranking] | None = Field(default=None, description=RANKINGS_DESCRIPTION)
    method: str = (
        "PR = SUM(P_AC*dt) / SUM(1058.4 kW * POA/1000 * dt * (1 - 0.004*(T_module - 25))) * 100 "
        "on rows with power >= 0, 10 <= POA <= 1500 W/m2 and module temperature present."
    )


def rankings_or_none(items: list, unit: str | None) -> list[Ranking] | None:
    ranking = rank_periods(items, unit, "pr_pct", get_data_range())
    return None if ranking is None else [ranking]


def run(params: PerformanceRatioInput) -> PerformanceRatioOutput | ToolError:
    error = check_against_data(params)
    if error:
        return error
    buckets = plan_buckets(params.start, params.end_exclusive, params.unit)
    if isinstance(buckets, ToolError):
        return buckets

    settings = get_settings()
    rows = {
        r["bucket"]: r
        for r in fetch_all(
            PR_BY_BUCKET,
            range_params(
                params,
                unit=params.unit,
                interval_hours=settings.interval_hours,
                p_stc_kw=settings.dc_capacity_kwp,
                g_ref_w_m2=settings.reference_irradiance,
                gamma_per_c=settings.temp_coeff,
                poa_min=POA_DAYLIGHT_MIN_W_M2,
                irradiance_max=IRRADIANCE_MAX_W_M2,
            ),
        )
    }

    def pr(actual_kwh: float, reference_kwh: float) -> float | None:
        return 100.0 * actual_kwh / reference_kwh if reference_kwh > 0 else None

    actual_total = reference_total = 0.0
    used_total = with_power_total = expected_total = 0
    breakdown = []
    rank_items = []
    for bucket in buckets:
        row = rows.get(bucket.key)
        actual = float(row["actual_kwh"]) if row else 0.0
        reference = float(row["reference_kwh"]) if row else 0.0
        used = row["intervals_used"] if row else 0
        with_power = row["intervals_with_power"] if row else 0
        actual_total += actual
        reference_total += reference
        used_total += used
        with_power_total += with_power
        expected_total += bucket.intervals_expected
        coverage_pct = make_coverage(with_power, bucket.intervals_expected).coverage_pct
        rank_items.append((bucket, rnd(pr(actual, reference)), coverage_pct))
        breakdown.append(
            PerformanceRatioRow(
                period=bucket.label,
                pr_pct=rnd(pr(actual, reference)),
                intervals_used=used,
                coverage_pct=coverage_pct,
            )
        )

    total_pr = pr(actual_total, reference_total)
    if total_pr is None:
        return no_rows_error(params, "daylight rows with valid power, POA and module temperature")
    return PerformanceRatioOutput(
        start_date=str(params.start_date),
        end_date=str(params.end_date),
        aggregation=params.aggregation,
        pr_pct=rnd(total_pr),
        actual_energy_kwh=rnd(actual_total),
        reference_energy_kwh=rnd(reference_total),
        intervals_used=used_total,
        coverage=make_coverage(with_power_total, expected_total),
        breakdown=breakdown if params.unit is not None else None,
        rankings=rankings_or_none(rank_items, params.unit),
    )


TOOL = ToolSpec(
    name="performance_ratio",
    description=(
        "Temperature-corrected performance ratio (PR, percent) for a date range, optionally "
        "broken down hourly, daily, monthly or yearly. Uses plane-of-array irradiance "
        "(Pyranometer_1) and module temperature (Temperature_Probe_1) on daylight rows with "
        "valid readings; numerator and denominator use the same rows."
    ),
    input_model=PerformanceRatioInput,
    run=run,
)
