"""Tool results on the real CSV, against an independent pandas calculation.

Needs the scope loaded into the public schema:
    python -m app.load_data --csv data/5-Site_DG-PV1-DB-DG-M1A.csv
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from app.tools import data_quality, energy, general_stats, performance_ratio, specific_yield
from app.tools.common import get_data_range

pytestmark = pytest.mark.data

CSV = Path(__file__).resolve().parent.parent / "data" / "5-Site_DG-PV1-DB-DG-M1A.csv"
JAN = {"start_date": "2024-01-01", "end_date": "2024-01-31"}
TOLERANCE = 0.005  # 0.5%


@pytest.fixture(scope="module")
def frame():
    pd = pytest.importorskip("pandas")
    if not CSV.exists():
        pytest.skip(f"{CSV} not found")
    try:
        loaded = get_data_range()
    except Exception as exc:  # database down
        pytest.skip(f"database not reachable: {exc}")
    if loaded is None or loaded.row_count < 160_000:
        pytest.skip("real data not loaded: run python -m app.load_data --csv ...")
    df = pd.read_csv(CSV, parse_dates=["timestamp"])
    return df[(df.timestamp >= "2024-01-01") & (df.timestamp < "2024-02-01")]


def close(actual: float, expected: float) -> bool:
    return abs(actual - expected) <= TOLERANCE * abs(expected)


def test_scope_row_count():
    data = get_data_range()
    if data is None:
        pytest.skip("real data not loaded")
    assert data.row_count == 164_484
    assert data.last_ts == datetime(2025, 8, 23, 0, 55)


def test_energy_and_yield_january_2024(frame):
    power = frame.Active_Power
    expected_kwh = power[power >= 0].sum() * 5 / 60
    out = energy.run(energy.EnergyInput(**JAN))
    assert close(out.total_energy_kwh, expected_kwh)
    sy = specific_yield.run(specific_yield.SpecificYieldInput(**JAN))
    assert close(sy.specific_yield_kwh_per_kwp, expected_kwh / 1058.4)


def test_pr_january_2024(frame):
    f = frame[
        (frame.Active_Power >= 0)
        & frame.Pyranometer_1.between(10, 1500)
        & frame.Temperature_Probe_1.notna()
    ]
    numerator = (f.Active_Power * 5 / 60).sum()
    denominator = (
        1058.4 * f.Pyranometer_1 / 1000 * 5 / 60 * (1 - 0.004 * (f.Temperature_Probe_1 - 25))
    ).sum()
    expected = 100 * numerator / denominator
    out = performance_ratio.run(performance_ratio.PerformanceRatioInput(**JAN))
    assert close(out.pr_pct, expected)
    assert 40 <= out.pr_pct <= 70


def test_general_stats_january_2024(frame):
    out = general_stats.run(general_stats.GeneralStatsInput(**JAN))
    row = frame.loc[frame.Active_Power.idxmax()]
    assert close(out.peak_power_kw, row.Active_Power)
    assert out.peak_power_timestamp == row.timestamp.to_pydatetime()


def test_data_quality_january_2024(frame):
    out = data_quality.run(data_quality.DataQualityInput(**JAN))
    assert out.total_rows == len(frame)
    assert out.negative_power.count == int((frame.Active_Power < 0).sum())
    nulls = {n.column: n.null_count for n in out.nulls}
    assert nulls["active_power"] == int(frame.Active_Power.isna().sum())
    assert out.duplicate_timestamps.count == 0


def test_rankings_leave_out_the_partial_last_month():
    if get_data_range() is None or get_data_range().row_count < 160_000:
        pytest.skip("real data not loaded")
    out = energy.run(
        energy.EnergyInput(start_date="2025-01-01", end_date="2025-08-31", aggregation="monthly")
    )
    by_meter, by_power = out.rankings
    assert by_meter.measure == "meter_delta_kwh" and by_power.measure == "energy_kwh"
    assert by_meter.left_out == ["2025-08"]
    assert by_meter.highest[0].period == "2025-01"
    assert by_meter.lowest[0].period == "2025-04"
    assert by_power.lowest[0].period == "2025-05"
    pr = performance_ratio.run(
        performance_ratio.PerformanceRatioInput(
            start_date="2024-01-01", end_date="2024-12-31", aggregation="monthly"
        )
    )
    assert [p.period for p in pr.rankings[0].highest[:2]] == ["2024-03", "2024-02"]
    assert pr.rankings[0].lowest[0].period == "2024-09"


def test_meter_ranking_skips_days_whose_meter_change_spans_a_gap():
    # 22 Feb 2024 has no readings, so the meter change logged on 23 Feb covers two days.
    if get_data_range() is None or get_data_range().row_count < 160_000:
        pytest.skip("real data not loaded")
    out = energy.run(
        energy.EnergyInput(start_date="2024-01-01", end_date="2024-12-31", aggregation="daily")
    )
    by_meter = out.rankings[0]
    assert by_meter.measure == "meter_delta_kwh"
    assert "2024-02-23" in by_meter.left_out
    assert by_meter.highest[0].period == "2024-02-01"
    row = next(r for r in out.breakdown if r.period == "2024-02-23")
    assert row.meter_spans_earlier_gap is True
    assert (
        next(r for r in out.breakdown if r.period == "2024-02-01").meter_spans_earlier_gap is False
    )
