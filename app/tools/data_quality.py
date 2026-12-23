"""Function 5: data quality assessment on the raw rows (no filter, duplicates included).

Reports, for the period:
- null count and percent per column (nulls are empty fields in the source CSV);
- negative power: count, minimum (kW) and energy (kWh); these are small night-time draws;
- irradiance above 1,500 W/m2, per irradiance column, with the 99999.9 logger sentinel counted
  separately from other high values (on GHI the sentinel runs for weeks in July and August 2025,
  and a drift above 1,500 W/m2 appears in March and April 2024);
- night generation: power > 0 while POA < 10 W/m2, with the energy involved and a count of
  every flagged row by hour of day. The spec's rule
  ("power above 5% of minimum daytime production") is degenerate on this data, since the minimum
  daytime power is about 0.26 kW, so every positive reading below 10 W/m2 POA is reported. These
  rows are mostly real dawn and dusk output and the energy tool keeps them;
- temperature outliers: ambient outside -10 to 60 degrees C, module outside -10 to 100 degrees C;
- duplicate timestamps;
- expected against actual 5-minute points per day or month, with wholly missing periods included;
- the first 20 timestamps of each issue, in time order.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.config import get_settings
from app.database import fetch_all
from app.tools.common import (
    IRRADIANCE_MAX_W_M2,
    MAX_BREAKDOWN_ROWS,
    POA_DAYLIGHT_MIN_W_M2,
    SENTINEL_MIN_W_M2,
    DateRangeInput,
    Ranking,
    ToolError,
    ToolSpec,
    check_against_data,
    get_data_range,
    no_rows_error,
    plan_buckets,
    range_params,
    rank_periods,
    rnd,
)

SAMPLE_LIMIT = 20
AMBIENT_RANGE_C = (-10.0, 60.0)
MODULE_RANGE_C = (-10.0, 100.0)

NULLS = """
SELECT count(*) AS total_rows,
       count(DISTINCT ts) AS distinct_timestamps,
       count(*) - count(current_phase_average_mean) AS current_phase_average_mean,
       count(*) - count(active_energy_delivered_received) AS active_energy_delivered_received,
       count(*) - count(active_power) AS active_power,
       count(*) - count(wind_speed) AS wind_speed,
       count(*) - count(weather_temperature_celsius) AS weather_temperature_celsius,
       count(*) - count(global_horizontal_radiation) AS global_horizontal_radiation,
       count(*) - count(wind_direction) AS wind_direction,
       count(*) - count(weather_daily_rainfall) AS weather_daily_rainfall,
       count(*) - count(max_wind_speed) AS max_wind_speed,
       count(*) - count(air_pressure) AS air_pressure,
       count(*) - count(hail_accumulation) AS hail_accumulation,
       count(*) - count(pyranometer_1) AS pyranometer_1,
       count(*) - count(temperature_probe_1) AS temperature_probe_1,
       count(*) - count(temperature_probe_2) AS temperature_probe_2
FROM solar_readings
WHERE ts >= %(start)s AND ts < %(end_exclusive)s
"""

ISSUE_COUNTS = """
SELECT
    count(*) FILTER (WHERE active_power < 0) AS negative_power_rows,
    min(active_power) FILTER (WHERE active_power < 0) AS negative_power_min_kw,
    coalesce(sum(active_power) FILTER (WHERE active_power < 0), 0) * %(interval_hours)s
        AS negative_power_kwh,
    count(*) FILTER (WHERE global_horizontal_radiation >= %(sentinel_min)s) AS ghi_sentinel,
    count(*) FILTER (WHERE global_horizontal_radiation > %(irradiance_max)s
                       AND global_horizontal_radiation < %(sentinel_min)s) AS ghi_high,
    count(*) FILTER (WHERE pyranometer_1 >= %(sentinel_min)s) AS poa_sentinel,
    count(*) FILTER (WHERE pyranometer_1 > %(irradiance_max)s
                       AND pyranometer_1 < %(sentinel_min)s) AS poa_high,
    count(*) FILTER (WHERE active_power > 0 AND pyranometer_1 < %(poa_min)s)
        AS night_generation_rows,
    coalesce(sum(active_power) FILTER (WHERE active_power > 0 AND pyranometer_1 < %(poa_min)s),
             0) * %(interval_hours)s AS night_generation_kwh,
    count(*) FILTER (WHERE weather_temperature_celsius NOT BETWEEN %(ambient_min)s
                                                         AND %(ambient_max)s)
        AS ambient_temperature_outliers,
    count(*) FILTER (WHERE temperature_probe_1 NOT BETWEEN %(module_min)s AND %(module_max)s
                        OR temperature_probe_2 NOT BETWEEN %(module_min)s AND %(module_max)s)
        AS module_temperature_outliers
