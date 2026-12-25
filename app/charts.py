"""Charts for the web page, built from the breakdowns the tools returned.

The chart shows the same figures the answer is told to quote: the meter energy per period
(the power sum when the meter cannot be used), the meter specific yield, or the performance
ratio. The page draws it; nothing here calls the model.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from pydantic import BaseModel

from app.agent import AgentResult

PER = {"hourly": "hour", "daily": "day", "monthly": "month", "yearly": "year"}


class Chart(BaseModel):
    title: str
    unit: str
    labels: list[str]
    values: list[float | None]


def period_label(period: str, aggregation: str) -> str:
    """'2024-02' -> 'Feb 2024', '2024-02-01' -> '1 Feb', '2024-02-01 13:00' -> '13:00'."""
    formats = {
        "monthly": ("%Y-%m", "%b %Y"),
        "daily": ("%Y-%m-%d", "%-d %b"),
        "hourly": ("%Y-%m-%d %H:%M", "%H:%M"),
    }
    if aggregation not in formats:
        return period
    parse, show = formats[aggregation]
    try:
        return datetime.strptime(period, parse).strftime(show)
    except ValueError:
        return period


def _meter_first(row: dict[str, Any], meter: str, power: str) -> float | None:
    if row.get(meter) is not None and not row.get("meter_spans_earlier_gap"):
        return row[meter]
    return row.get(power)


def _value(tool: str, row: dict[str, Any]) -> float | None:
    if tool == "energy":
        value = _meter_first(row, "meter_delta_kwh", "energy_kwh")
        return None if value is None else round(value)
    if tool == "specific_yield":
        value = _meter_first(row, "meter_specific_yield_kwh_per_kwp", "specific_yield_kwh_per_kwp")
        return None if value is None else round(value, 2)
    value = row.get("pr_pct")
    return None if value is None else round(value, 1)


TITLES = {
    "energy": ("Energy", "kWh"),
    "specific_yield": ("Energy per kW of panels", "kWh per kW"),
    "performance_ratio": ("Performance ratio", "%"),
}


def chart_for(result: AgentResult) -> Chart | None:
    """A chart of the last breakdown of two or more periods, or None."""
    for call in reversed(result.tool_calls):
        if call.name not in TITLES:
            continue
        try:
            output = json.loads(call.output)
        except ValueError:
            continue
        if not isinstance(output, dict):
            continue
        rows = output.get("breakdown") or []
        aggregation = output.get("aggregation", "")
        if len(rows) < 2 or aggregation not in PER:
            continue
        name, unit = TITLES[call.name]
        return Chart(
            title=f"{name} per {PER[aggregation]}",
            unit=unit,
            labels=[period_label(str(row.get("period")), aggregation) for row in rows],
            values=[_value(call.name, row) for row in rows],
        )
    return None
