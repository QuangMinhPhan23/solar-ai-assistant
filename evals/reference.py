"""Expected answers computed with pandas straight from the CSV, independent of the SQL tools.

Each function applies the definitions stated in the tool docstrings (app/tools/*.py), so a
mismatch means the agent relayed a number wrongly, picked the wrong dates, or a tool is wrong.
All functions take inclusive start and end dates as 'YYYY-MM-DD'.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import pandas as pd

from app.config import get_settings

CSV = Path(__file__).resolve().parent.parent / get_settings().readings_csv
DC_CAPACITY_KWP = get_settings().dc_capacity_kwp
TEMP_COEFF = -0.004
INTERVAL_HOURS = 5 / 60
SLOTS_PER_DAY = 288
SENTINEL_MIN_W_M2 = 99999
IRRADIANCE_MAX_W_M2 = 1500
POA_DAYLIGHT_MIN_W_M2 = 10
SUNSHINE_MIN_W_M2 = 120
METER_ROLLOVER_KWH = 10_000_000


@lru_cache(maxsize=1)
def frame() -> pd.DataFrame:
    df = pd.read_csv(CSV, parse_dates=["timestamp"])
    df = df[(df.timestamp >= "2024-01-01") & (df.timestamp < "2025-09-01")]
    return df.drop_duplicates("timestamp").reset_index(drop=True)


def period(start: str, end: str) -> pd.DataFrame:
    df = frame()
    end_exclusive = pd.Timestamp(end) + pd.Timedelta(days=1)
    return df[(df.timestamp >= start) & (df.timestamp < end_exclusive)]


def days(start: str, end: str) -> int:
    return (pd.Timestamp(end) - pd.Timestamp(start)).days + 1


def months(start: str, end: str) -> list[tuple[str, str]]:
    """Calendar months inside the range, each as (first day, last day)."""
    out = []
    for first in pd.date_range(start, end, freq="MS"):
        last = first + pd.offsets.MonthEnd(0)
        out.append((first.strftime("%Y-%m-%d"), last.strftime("%Y-%m-%d")))
    return out


# ---------------------------------------------------------------- energy, yield, PR


def energy_kwh(start: str, end: str) -> float:
    power = period(start, end).Active_Power
    return float(power[power >= 0].sum() * INTERVAL_HOURS)


def daily_energy_kwh(start: str, end: str) -> pd.Series:
    """Energy per calendar day (index: date), as energy_kwh applied to each day.

    Days with no row at all are absent; days whose rows all lack power are 0.
    """
    f = period(start, end)
    power = f.Active_Power.where(f.Active_Power >= 0, 0).fillna(0)
    return power.groupby(f.timestamp.dt.date).sum() * INTERVAL_HOURS


def meter_delta_kwh(start: str, end: str) -> float:
    """Change of the cumulative meter over the period, as the energy tool defines it.

    Sum of differences between consecutive non-null Active_Energy_Delivered_Received readings
    inside the period (the step from the last reading before start is not counted). A drop of
    more than half the rollover value is the meter wrapping at 10,000,000 kWh, so the rollover
    value is added back to that difference.
    """
    meter = period(start, end).sort_values("timestamp").Active_Energy_Delivered_Received.dropna()
    steps = meter.diff().dropna()
    steps = steps.where(steps >= -METER_ROLLOVER_KWH / 2, steps + METER_ROLLOVER_KWH)
    return float(steps.sum())


def specific_yield(start: str, end: str) -> float:
    return energy_kwh(start, end) / DC_CAPACITY_KWP


def meter_specific_yield(start: str, end: str) -> float:
    return meter_delta_kwh(start, end) / DC_CAPACITY_KWP


def pr_pct(start: str, end: str) -> float:
    f = period(start, end)
    f = f[
        (f.Active_Power >= 0)
        & f.Pyranometer_1.between(POA_DAYLIGHT_MIN_W_M2, IRRADIANCE_MAX_W_M2)
        & f.Temperature_Probe_1.notna()
    ]
    actual = (f.Active_Power * INTERVAL_HOURS).sum()
    reference = (
        DC_CAPACITY_KWP
        * f.Pyranometer_1
        / 1000
        * INTERVAL_HOURS
        * (1 + TEMP_COEFF * (f.Temperature_Probe_1 - 25))
    ).sum()
    return float(100 * actual / reference)


# ---------------------------------------------------------------- data quality


def missing_points(start: str, end: str) -> int:
    return days(start, end) * SLOTS_PER_DAY - len(period(start, end))


def completeness_pct(start: str, end: str) -> float:
    return 100 * len(period(start, end)) / (days(start, end) * SLOTS_PER_DAY)


def negative_power_count(start: str, end: str) -> int:
    return int((period(start, end).Active_Power < 0).sum())


def irradiance_above_1500(start: str, end: str, column: str) -> dict[str, int]:
    values = period(start, end)[column]
    return {
        "sentinel": int((values >= SENTINEL_MIN_W_M2).sum()),
        "other": int(((values > IRRADIANCE_MAX_W_M2) & (values < SENTINEL_MIN_W_M2)).sum()),
    }


def night_generation_count(start: str, end: str) -> int:
    f = period(start, end)
    return int(((f.Active_Power > 0) & (f.Pyranometer_1 < POA_DAYLIGHT_MIN_W_M2)).sum())


def night_generation_kwh(start: str, end: str) -> float:
    f = period(start, end)
    mask = (f.Active_Power > 0) & (f.Pyranometer_1 < POA_DAYLIGHT_MIN_W_M2)
    return float(f.Active_Power[mask].sum() * INTERVAL_HOURS)


# ---------------------------------------------------------------- general statistics


def peak_power(start: str, end: str) -> tuple[float, pd.Timestamp]:
    f = period(start, end)
    row = f.loc[f.Active_Power.idxmax()]
    return float(row.Active_Power), row.timestamp


def mean_daily_energy_kwh(start: str, end: str) -> float:
    f = period(start, end)
    days_with_power = f[f.Active_Power.notna()].timestamp.dt.date.nunique()
    return energy_kwh(start, end) / days_with_power


def mean_poa_w_m2(start: str, end: str, daylight_only: bool = False) -> float:
    poa = period(start, end).Pyranometer_1
    low = POA_DAYLIGHT_MIN_W_M2 if daylight_only else -1e9
    return float(poa[(poa <= IRRADIANCE_MAX_W_M2) & (poa >= low)].mean())


def mean_ambient_c(start: str, end: str) -> float:
    t = period(start, end).Weather_Temperature_Celsius
    return float(t[t.between(-10, 60)].mean())


def sunshine_hours(start: str, end: str) -> float:
    f = period(start, end)
    ghi_ok = f.Global_Horizontal_Radiation <= IRRADIANCE_MAX_W_M2
    poa_ok = f.Pyranometer_1 <= IRRADIANCE_MAX_W_M2
    irradiance = f.Global_Horizontal_Radiation.where(ghi_ok, f.Pyranometer_1.where(poa_ok))
    return float((irradiance >= SUNSHINE_MIN_W_M2).sum() * INTERVAL_HOURS)
