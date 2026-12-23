"""Tools against the hand-built fixture (tests/fixtures/mini_readings.csv).

Every expected value is worked out by hand below from the fixture rows; see
tests/fixtures/README.md for what each row plants.
"""

from __future__ import annotations

from datetime import datetime

import pytest

from app.tools import data_quality, energy, general_stats, performance_ratio, specific_yield
from app.tools.common import ToolError

pytestmark = pytest.mark.db

DT_H = 5 / 60  # one interval, hours
P_STC_KW = 1058.4
GAMMA = -0.004

# Deduplicated rows with power >= 0: 06:00 2 kW, 10:00 500, 10:05 600 (not the duplicate's 700),
# 12:00 400, and 03-11 12:00 300.
ENERGY_DAY1_KWH = (2 + 500 + 600 + 400) * DT_H
ENERGY_DAY2_KWH = 300 * DT_H
ENERGY_KWH = ENERGY_DAY1_KWH + ENERGY_DAY2_KWH
METER_DELTA_KWH = 0.5 + 99.5 + 50 + (50 - 9_999_950 + 10_000_000) + 100  # 350, rollover

# PR rows: 10:00 (500 kW, POA 800, T 45) and 10:05 (600 kW, POA 1000, T 25). 06:00 has POA 5,
# 12:00 has POA 2000, 03-11 has no module temperature: all three excluded.
PR_ACTUAL_KWH = (500 + 600) * DT_H
PR_REFERENCE_KWH = P_STC_KW * (800 / 1000) * DT_H * (1 + GAMMA * (45 - 25)) + P_STC_KW * (
    1000 / 1000
) * DT_H * (1 + GAMMA * (25 - 25))
PR_PCT = 100 * PR_ACTUAL_KWH / PR_REFERENCE_KWH

RANGE = {"start_date": "2024-03-10", "end_date": "2024-03-11"}
EXPECTED_INTERVALS = 2 * 288
INTERVALS_WITH_POWER = 6  # 00:00, 06:00, 10:00, 10:05, 12:00, 03-11 12:00 (10:20 is null)


def test_loader_report(mini_loaded):
    assert mini_loaded.row_count == 8  # the 2023 row is outside the scope
    assert mini_loaded.first_ts == datetime(2024, 3, 10, 0, 0)
    assert mini_loaded.last_ts == datetime(2024, 3, 11, 12, 0)
    assert mini_loaded.duplicate_rows == 1
    assert mini_loaded.nan_columns == {}


def test_energy_total(mini_loaded):
    out = energy.run(energy.EnergyInput(**RANGE))
    assert out.total_energy_kwh == round(ENERGY_KWH, 2)
    assert out.meter_delta_kwh == round(METER_DELTA_KWH, 2)
    assert out.power_sum_vs_meter_pct == round(100 * ENERGY_KWH / METER_DELTA_KWH, 2)
    assert out.coverage.intervals_expected == EXPECTED_INTERVALS
    assert out.coverage.intervals_with_power == INTERVALS_WITH_POWER
    assert out.breakdown is None
    # The fixture meter wraps from 9,999,950 to 50 at 2024-03-10 12:00.
    assert out.meter_rollovers == [datetime(2024, 3, 10, 12, 0)]


def test_energy_daily_breakdown(mini_loaded):
    out = energy.run(energy.EnergyInput(**RANGE, aggregation="daily"))
    assert [r.period for r in out.breakdown] == ["2024-03-10", "2024-03-11"]
    assert [r.energy_kwh for r in out.breakdown] == [
        round(ENERGY_DAY1_KWH, 2),
        round(ENERGY_DAY2_KWH, 2),
    ]
    assert [r.meter_delta_kwh for r in out.breakdown] == [250.0, 100.0]
    assert [r.intervals_with_power for r in out.breakdown] == [5, 1]


def test_energy_hourly_includes_empty_hours(mini_loaded):
    out = energy.run(energy.EnergyInput(**RANGE, aggregation="hourly"))
    assert len(out.breakdown) == 48
    by_hour = {r.period: r.energy_kwh for r in out.breakdown}
    assert by_hour["2024-03-10 10:00"] == round(1100 * DT_H, 2)
    assert by_hour["2024-03-10 03:00"] == 0.0


