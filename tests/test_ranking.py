"""Rankings are worked out in code, so the model never sorts a long list by eye."""

from datetime import datetime

from app.tools.common import DataRange, plan_buckets, rank_periods

# Data from 2024-01-01 00:00 to 2025-08-23 00:55, as in the real file's scope.
DATA = DataRange(datetime(2024, 1, 1), datetime(2025, 8, 23, 0, 55), 1)


def months(start, end_exclusive):
    return plan_buckets(start, end_exclusive, "month")


def test_highest_and_lowest_in_order_with_ranks():
    buckets = months(datetime(2024, 1, 1), datetime(2024, 7, 1))
    values = [10.0, 60.0, 30.0, 50.0, 20.0, 40.0]
    items = [(b, v, 99.0) for b, v in zip(buckets, values, strict=True)]
    ranking = rank_periods(items, "month", "energy_kwh", DATA, size=3)
    assert [p.period for p in ranking.highest] == ["2024-02", "2024-04", "2024-06"]
    assert [p.rank for p in ranking.highest] == [1, 2, 3]
    assert [p.period for p in ranking.lowest] == ["2024-01", "2024-05", "2024-03"]
    assert ranking.ranked_periods == 6
    assert ranking.left_out == []


def test_partial_month_at_the_end_of_the_data_is_left_out():
    # August 2025 only has data up to the 23rd: it must not win "lowest month".
    buckets = months(datetime(2025, 5, 1), datetime(2025, 9, 1))
    values = [60.0, 50.0, 55.0, 5.0]
    items = [(b, v, 90.0) for b, v in zip(buckets, values, strict=True)]
    ranking = rank_periods(items, "month", "meter_delta_kwh", DATA)
    assert ranking.lowest[0].period == "2025-06"
    assert [p.period for p in ranking.highest] == ["2025-05", "2025-07", "2025-06"]
    assert ranking.left_out == ["2025-08"]


def test_period_cut_by_the_requested_range_is_left_out():
    buckets = months(datetime(2024, 1, 15), datetime(2024, 4, 1))
    items = [(b, v, 95.0) for b, v in zip(buckets, [1.0, 9.0, 5.0], strict=True)]
    ranking = rank_periods(items, "month", "energy_kwh", DATA)
    assert ranking.left_out == ["2024-01"]
    assert [p.period for p in ranking.highest] == ["2024-02", "2024-03"]


def test_missing_values_are_left_out_and_ties_keep_time_order():
    buckets = plan_buckets(datetime(2024, 3, 1), datetime(2024, 3, 5), "day")
    items = [
        (buckets[0], 7.0, 100.0),
        (buckets[1], None, 0.0),
        (buckets[2], 7.0, 100.0),
        (buckets[3], 3.0, 100.0),
    ]
    ranking = rank_periods(items, "day", "pr_pct", DATA)
    assert [p.period for p in ranking.highest] == ["2024-03-01", "2024-03-03", "2024-03-04"]
    assert ranking.left_out == ["2024-03-02"]


def test_no_ranking_for_a_single_period_or_no_breakdown():
    buckets = months(datetime(2024, 1, 1), datetime(2024, 2, 1))
    assert rank_periods([(buckets[0], 1.0, 100.0)], "month", "energy_kwh", DATA) is None
    assert rank_periods([], None, "energy_kwh", DATA) is None
