"""Function 4: general statistics for a period. Each statistic uses its own filter:

- Peak power: the highest active_power (kW) and its timestamp.
- Mean daily production: energy (as in the energy tool: power >= 0, times 5/60 h) divided by the
  number of days that have at least one power reading. Both day counts are returned, so the
  denominator is explicit.
- Mean plane-of-array irradiance: pyranometer_1 over all rows where it is not null and at most
  1,500 W/m2, night rows included (W/m2), plus the mean over daylight rows only (POA >= 10).
- Mean ambient temperature: weather_temperature_celsius over rows where it is not null and
  between -10 and 60 degrees C, with the minimum and maximum.
- Sunshine hours: 5-minute rows where irradiance >= 120 W/m2, times 5/60 h. The irradiance is GHI
  where GHI is valid (not null and at most 1,500 W/m2); where GHI is the 99999.9 sentinel, drifted
  above 1,500 or null, POA is used instead. This is an approximation: the WMO 120 W/m2 threshold
  is defined on direct beam irradiance, which this site does not log.

Duplicate timestamps are counted once.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field

from app.config import get_settings
from app.database import fetch_all
from app.tools.common import (
    IRRADIANCE_MAX_W_M2,
    POA_DAYLIGHT_MIN_W_M2,
    SUNSHINE_MIN_W_M2,
    Coverage,
    DateRangeInput,
    ToolError,
    ToolSpec,
    check_against_data,
    make_coverage,
    no_rows_error,
    range_params,
    rnd,
)

AMBIENT_MIN_C = -10.0
AMBIENT_MAX_C = 60.0

STATS = """
WITH readings AS (
    SELECT DISTINCT ON (ts) *
    FROM solar_readings
    WHERE ts >= %(start)s AND ts < %(end_exclusive)s
    ORDER BY ts, id
),
sun AS (
    SELECT *,
           CASE WHEN global_horizontal_radiation <= %(irradiance_max)s
                    THEN global_horizontal_radiation
                WHEN pyranometer_1 <= %(irradiance_max)s
                    THEN pyranometer_1
           END AS sunshine_irradiance_w_m2,
           NOT coalesce(global_horizontal_radiation <= %(irradiance_max)s, false)
               AND pyranometer_1 <= %(irradiance_max)s AS used_poa_fallback
    FROM readings
)
SELECT
    coalesce(sum(active_power) FILTER (WHERE active_power >= 0), 0) * %(interval_hours)s
        AS energy_kwh,
    count(*) FILTER (WHERE active_power IS NOT NULL) AS intervals_with_power,
    count(DISTINCT ts::date) FILTER (WHERE active_power IS NOT NULL) AS days_with_power,
    avg(pyranometer_1) FILTER (WHERE pyranometer_1 <= %(irradiance_max)s) AS mean_poa_w_m2,
    avg(pyranometer_1) FILTER (WHERE pyranometer_1 BETWEEN %(poa_min)s AND %(irradiance_max)s)
        AS mean_daylight_poa_w_m2,
    avg(weather_temperature_celsius)
        FILTER (WHERE weather_temperature_celsius BETWEEN %(ambient_min)s AND %(ambient_max)s)
        AS mean_ambient_c,
    min(weather_temperature_celsius)
        FILTER (WHERE weather_temperature_celsius BETWEEN %(ambient_min)s AND %(ambient_max)s)
        AS min_ambient_c,
    max(weather_temperature_celsius)
        FILTER (WHERE weather_temperature_celsius BETWEEN %(ambient_min)s AND %(ambient_max)s)
        AS max_ambient_c,
    count(*) FILTER (WHERE sunshine_irradiance_w_m2 >= %(sunshine_min)s) AS sunshine_intervals,
    count(*) FILTER (WHERE used_poa_fallback) AS poa_fallback_intervals
