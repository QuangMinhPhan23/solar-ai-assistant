"""Function 2: specific yield, kWh/kWp.

specific_yield = energy_kwh / dc_capacity_kwp, with energy_kwh exactly as in the energy tool
(sum of 5-minute power, power not null and >= 0) and dc_capacity_kwp from app/config.py. The
same ratio on the cumulative meter delta is returned as a cross-check that is not affected by
data gaps.
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.config import get_settings
from app.tools.common import (
    RANKINGS_DESCRIPTION,
    AggregatedRangeInput,
    Coverage,
    Ranking,
    ToolError,
    ToolSpec,
    make_coverage,
    rnd,
)
from app.tools.energy import compute_energy, energy_rankings, total_meter_delta


class SpecificYieldInput(AggregatedRangeInput):
    pass


class SpecificYieldRow(BaseModel):
    period: str
    specific_yield_kwh_per_kwp: float
    meter_specific_yield_kwh_per_kwp: float | None
    energy_kwh: float
    coverage_pct: float


class SpecificYieldOutput(BaseModel):
    start_date: str
    end_date: str
    aggregation: str
    dc_capacity_kwp: float
    specific_yield_kwh_per_kwp: float = Field(description="Power-sum energy / DC capacity.")
    meter_specific_yield_kwh_per_kwp: float | None = Field(
        description="Meter-delta energy / DC capacity (gap-free cross-check)."
    )
    energy_kwh: float
    meter_delta_kwh: float | None
    coverage: Coverage
    breakdown: list[SpecificYieldRow] | None = None
    rankings: list[Ranking] | None = Field(default=None, description=RANKINGS_DESCRIPTION)
    method: str = (
        "specific_yield = energy_kwh / DC capacity (kWp), energy from 5-minute power; coverage "
        "below 100% means an undercount; the meter-based yield is the cross-check."
    )


def run(params: SpecificYieldInput) -> SpecificYieldOutput | ToolError:
    rows = compute_energy(params)
    if isinstance(rows, ToolError):
        return rows
    capacity_kwp = get_settings().dc_capacity_kwp

    def per_kwp(value_kwh: float | None) -> float | None:
        return None if value_kwh is None else value_kwh / capacity_kwp

    total = sum(r.energy_kwh for r in rows)
    meter = total_meter_delta(rows)
    breakdown = rankings = None
    if params.unit is not None:
        breakdown = [
            SpecificYieldRow(
                period=r.bucket.label,
                specific_yield_kwh_per_kwp=rnd(per_kwp(r.energy_kwh), 3),
                meter_specific_yield_kwh_per_kwp=rnd(per_kwp(r.meter_delta_kwh), 3),
                energy_kwh=rnd(r.energy_kwh),
                coverage_pct=make_coverage(
                    r.intervals_with_power, r.bucket.intervals_expected
                ).coverage_pct,
            )
            for r in rows
        ]
        rankings = energy_rankings(rows, params.unit, per_kwp=capacity_kwp)
    return SpecificYieldOutput(
        start_date=str(params.start_date),
        end_date=str(params.end_date),
        aggregation=params.aggregation,
        dc_capacity_kwp=capacity_kwp,
        specific_yield_kwh_per_kwp=rnd(per_kwp(total), 3),
        meter_specific_yield_kwh_per_kwp=rnd(per_kwp(meter), 3),
        energy_kwh=rnd(total),
        meter_delta_kwh=rnd(meter),
        coverage=make_coverage(
            sum(r.intervals_with_power for r in rows),
            sum(r.bucket.intervals_expected for r in rows),
        ),
        breakdown=breakdown,
        rankings=rankings,
    )


TOOL = ToolSpec(
    name="specific_yield",
    description=(
        "Specific yield in kWh/kWp (energy divided by the plant's DC capacity) for a date "
        "range, optionally broken down hourly, daily, monthly or yearly. Energy is the sum of "
        "5-minute power; a meter-based yield and data coverage are included as cross-checks."
    ),
    input_model=SpecificYieldInput,
    run=run,
)