def test_specific_yield(mini_loaded):
    out = specific_yield.run(specific_yield.SpecificYieldInput(**RANGE))
    assert out.specific_yield_kwh_per_kwp == round(ENERGY_KWH / P_STC_KW, 3)
    assert out.meter_specific_yield_kwh_per_kwp == round(METER_DELTA_KWH / P_STC_KW, 3)


def test_performance_ratio_by_hand(mini_loaded):
    out = performance_ratio.run(performance_ratio.PerformanceRatioInput(**RANGE))
    assert out.pr_pct == round(PR_PCT, 2)  # 59.87
    assert out.actual_energy_kwh == round(PR_ACTUAL_KWH, 2)
    assert out.reference_energy_kwh == round(PR_REFERENCE_KWH, 2)
    assert out.intervals_used == 2


def test_performance_ratio_daily_has_none_for_empty_day(mini_loaded):
    out = performance_ratio.run(
        performance_ratio.PerformanceRatioInput(**RANGE, aggregation="daily")
    )
    assert [r.pr_pct for r in out.breakdown] == [round(PR_PCT, 2), None]


def test_general_stats(mini_loaded):
    out = general_stats.run(general_stats.GeneralStatsInput(**RANGE))
    assert out.peak_power_kw == 600.0  # the duplicate's 700 kW is not counted
    assert out.peak_power_timestamp == datetime(2024, 3, 10, 10, 5)
    assert out.energy_kwh == round(ENERGY_KWH, 2)
    assert out.days_with_power == 2
    assert out.mean_daily_energy_kwh == round(ENERGY_KWH / 2, 2)
    # POA <= 1500, nights included: 0, 5, 800, 1000, 900, 600 (2000 excluded)
    assert out.mean_poa_irradiance_w_m2 == round((0 + 5 + 800 + 1000 + 900 + 600) / 6, 2)
    assert out.mean_daylight_poa_irradiance_w_m2 == round((800 + 1000 + 900 + 600) / 4, 2)
    assert out.mean_ambient_temperature_c == round((20 + 20 + 25 + 26 + 28 + 30) / 6, 2)
    assert (out.min_ambient_temperature_c, out.max_ambient_temperature_c) == (20.0, 30.0)
    # >= 120 W/m2: 10:00 GHI 900, 10:05 POA 1000 (GHI sentinel), 10:20 POA 900 (GHI null),
    # 12:00 GHI 1000, 03-11 GHI 700. Two used the POA fallback.
    assert out.sunshine_hours == round(5 * DT_H, 2)
    assert out.sunshine_poa_fallback_intervals == 2


def test_data_quality(mini_loaded):
    out = data_quality.run(data_quality.DataQualityInput(**RANGE))
    assert out.total_rows == 8
    assert out.distinct_timestamps == 7
    nulls = {n.column: n.null_count for n in out.nulls}
    assert nulls["active_power"] == 1
    assert nulls["active_energy_delivered_received"] == 1
    assert nulls["weather_temperature_celsius"] == 1
    assert nulls["global_horizontal_radiation"] == 1
    assert nulls["temperature_probe_1"] == 1
    assert nulls["pyranometer_1"] == 0
    assert out.negative_power.count == 1
    assert out.negative_power_min_kw == -0.2
    assert out.negative_power.sample_timestamps == [datetime(2024, 3, 10, 0, 0)]
    assert out.global_horizontal_irradiance.sentinel_99999.count == 1
    assert out.global_horizontal_irradiance.above_1500_other.count == 0
    assert out.plane_of_array_irradiance.sentinel_99999.count == 0
    assert out.plane_of_array_irradiance.above_1500_other.count == 1
    assert out.night_generation.count == 1
    assert out.night_generation_kwh == round(2 * DT_H, 2)
    assert [(h.hour, h.rows) for h in out.night_generation_by_hour] == [(6, 1)]
    assert out.ambient_temperature_outliers.count == 0
    assert out.duplicate_timestamps.count == 1
    assert out.duplicate_timestamps.sample_timestamps == [datetime(2024, 3, 10, 10, 5)]
    assert out.points_granularity == "daily"
    assert [(p.period, p.expected_points, p.actual_points) for p in out.points_by_period] == [
        ("2024-03-10", 288, 6),
        ("2024-03-11", 288, 1),
    ]
    assert out.incomplete_periods == 2


def test_range_outside_data_is_a_structured_error(mini_loaded):
    out = energy.run(energy.EnergyInput(start_date="2020-01-01", end_date="2020-01-31"))
    assert isinstance(out, ToolError)
    assert out.error == "outside_data_range"