FROM sun
"""

PEAK = """
WITH readings AS (
    SELECT DISTINCT ON (ts) *
    FROM solar_readings
    WHERE ts >= %(start)s AND ts < %(end_exclusive)s
    ORDER BY ts, id
)
SELECT ts, active_power
FROM readings
WHERE active_power IS NOT NULL
ORDER BY active_power DESC, ts
LIMIT 1
"""


class GeneralStatsInput(DateRangeInput):
    pass


class GeneralStatsOutput(BaseModel):
    start_date: str
    end_date: str
    peak_power_kw: float
    peak_power_timestamp: datetime = Field(description="Local site time.")
    peak_power_pct_of_dc: float = Field(description="Peak power / DC capacity (kWp) * 100.")
    energy_kwh: float
    mean_daily_energy_kwh: float = Field(description="energy_kwh / days_with_power.")
    days_with_power: int = Field(description="Denominator of mean_daily_energy_kwh.")
    days_in_period: int
    mean_poa_irradiance_w_m2: float | None = Field(description="All valid rows, nights included.")
    mean_daylight_poa_irradiance_w_m2: float | None = Field(description="Rows with POA >= 10.")
    mean_ambient_temperature_c: float | None
    min_ambient_temperature_c: float | None
    max_ambient_temperature_c: float | None
    sunshine_hours: float = Field(description="Hours with irradiance >= 120 W/m2 (approximate).")
    sunshine_poa_fallback_intervals: int = Field(
        description=(
            "5-minute rows of any irradiance, nights included, where GHI was invalid and POA "
            "was used instead. Not a count of sunshine intervals."
        )
    )
    coverage: Coverage


def run(params: GeneralStatsInput) -> GeneralStatsOutput | ToolError:
    error = check_against_data(params)
    if error:
        return error
    settings = get_settings()
    sql_params = range_params(
        params,
        interval_hours=settings.interval_hours,
        irradiance_max=IRRADIANCE_MAX_W_M2,
        poa_min=POA_DAYLIGHT_MIN_W_M2,
        sunshine_min=SUNSHINE_MIN_W_M2,
        ambient_min=AMBIENT_MIN_C,
        ambient_max=AMBIENT_MAX_C,
    )
    stats = fetch_all(STATS, sql_params)[0]
    peak = fetch_all(PEAK, sql_params)
    if not peak or stats["intervals_with_power"] == 0:
        return no_rows_error(params, "power readings")

    days_in_period = (params.end_date - params.start_date).days + 1
    energy = float(stats["energy_kwh"])
    days_with_power = stats["days_with_power"]
    peak_kw = float(peak[0]["active_power"])
    return GeneralStatsOutput(
        start_date=str(params.start_date),
        end_date=str(params.end_date),
        peak_power_kw=rnd(peak_kw),
        peak_power_timestamp=peak[0]["ts"],
        peak_power_pct_of_dc=rnd(100 * peak_kw / settings.dc_capacity_kwp),
        energy_kwh=rnd(energy),
        mean_daily_energy_kwh=rnd(energy / days_with_power),
        days_with_power=days_with_power,
        days_in_period=days_in_period,
        mean_poa_irradiance_w_m2=rnd(stats["mean_poa_w_m2"]),
        mean_daylight_poa_irradiance_w_m2=rnd(stats["mean_daylight_poa_w_m2"]),
        mean_ambient_temperature_c=rnd(stats["mean_ambient_c"]),
        min_ambient_temperature_c=rnd(stats["min_ambient_c"]),
        max_ambient_temperature_c=rnd(stats["max_ambient_c"]),
        sunshine_hours=rnd(stats["sunshine_intervals"] * settings.interval_hours),
        sunshine_poa_fallback_intervals=stats["poa_fallback_intervals"],
        coverage=make_coverage(stats["intervals_with_power"], days_in_period * 288),
    )


TOOL = ToolSpec(
    name="general_stats",
    description=(
        "General statistics for a date range: peak AC power (kW) with its timestamp, mean daily "
        "production (kWh/day, denominator stated), mean plane-of-array irradiance (W/m2), mean, "
        "minimum and maximum ambient temperature (degrees C), and sunshine hours."
    ),
    input_model=GeneralStatsInput,
    run=run,
)