FROM solar_readings
WHERE ts >= %(start)s AND ts < %(end_exclusive)s
"""

SAMPLES = """
WITH r AS (
    SELECT * FROM solar_readings WHERE ts >= %(start)s AND ts < %(end_exclusive)s
),
flagged AS (
    SELECT 'negative_power' AS issue, ts FROM r WHERE active_power < 0
    UNION ALL
    SELECT 'ghi_sentinel', ts FROM r WHERE global_horizontal_radiation >= %(sentinel_min)s
    UNION ALL
    SELECT 'ghi_high', ts FROM r
    WHERE global_horizontal_radiation > %(irradiance_max)s
      AND global_horizontal_radiation < %(sentinel_min)s
    UNION ALL
    SELECT 'poa_sentinel', ts FROM r WHERE pyranometer_1 >= %(sentinel_min)s
    UNION ALL
    SELECT 'poa_high', ts FROM r
    WHERE pyranometer_1 > %(irradiance_max)s AND pyranometer_1 < %(sentinel_min)s
    UNION ALL
    SELECT 'night_generation', ts FROM r WHERE active_power > 0 AND pyranometer_1 < %(poa_min)s
    UNION ALL
    SELECT 'ambient_temperature_outlier', ts FROM r
    WHERE weather_temperature_celsius NOT BETWEEN %(ambient_min)s AND %(ambient_max)s
    UNION ALL
    SELECT 'module_temperature_outlier', ts FROM r
    WHERE temperature_probe_1 NOT BETWEEN %(module_min)s AND %(module_max)s
       OR temperature_probe_2 NOT BETWEEN %(module_min)s AND %(module_max)s
),
numbered AS (
    SELECT issue, ts, row_number() OVER (PARTITION BY issue ORDER BY ts) AS n FROM flagged
)
SELECT issue, ts FROM numbered WHERE n <= %(sample_limit)s ORDER BY issue, ts
"""

DUPLICATES = """
SELECT ts, count(*) AS copies
FROM solar_readings
WHERE ts >= %(start)s AND ts < %(end_exclusive)s
GROUP BY ts
HAVING count(*) > 1
ORDER BY ts
"""

NIGHT_BY_HOUR = """
SELECT extract(hour FROM ts)::int AS hour,
       count(*) AS rows,
       sum(active_power) * %(interval_hours)s AS kwh
FROM solar_readings
WHERE ts >= %(start)s AND ts < %(end_exclusive)s
  AND active_power > 0 AND pyranometer_1 < %(poa_min)s
