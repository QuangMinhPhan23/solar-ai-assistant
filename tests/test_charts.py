"""Charts built from the tools' breakdowns for the web page."""

import json

from app.agent import AgentResult, ToolCallRecord
from app.charts import chart_for, period_label


def result(*calls):
    records = [ToolCallRecord(name, "{}", json.dumps(output)) for name, output in calls]
    return AgentResult(answer="", messages=[], tool_calls=records)


def energy_output(rows, aggregation="monthly"):
    return {"aggregation": aggregation, "breakdown": rows}


def test_energy_chart_uses_the_meter_and_falls_back_to_the_power_sum():
    rows = [
        {"period": "2024-01", "energy_kwh": 89490, "meter_delta_kwh": 103197.4},
        {"period": "2024-02", "energy_kwh": 101687, "meter_delta_kwh": None},
        {
            "period": "2024-03",
            "energy_kwh": 90020,
            "meter_delta_kwh": 150000,
            "meter_spans_earlier_gap": True,
        },
    ]
    chart = chart_for(result(("energy", energy_output(rows))))
    assert chart.title == "Energy per month"
    assert chart.unit == "kWh"
    assert chart.labels == ["Jan 2024", "Feb 2024", "Mar 2024"]
    assert chart.values == [103197, 101687, 90020]


def test_performance_ratio_chart_and_the_last_breakdown_wins():
    pr = {
        "aggregation": "monthly",
        "breakdown": [
            {"period": "2025-04", "pr_pct": 34.83},
            {"period": "2025-05", "pr_pct": None},
        ],
    }
    energy = energy_output([{"period": "2025-04", "energy_kwh": 1, "meter_delta_kwh": 2}] * 2)
    chart = chart_for(result(("energy", energy), ("performance_ratio", pr)))
    assert chart.title == "Performance ratio per month"
    assert chart.unit == "%"
    assert chart.values == [34.8, None]


def test_no_chart_without_a_breakdown_of_two_or_more_periods():
    assert chart_for(result(("energy", {"aggregation": "default", "breakdown": None}))) is None
    one = energy_output([{"period": "2024-01", "energy_kwh": 1, "meter_delta_kwh": 1}])
    assert chart_for(result(("energy", one))) is None
    assert chart_for(result(("search_documents", {"results": []}))) is None
    assert chart_for(result(("energy", "not json"))) is None


def test_period_labels():
    assert period_label("2024", "yearly") == "2024"
    assert period_label("2024-02", "monthly") == "Feb 2024"
    assert period_label("2024-02-01", "daily") == "1 Feb"
    assert period_label("2024-02-01 13:00", "hourly") == "13:00"
    assert period_label("odd", "monthly") == "odd"
