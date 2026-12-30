"""Load the plant's readings CSV into solar_readings, untouched.

    python -m app.load_data [--csv data/readings.csv] [--all]

The file must have the DKA Solar Centre column layout (checked against the header). The path
defaults to readings_csv in app/config.py.

The file is streamed into a temporary staging table with COPY (empty fields become NULL), then
copied into solar_readings in file order. By default only the question scope (2024-01-01 to
2025-08-31) is kept; --all keeps every row from 2016.

No pandas: pandas turns empty fields into NaN, Postgres stores NaN as a number rather than NULL,
and one NaN makes every SUM over that column NaN.

No cleaning happens here. The table is truncated first, so a reload replaces the data.
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

from app.config import get_settings
from app.database import get_conn

CSV_HEADER = (
    "timestamp",
    "Current_Phase_Average_Mean",
    "Active_Energy_Delivered_Received",
    "Active_Power",
    "Wind_Speed",
    "Weather_Temperature_Celsius",
    "Global_Horizontal_Radiation",
    "Wind_Direction",
    "Weather_Daily_Rainfall",
    "Max_Wind_Speed",
    "Air_Pressure",
    "Hail_Accumulation",
    "Pyranometer_1",
    "Temperature_Probe_1",
    "Temperature_Probe_2",
)

COPY_CHUNK_BYTES = 1 << 20

CREATE_STAGING = """
CREATE TEMP TABLE staging_readings (LIKE solar_readings) ON COMMIT DROP;
ALTER TABLE staging_readings DROP COLUMN id;
ALTER TABLE staging_readings ADD COLUMN line_no bigserial;
"""

COPY_STAGING = """
COPY staging_readings (
    ts, current_phase_average_mean, active_energy_delivered_received, active_power,
    wind_speed, weather_temperature_celsius, global_horizontal_radiation, wind_direction,
    weather_daily_rainfall, max_wind_speed, air_pressure, hail_accumulation,
    pyranometer_1, temperature_probe_1, temperature_probe_2
) FROM STDIN WITH (FORMAT csv, HEADER true, NULL '')
"""

INSERT_READINGS = """
INSERT INTO solar_readings (
    ts, current_phase_average_mean, active_energy_delivered_received, active_power,
    wind_speed, weather_temperature_celsius, global_horizontal_radiation, wind_direction,
    weather_daily_rainfall, max_wind_speed, air_pressure, hail_accumulation,
    pyranometer_1, temperature_probe_1, temperature_probe_2
)
SELECT
    ts, current_phase_average_mean, active_energy_delivered_received, active_power,
    wind_speed, weather_temperature_celsius, global_horizontal_radiation, wind_direction,
    weather_daily_rainfall, max_wind_speed, air_pressure, hail_accumulation,
    pyranometer_1, temperature_probe_1, temperature_probe_2
FROM staging_readings
WHERE %(load_all)s OR (ts >= %(start)s AND ts < %(end_exclusive)s)
ORDER BY line_no
"""

SUMMARY = """
SELECT count(*) AS row_count,
       min(ts) AS first_ts,
       max(ts) AS last_ts,
       count(*) - count(DISTINCT ts) AS duplicate_rows
FROM solar_readings
"""

# One NaN count per column. NaN = NaN is true in Postgres, unlike IEEE floats.
NAN_COUNTS = """
SELECT
    count(*) FILTER (WHERE current_phase_average_mean = 'NaN') AS current_phase_average_mean,
    count(*) FILTER (WHERE active_energy_delivered_received = 'NaN')
        AS active_energy_delivered_received,
    count(*) FILTER (WHERE active_power = 'NaN') AS active_power,
    count(*) FILTER (WHERE wind_speed = 'NaN') AS wind_speed,
    count(*) FILTER (WHERE weather_temperature_celsius = 'NaN') AS weather_temperature_celsius,
    count(*) FILTER (WHERE global_horizontal_radiation = 'NaN') AS global_horizontal_radiation,
    count(*) FILTER (WHERE wind_direction = 'NaN') AS wind_direction,
    count(*) FILTER (WHERE weather_daily_rainfall = 'NaN') AS weather_daily_rainfall,
    count(*) FILTER (WHERE max_wind_speed = 'NaN') AS max_wind_speed,
    count(*) FILTER (WHERE air_pressure = 'NaN') AS air_pressure,
    count(*) FILTER (WHERE hail_accumulation = 'NaN') AS hail_accumulation,
    count(*) FILTER (WHERE pyranometer_1 = 'NaN') AS pyranometer_1,
    count(*) FILTER (WHERE temperature_probe_1 = 'NaN') AS temperature_probe_1,
    count(*) FILTER (WHERE temperature_probe_2 = 'NaN') AS temperature_probe_2
FROM solar_readings
"""


@dataclass(frozen=True)
class LoadReport:
    row_count: int
    first_ts: datetime | None
    last_ts: datetime | None
    duplicate_rows: int  # rows whose timestamp already appeared
    nan_columns: dict[str, int]  # columns holding NaN, with counts (must be empty)


def check_header(csv_path: Path) -> None:
    """Raise ValueError unless the first line is exactly the expected DKASC header."""
    with csv_path.open("r", encoding="utf-8-sig") as fh:
        header = tuple(part.strip().strip('"') for part in fh.readline().strip().split(","))
    if header != CSV_HEADER:
        raise ValueError(f"Unexpected CSV header in {csv_path}: {header}")


def load_csv(
    csv_path: Path,
    load_all: bool = False,
    start: date | None = None,
    end: date | None = None,
) -> LoadReport:
    """Replace solar_readings with the rows of csv_path (scope only unless load_all)."""
    settings = get_settings()
    start = start or settings.scope_start
    end = end or settings.scope_end
    check_header(csv_path)

    with get_conn() as conn:
        conn.execute(CREATE_STAGING)
        with conn.cursor() as cur:
            with cur.copy(COPY_STAGING) as copy, csv_path.open("rb") as fh:
                while chunk := fh.read(COPY_CHUNK_BYTES):
                    copy.write(chunk)
        conn.execute("TRUNCATE solar_readings RESTART IDENTITY")
        conn.execute(
            INSERT_READINGS,
            {
                "load_all": load_all,
                "start": start,
                "end_exclusive": end + timedelta(days=1),
            },
        )
        summary = conn.execute(SUMMARY).fetchone()
        nan_counts = conn.execute(NAN_COUNTS).fetchone()

    report = LoadReport(
        row_count=summary["row_count"],
        first_ts=summary["first_ts"],
        last_ts=summary["last_ts"],
        duplicate_rows=summary["duplicate_rows"],
        nan_columns={col: n for col, n in nan_counts.items() if n},
    )
    if report.nan_columns:
        raise AssertionError(f"NaN stored instead of NULL: {report.nan_columns}")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--csv", type=Path, default=None, help="readings CSV (default: readings_csv setting)"
    )
    parser.add_argument("--all", action="store_true", help="load every row, not only the scope")
    args = parser.parse_args(argv)

    report = load_csv(args.csv or get_settings().readings_csv, load_all=args.all)
    print(f"rows loaded:          {report.row_count:,}")
    print(f"first timestamp:      {report.first_ts}")
    print(f"last timestamp:       {report.last_ts}")
    print(f"duplicate timestamps: {report.duplicate_rows}")
    print("NaN check:            none (empty fields stored as NULL)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
