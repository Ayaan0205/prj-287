"""Shared scheduling objective function and honest metric accounting."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Optional, Tuple

from prj287.config import ObjectiveWeights, load_objective_weights
from prj287.models import (
    ObjectiveComponents,
    OperationKind,
    RailwayInstance,
    ScheduleMetrics,
    ScheduleSolution,
)


@dataclass(frozen=True)
class EvaluationResult:
    total_cost: float
    components: ObjectiveComponents
    metrics: ScheduleMetrics
    unserved_units: int


def evaluate_schedule(
    instance: RailwayInstance,
    solution: ScheduleSolution,
    weights: Optional[ObjectiveWeights] = None,
) -> EvaluationResult:
    """Evaluate C = w_u * U + w_l * L + w_e * E + w_d * D using one shared source of truth."""
    w = weights or load_objective_weights()
    demand_map = {d.demand_id: d for d in instance.demands}

    served_unload_end: Dict[str, int] = {}
    empty_hours = 0.0
    detention_hours = 0.0

    for rake_sched in solution.rakes:
        for op in rake_sched.operations:
            dur = float(op.end_hour - op.start_hour)
            if op.kind == OperationKind.EMPTY_MOVE:
                empty_hours += dur
            elif op.kind == OperationKind.WAIT:
                detention_hours += dur
            elif op.kind == OperationKind.UNLOAD and op.demand_id is not None:
                served_unload_end[op.demand_id] = op.end_hour

    unserved_units = 0
    for did in solution.unserved_demands:
        d = demand_map.get(did)
        if d is not None:
            unserved_units += d.quantity

    total_lateness_hours = 0.0
    for did, unload_end in served_unload_end.items():
        d = demand_map.get(did)
        if d is not None and unload_end > d.due_hour:
            total_lateness_hours += float(unload_end - d.due_hour)

    c_unserved = round(w.w_u * float(unserved_units), 6)
    c_lateness = round(w.w_l * total_lateness_hours, 6)
    c_empty = round(w.w_e * empty_hours, 6)
    c_detention = round(w.w_d * detention_hours, 6)
    total_cost = round(c_unserved + c_lateness + c_empty + c_detention, 6)

    components = ObjectiveComponents(
        unserved=c_unserved,
        lateness=c_lateness,
        empty=c_empty,
        detention=c_detention,
    )
    metrics = ScheduleMetrics(
        demands_served=len(served_unload_end),
        total_demands=len(instance.demands),
        empty_movement=round(empty_hours, 4),
        total_lateness_hours=round(total_lateness_hours, 4),
        total_detention_hours=round(detention_hours, 4),
    )
    return EvaluationResult(
        total_cost=total_cost,
        components=components,
        metrics=metrics,
        unserved_units=unserved_units,
    )


def compute_improvement_pct(
    initial_cost: float, best_cost: float
) -> Tuple[Optional[float], str]:
    """Compute percentage improvement safely; never divide by zero."""
    if initial_cost <= 0.0:
        return (
            None,
            "N/A: initial_cost is 0.0, so relative percentage improvement is undefined.",
        )
    pct = round(100.0 * (initial_cost - best_cost) / initial_cost, 4)
    if pct == 0.0:
        return 0.0, "No improvement over initial feasible schedule within run budget."
    return pct, "Computed on identical instance, scenario, and shared objective function."