GROUP BY 1
ORDER BY 1
"""

POINTS_BY_BUCKET = """
SELECT date_trunc(%(unit)s::text, ts) AS bucket, count(DISTINCT ts) AS actual_points
FROM solar_readings
WHERE ts >= %(start)s AND ts < %(end_exclusive)s
GROUP BY 1
"""


class DataQualityInput(DateRangeInput):
    granularity: Literal["auto", "daily", "monthly"] = Field(
        default="auto",
        description=(
            "Period for expected against actual points. 'auto' is daily when the range has at "
            f"most {MAX_BREAKDOWN_ROWS} days, otherwise monthly."
        ),
    )


class ColumnNulls(BaseModel):
    column: str
    null_count: int
    null_pct: float


class IssueSummary(BaseModel):
    count: int
    pct_of_rows: float
    sample_timestamps: list[datetime] = Field(
        description=(
            f"The first {SAMPLE_LIMIT} flagged timestamps in time order, not a sample of the "
            "whole period: do not generalise from them."
        )
    )


class HourCount(BaseModel):
    hour: int = Field(
        description="Hour of day, local site time, 0 to 23: hour 6 covers 06:00 to 06:59."
    )
    rows: int
    kwh: float


class IrradianceIssues(BaseModel):
    sentinel_99999: IssueSummary = Field(description="Logger sentinel value 99999.9 W/m2.")
    above_1500_other: IssueSummary = Field(description="Above 1,500 W/m2 but not the sentinel.")


class PointsRow(BaseModel):
    period: str
    expected_points: int
    actual_points: int
    missing_points: int
    completeness_pct: float


class DataQualityOutput(BaseModel):
    start_date: str
    end_date: str
    total_rows: int
    distinct_timestamps: int
    expected_points: int = Field(description="5-minute slots in the calendar period.")
    missing_points: int = Field(description="Slots with no row at all.")
    completeness_pct: float = Field(
        description=(
            "Slots that have a row / expected slots * 100. A row can still hold empty values "
            "(see nulls), so this is higher than the energy tools' coverage_pct, which counts "
            "slots with a power value."
        )
    )
    nulls: list[ColumnNulls]
    negative_power: IssueSummary
    negative_power_min_kw: float | None
    negative_power_kwh: float
    global_horizontal_irradiance: IrradianceIssues
    plane_of_array_irradiance: IrradianceIssues
    night_generation: IssueSummary = Field(description="Power > 0 kW with POA < 10 W/m2.")
    night_generation_kwh: float
    night_generation_by_hour: list[HourCount] = Field(
        description="Every night generation row, counted by hour of day: use this to say when."
    )
    ambient_temperature_outliers: IssueSummary
    module_temperature_outliers: IssueSummary
    duplicate_timestamps: IssueSummary
    points_granularity: str
    incomplete_periods: int
    points_by_period: list[PointsRow]
    missing_points_ranking: Ranking | None = Field(
        default=None,
        description=(
            "Periods ranked by missing_points, worked out in code: `highest` lists the periods "
            "with the most missing slots. Use it for which-period-is-worst questions instead of "
            "sorting points_by_period yourself."
        ),
    )


def run(params: DataQualityInput) -> DataQualityOutput | ToolError:
    error = check_against_data(params)
    if error:
        return error
    granularity = params.granularity
    if granularity == "auto":
        days = (params.end_date - params.start_date).days + 1
        granularity = "daily" if days <= MAX_BREAKDOWN_ROWS else "monthly"
    unit = "day" if granularity == "daily" else "month"
    buckets = plan_buckets(params.start, params.end_exclusive, unit)
    if isinstance(buckets, ToolError):
        return buckets

    settings = get_settings()
    sql_params = range_params(
        params,
        unit=unit,
        interval_hours=settings.interval_hours,
        sentinel_min=SENTINEL_MIN_W_M2,
        irradiance_max=IRRADIANCE_MAX_W_M2,
        poa_min=POA_DAYLIGHT_MIN_W_M2,
        ambient_min=AMBIENT_RANGE_C[0],
        ambient_max=AMBIENT_RANGE_C[1],
        module_min=MODULE_RANGE_C[0],
        module_max=MODULE_RANGE_C[1],
        sample_limit=SAMPLE_LIMIT,
    )
    nulls = fetch_all(NULLS, sql_params)[0]
    total = nulls.pop("total_rows")
    distinct = nulls.pop("distinct_timestamps")
    if total == 0:
        return no_rows_error(params, "rows")
    counts = fetch_all(ISSUE_COUNTS, sql_params)[0]
    samples: dict[str, list[datetime]] = {}
    for row in fetch_all(SAMPLES, sql_params):
        samples.setdefault(row["issue"], []).append(row["ts"])
    duplicates = fetch_all(DUPLICATES, sql_params)
    points = {r["bucket"]: r["actual_points"] for r in fetch_all(POINTS_BY_BUCKET, sql_params)}
    night_by_hour = [
        HourCount(hour=r["hour"], rows=r["rows"], kwh=rnd(r["kwh"]))
        for r in fetch_all(NIGHT_BY_HOUR, sql_params)
    ]

    def pct(n: int) -> float:
        return rnd(100.0 * n / total)

    def issue(name: str, count: int) -> IssueSummary:
        return IssueSummary(
            count=count, pct_of_rows=pct(count), sample_timestamps=samples.get(name, [])
        )

    points_rows = []
    for bucket in buckets:
        expected = bucket.intervals_expected
        actual = points.get(bucket.key, 0)
        points_rows.append(
            PointsRow(
                period=bucket.label,
                expected_points=expected,
                actual_points=actual,
                missing_points=max(expected - actual, 0),
                completeness_pct=rnd(100.0 * actual / expected) if expected else 0.0,
            )
        )
    expected_total = sum(r.expected_points for r in points_rows)

    return DataQualityOutput(
        start_date=str(params.start_date),
        end_date=str(params.end_date),
        total_rows=total,
        distinct_timestamps=distinct,
        expected_points=expected_total,
        missing_points=max(expected_total - distinct, 0),
        completeness_pct=rnd(100.0 * distinct / expected_total),
        nulls=[ColumnNulls(column=c, null_count=n, null_pct=pct(n)) for c, n in nulls.items()],
        negative_power=issue("negative_power", counts["negative_power_rows"]),
        negative_power_min_kw=rnd(counts["negative_power_min_kw"], 3),
        negative_power_kwh=rnd(counts["negative_power_kwh"]),
        global_horizontal_irradiance=IrradianceIssues(
            sentinel_99999=issue("ghi_sentinel", counts["ghi_sentinel"]),
            above_1500_other=issue("ghi_high", counts["ghi_high"]),
        ),
        plane_of_array_irradiance=IrradianceIssues(
            sentinel_99999=issue("poa_sentinel", counts["poa_sentinel"]),
            above_1500_other=issue("poa_high", counts["poa_high"]),
        ),
        night_generation=issue("night_generation", counts["night_generation_rows"]),
        night_generation_kwh=rnd(counts["night_generation_kwh"]),
        night_generation_by_hour=night_by_hour,
        ambient_temperature_outliers=issue(
            "ambient_temperature_outlier", counts["ambient_temperature_outliers"]
        ),
        module_temperature_outliers=issue(
            "module_temperature_outlier", counts["module_temperature_outliers"]
        ),
        duplicate_timestamps=IssueSummary(
            count=len(duplicates),
            pct_of_rows=pct(sum(d["copies"] - 1 for d in duplicates)),
            sample_timestamps=[d["ts"] for d in duplicates[:SAMPLE_LIMIT]],
        ),
        points_granularity=granularity,
        incomplete_periods=sum(1 for r in points_rows if r.missing_points > 0),
        points_by_period=points_rows,
        missing_points_ranking=rank_periods(
            [
                (bucket, float(row.missing_points), row.completeness_pct)
                for bucket, row in zip(buckets, points_rows, strict=True)
            ],
            unit,
            "missing_points",
            get_data_range(),
        ),
    )


TOOL = ToolSpec(
    name="data_quality",
    description=(
        "Data quality report for a date range on the raw readings: null counts per column, "
        "negative power, irradiance above 1,500 W/m2 (sentinel 99999.9 counted separately), "
        "night generation (power > 0 with POA < 10 W/m2), temperature outliers, duplicate "
        "timestamps, and expected against actual 5-minute points per day or month, with sample "
        "timestamps for each issue."
    ),
    input_model=DataQualityInput,
    run=run,
)
