import random
import typing
from datetime import date, datetime, timedelta

import pytest
from pydantic import ValidationError

from app.tools import common, energy
from app.tools.common import (
    AGGREGATION_UNITS,
    AggregatedRangeInput,
    Aggregation,
    DateRangeInput,
    ToolError,
    count_buckets,
    plan_buckets,
)


def test_end_date_is_inclusive():
    params = DateRangeInput(start_date="2024-01-31", end_date="2024-01-31")
    assert params.start == datetime(2024, 1, 31)
    assert params.end_exclusive == datetime(2024, 2, 1)


def test_inverted_dates_rejected():
    with pytest.raises(ValidationError, match="before start_date"):
        DateRangeInput(start_date="2024-02-01", end_date="2024-01-01")


@pytest.mark.parametrize("bad", ["2024/01/01", "January 2024", "2024-13-01", ""])
def test_bad_date_format_rejected(bad):
    with pytest.raises(ValidationError):
        DateRangeInput(start_date=bad, end_date="2024-01-31")


def test_aggregation_whitelist():
    assert set(AGGREGATION_UNITS) == set(typing.get_args(Aggregation))
    assert set(AGGREGATION_UNITS.values()) == {None, "hour", "day", "month", "year"}
    with pytest.raises(ValidationError):
        AggregatedRangeInput(start_date="2024-01-01", end_date="2024-01-31", aggregation="weekly")
    with pytest.raises(ValidationError):
        AggregatedRangeInput(
            start_date="2024-01-01", end_date="2024-01-31", aggregation="day'); DROP TABLE x;--"
        )


def test_monthly_buckets_are_clipped_to_the_range():
    params = AggregatedRangeInput(
        start_date="2024-01-15", end_date="2024-03-10", aggregation="monthly"
    )
    buckets = plan_buckets(params.start, params.end_exclusive, params.unit)
    assert [b.label for b in buckets] == ["2024-01", "2024-02", "2024-03"]
    assert [b.intervals_expected for b in buckets] == [17 * 288, 29 * 288, 10 * 288]
    assert buckets[0].key == datetime(2024, 1, 1)


def test_default_is_one_bucket_with_null_key():
    params = AggregatedRangeInput(start_date="2024-01-01", end_date="2024-01-02")
    (bucket,) = plan_buckets(params.start, params.end_exclusive, params.unit)
    assert bucket.key is None
    assert bucket.intervals_expected == 2 * 288


def test_count_buckets_matches_plan():
    rng = random.Random(7)
    for _ in range(200):
        start = date(2024, 1, 1) + timedelta(days=rng.randrange(600))
        end = start + timedelta(days=rng.randrange(400))
        params = DateRangeInput(start_date=start, end_date=end)
        for unit in ("day", "month", "year"):
            planned = plan_buckets(params.start, params.end_exclusive, unit)
            if isinstance(planned, ToolError):
                assert count_buckets(params.start, params.end_exclusive, unit) > 400
            else:
                assert count_buckets(params.start, params.end_exclusive, unit) == len(planned)


def test_row_cap():
    ok = DateRangeInput(start_date="2024-01-01", end_date="2024-01-16")  # 384 hours
    too_many = DateRangeInput(start_date="2024-01-01", end_date="2024-01-17")  # 408 hours
    assert len(plan_buckets(ok.start, ok.end_exclusive, "hour")) == 384
    error = plan_buckets(too_many.start, too_many.end_exclusive, "hour")
    assert isinstance(error, ToolError)
    assert error.error == "breakdown_too_large"


def test_tool_returns_cap_error_before_querying(monkeypatch):
    def no_db(*args, **kwargs):
        raise AssertionError("the database must not be queried")

    monkeypatch.setattr(energy, "check_against_data", lambda params: None)
    monkeypatch.setattr(energy, "fetch_all", no_db)
    result = energy.run(
        energy.EnergyInput(start_date="2024-01-01", end_date="2025-08-31", aggregation="hourly")
    )
    assert isinstance(result, ToolError)
    assert result.error == "breakdown_too_large"
    assert "narrower" in result.hint


def test_rnd_keeps_none():
    assert common.rnd(None) is None
    assert common.rnd(1.23456, 3) == 1.235


def test_breakdown_too_large_message_names_the_aggregation():
    from app.tools.common import too_many_rows

    assert "A daily breakdown" in too_many_rows(601, "day").message
    assert "An hourly breakdown" in too_many_rows(9000, "hour").message
    assert "A monthly breakdown" in too_many_rows(500, "month").message
