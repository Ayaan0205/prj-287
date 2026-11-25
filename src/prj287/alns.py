"""ALNS search loop with distinct destroy operators, CP-SAT repair, and independent validation."""

from __future__ import annotations

import math
import random
import time
from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from prj287.config import ObjectiveWeights, load_objective_weights
from prj287.cpsat_repair import RepairResult, repair_neighbourhood_cpsat
from prj287.graph import TimeExpandedGraph
from prj287.models import (
    FeasibilityReport,
    IterationTrace,
    OperationKind,
    RailwayInstance,
    ScheduleSolution,
    SolverStatus,
)
from prj287.objective import EvaluationResult, evaluate_schedule
from prj287.validator import validate_schedule

DESTROY_OPERATORS = ("random", "time_window", "bottleneck_geographic")

RepairCallable = Callable[
    [
        RailwayInstance,
        TimeExpandedGraph,
        ScheduleSolution,
        Set[str],
        Set[str],
        ObjectiveWeights,
        float,
        int,
    ],
    RepairResult,
]

SelectorCallable = Callable[
    [Dict[str, float], Tuple[str, ...], random.Random],
    Tuple[str, str],
]


@dataclass
class ALNSRunOutput:
    best_solution: ScheduleSolution
    best_eval: EvaluationResult
    best_validation: FeasibilityReport
    initial_eval: EvaluationResult
    initial_validation: FeasibilityReport
    iterations: List[IterationTrace]
    operator_counts: Dict[str, int]
    cpsat_status_counts: Dict[str, int]
    infeasible_or_invalid_candidates: int
    accepted_candidates: int
    improvements_count: int
    total_cpsat_ms: float
    logs: List[str]
    experience_records: List[Dict[str, Any]]


def _served_demands_with_rakes(
    solution: ScheduleSolution,
) -> Tuple[Dict[str, str], Dict[str, Tuple[int, int]]]:
    demand_to_rake: Dict[str, str] = {}
    demand_interval: Dict[str, Tuple[int, int]] = {}
    for rs in solution.rakes:
        for op in rs.operations:
            if op.demand_id is not None:
                demand_to_rake[op.demand_id] = rs.rake_id
                if op.demand_id not in demand_interval:
                    demand_interval[op.demand_id] = (op.start_hour, op.end_hour)
                else:
                    s0, e0 = demand_interval[op.demand_id]
                    demand_interval[op.demand_id] = (min(s0, op.start_hour), max(e0, op.end_hour))
    return demand_to_rake, demand_interval


def select_neighbourhood(
    operator: str,
    instance: RailwayInstance,
    solution: ScheduleSolution,
    rng: random.Random,
    max_destroy: int = 8,
) -> Tuple[Set[str], Set[str]]:
    """Select genuinely distinct destroy neighbourhoods for each operator."""
    demand_map = {d.demand_id: d for d in instance.demands}
    rake_ids = [r.rake_id for r in instance.rakes]
    rakes_by_class: Dict[str, List[str]] = defaultdict(list)
    for r in instance.rakes:
        rakes_by_class[r.commodity_class].append(r.rake_id)

    demand_to_rake, demand_interval = _served_demands_with_rakes(solution)
    served_ids = sorted(demand_to_rake.keys())
    unserved_ids = sorted(solution.unserved_demands)
    target_k = min(max_destroy, max(3, len(instance.demands) // 3))

    destroyed: Set[str] = set()
    editable_rakes: Set[str] = set()

    if operator == "random":
        # Pure random sampling across served + unserved demands
        all_ids = sorted(demand_map.keys())
        k = min(target_k, len(all_ids))
        picked = rng.sample(all_ids, k)
        destroyed.update(picked)
        for did in picked:
            if did in demand_to_rake:
                editable_rakes.add(demand_to_rake[did])
        # Add 1-2 compatible rakes so unserved or reassigned demands can move across rakes
        needed_classes = {demand_map[did].commodity_class for did in destroyed}
        for cc in sorted(needed_classes):
            pool = [r for r in rakes_by_class[cc] if r not in editable_rakes]
            if pool:
                editable_rakes.add(rng.choice(pool))

    elif operator == "time_window":
        # Select a contiguous 12h-15h time window, biased toward windows with lateness or unserved releases
        win_len = max(instance.time_bucket_hours * 4, 12)
        starts = list(
            range(0, max(1, instance.horizon_hours - win_len + 1), instance.time_bucket_hours)
        )
        win_scores: List[float] = []
        for ws in starts:
            we = ws + win_len
            score = 1.0
            for did in unserved_ids:
                d = demand_map[did]
                if ws <= d.release_hour <= we:
                    score += 4.0
            for did, (s_h, e_h) in demand_interval.items():
                if not (e_h <= ws or s_h >= we):
                    d = demand_map[did]
                    late = max(0, e_h - d.due_hour)
                    score += 1.0 + 0.5 * late
            win_scores.append(score)

        chosen_ws = rng.choices(starts, weights=win_scores, k=1)[0]
        chosen_we = chosen_ws + win_len

        window_served = [
            did
            for did, (s_h, e_h) in demand_interval.items()
            if not (e_h <= chosen_ws or s_h >= chosen_we)
        ]
        window_unserved = [
            did for did in unserved_ids if chosen_ws <= demand_map[did].release_hour <= chosen_we
        ]
        pool = window_unserved + window_served
        if not pool:
            pool = sorted(demand_map.keys())
        rng.shuffle(pool)
        destroyed.update(pool[:target_k])
        for did in destroyed:
            if did in demand_to_rake:
                editable_rakes.add(demand_to_rake[did])
        # Also include rakes active in that time window
        for rs in solution.rakes:
            for op in rs.operations:
                if not (op.end_hour <= chosen_ws or op.start_hour >= chosen_we):
                    editable_rakes.add(rs.rake_id)
                    break

    elif operator == "bottleneck_geographic":
        # Score stations by terminal bay congestion + empty move traffic + unserved pressure
        station_pain: Dict[str, float] = {s.station_id: 0.5 for s in instance.stations}
        bay_usage: Dict[Tuple[str, int], int] = defaultdict(int)
        for rs in solution.rakes:
            for op in rs.operations:
                if op.kind in (OperationKind.LOAD, OperationKind.UNLOAD):
                    bay_usage[(op.origin, op.start_hour)] += 1
                    station_pain[op.origin] += 1.5
                elif op.kind == OperationKind.EMPTY_MOVE:
                    station_pain[op.origin] += 1.0
                    station_pain[op.destination] += 1.0
        for (sid, _), cnt in bay_usage.items():
            if cnt >= 2:
                station_pain[sid] += 3.0 * cnt
        for did in unserved_ids:
            d = demand_map[did]
            station_pain[d.origin] += 4.0
            station_pain[d.destination] += 2.5

        ranked_stns = sorted(station_pain.keys(), key=lambda s: station_pain[s], reverse=True)
        # Pick top bottleneck station (with mild stochasticity among top 3 to avoid cycling)
        top_k = ranked_stns[: min(3, len(ranked_stns))]
        top_weights = [station_pain[s] for s in top_k]
        focal_stn = rng.choices(top_k, weights=top_weights, k=1)[0]

        touching_unserved = [
            did
            for did in unserved_ids
            if demand_map[did].origin == focal_stn or demand_map[did].destination == focal_stn
        ]
        touching_served = [
            did
            for did in served_ids
            if demand_map[did].origin == focal_stn or demand_map[did].destination == focal_stn
        ]
        # Rank touching served demands by lateness + priority
        touching_served.sort(
            key=lambda did: max(0, demand_interval[did][1] - demand_map[did].due_hour),
            reverse=True,
        )
        geo_pool = touching_unserved + touching_served
        if len(geo_pool) < 3:
            # Expand to other unserved or served demands touching adjacent stations
            extras = [did for did in unserved_ids if did not in geo_pool] + [
                did for did in served_ids if did not in geo_pool
            ]
            rng.shuffle(extras)
            geo_pool.extend(extras)
        destroyed.update(geo_pool[:target_k])
        for did in destroyed:
            if did in demand_to_rake:
                editable_rakes.add(demand_to_rake[did])
        # Include rakes visiting focal station or starting nearby
        for rs in solution.rakes:
            if any(op.origin == focal_stn or op.destination == focal_stn for op in rs.operations):
                editable_rakes.add(rs.rake_id)
    else:
        raise ValueError(f"Unknown destroy operator '{operator}'.")

    # Ensure at least 2 compatible rakes are editable (bounded to keep CP-SAT local & fast)
    for did in list(destroyed):
        cc = demand_map[did].commodity_class
        if not any(
            r.commodity_class == cc for r in instance.rakes if r.rake_id in editable_rakes
        ):
            if rakes_by_class[cc]:
                editable_rakes.add(rng.choice(rakes_by_class[cc]))
    if not editable_rakes and rake_ids:
        editable_rakes.add(rake_ids[0])

    # Cap editable rakes so repair stays genuinely local and preserves frozen rakes when possible
    max_editable = max(2, min(len(rake_ids) - 1, 5)) if len(rake_ids) > 2 else len(rake_ids)
    if len(editable_rakes) > max_editable:
        # Keep rakes that own destroyed served demands first
        must_keep = {demand_to_rake[did] for did in destroyed if did in demand_to_rake}
        if len(must_keep) <= max_editable:
            others = sorted(editable_rakes - must_keep)
            rng.shuffle(others)
            editable_rakes = must_keep | set(others[: max_editable - len(must_keep)])
        else:
            # Trim destroyed demands to fit max_editable rakes cleanly
            keep_rakes = set(sorted(must_keep)[:max_editable])
            destroyed = {
                did
                for did in destroyed
                if did not in demand_to_rake or demand_to_rake[did] in keep_rakes
            }
            editable_rakes = keep_rakes

    return destroyed, editable_rakes


def extract_pre_decision_features(
    instance: RailwayInstance,
    solution: ScheduleSolution,
    eval_res: EvaluationResult,
    iteration: int,
    max_iterations: int,
    scenario_multiplier: float,
    stagnation_steps: int,
) -> Dict[str, float]:
    """Compute strictly pre-decision state features (known before selecting destroy operator)."""
    total_d = max(1, len(instance.demands))
    unserved_ratio = len(solution.unserved_demands) / float(total_d)

    # Terminal congestion ratio: max bay utilization across all station-buckets
    station_cap = {s.station_id: max(1, s.loading_capacity) for s in instance.stations}
    bay_usage: Dict[Tuple[str, int], int] = defaultdict(int)
    empty_ops = 0
    total_ops = 0
    for rs in solution.rakes:
        for op in rs.operations:
            total_ops += 1
            if op.kind in (OperationKind.LOAD, OperationKind.UNLOAD):
                bay_usage[(op.origin, op.start_hour)] += 1
            elif op.kind == OperationKind.EMPTY_MOVE:
                empty_ops += 1
    max_congestion = 0.0
    if bay_usage:
        max_congestion = max(cnt / float(station_cap[sid]) for (sid, _), cnt in bay_usage.items())

    total_cost = max(1.0, eval_res.total_cost)
    return {
        "unserved_ratio": round(unserved_ratio, 5),
        "lateness_cost_share": round((eval_res.components.lateness or 0.0) / total_cost, 5),
        "empty_cost_share": round((eval_res.components.empty or 0.0) / total_cost, 5),
        "detention_cost_share": round((eval_res.components.detention or 0.0) / total_cost, 5),
        "max_terminal_congestion": round(max_congestion, 5),
        "empty_op_ratio": round(empty_ops / float(max(1, total_ops)), 5),
        "progress_ratio": round(iteration / float(max(1, max_iterations)), 5),
        "stagnation_ratio": round(stagnation_steps / float(max(1, max_iterations)), 5),
        "scenario_multiplier": round(float(scenario_multiplier), 5),
        "demand_to_rake_ratio": round(len(instance.demands) / float(max(1, len(instance.rakes))), 5),
    }


def run_alns(
    instance: RailwayInstance,
    graph: TimeExpandedGraph,
    initial_solution: ScheduleSolution,
    weights: Optional[ObjectiveWeights] = None,
    iterations: int = 60,
    time_limit_s: float = 15.0,
    cpsat_time_limit_s: float = 1.5,
    seed: int = 42,
    scenario_multiplier: float = 1.0,
    selector_fn: Optional[SelectorCallable] = None,
    repair_fn: Optional[RepairCallable] = None,
) -> ALNSRunOutput:
    """Run bounded ALNS + CP-SAT local repair with independent validation and best tracking."""
    w = weights or load_objective_weights()
    rng = random.Random(seed)
    repair_impl = repair_fn or repair_neighbourhood_cpsat

    init_val = validate_schedule(instance, graph, initial_solution)
    if not init_val.valid:
        raise ValueError(f"Initial schedule failed validation: {init_val.violations}")
    init_eval = evaluate_schedule(instance, initial_solution, w)

    incumbent = initial_solution.model_copy(deep=True)
    incumbent_eval = init_eval
    best = initial_solution.model_copy(deep=True)
    best_eval = init_eval
    best_val = init_val

    # Classical ALNS adaptive operator weights
    op_weights: Dict[str, float] = {op: 1.0 for op in DESTROY_OPERATORS}
    op_counts: Counter = Counter()
    cpsat_status_counts: Counter = Counter()
    traces: List[IterationTrace] = []
    logs: List[str] = [
        f"Initial feasible schedule validated: cost={init_eval.total_cost:.2f}, "
        f"served={init_eval.metrics.demands_served}/{init_eval.metrics.total_demands}."
    ]
    experiences: List[Dict[str, Any]] = []

    infeasible_or_invalid = 0
    accepted_count = 0
    improvements_count = 0
    total_cpsat_ms = 0.0
    stagnation = 0

    # Simulated annealing schedule calibrated to initial cost scale
    temperature = max(25.0, init_eval.total_cost * 0.04)
    cooling_rate = 0.94
    min_temp = 1.0

    t_start = time.perf_counter()

    for it in range(1, iterations + 1):
        elapsed_s = time.perf_counter() - t_start
        if elapsed_s >= time_limit_s:
            logs.append(f"Stopped at iteration {it - 1}: wall-clock budget {time_limit_s:.1f}s reached.")
            break

        features = extract_pre_decision_features(
            instance=instance,
            solution=incumbent,
            eval_res=incumbent_eval,
            iteration=it,
            max_iterations=max(1, iterations),
            scenario_multiplier=scenario_multiplier,
            stagnation_steps=stagnation,
        )

        # Operator selection (learned hook or classical adaptive roulette)
        if selector_fn is not None:
            chosen_op, selector_mode = selector_fn(features, DESTROY_OPERATORS, rng)
            if chosen_op not in DESTROY_OPERATORS:
                chosen_op = rng.choice(DESTROY_OPERATORS)
                selector_mode = "classical_fallback_invalid_op"
        else:
            w_list = [op_weights[op] for op in DESTROY_OPERATORS]
            chosen_op = rng.choices(DESTROY_OPERATORS, weights=w_list, k=1)[0]
            selector_mode = "classical_adaptive"

        op_counts[chosen_op] += 1

        # 1. Destroy neighbourhood
        destroyed, editable_rakes = select_neighbourhood(
            operator=chosen_op,
            instance=instance,
            solution=incumbent,
            rng=rng,
        )

        # Remaining time cap for CP-SAT call
        rem_s = max(0.1, min(cpsat_time_limit_s, time_limit_s - (time.perf_counter() - t_start)))

        # 2. Local exact CP-SAT repair
        repair_res = repair_impl(
            instance,
            graph,
            incumbent,
            destroyed,
            editable_rakes,
            w,
            rem_s,
            seed + it * 97,
        )
        cpsat_status_counts[repair_res.status.value] += 1
        total_cpsat_ms += repair_res.cpsat_ms

        cand_valid = False
        val_violations: List[str] = []
        cand_cost: Optional[float] = None
        accepted = False
        improved_best = False
        decision_reason = ""
        cost_before = incumbent_eval.total_cost

        # 3. Independent whole-schedule validation before any acceptance
        if repair_res.solution is None or repair_res.status not in (
            SolverStatus.OPTIMAL,
            SolverStatus.FEASIBLE,
        ):
            infeasible_or_invalid += 1
            decision_reason = f"rejected_repair_status:{repair_res.status.value}"
            stagnation += 1
        else:
            cand_val = validate_schedule(
                instance=instance,
                graph=graph,
                solution=repair_res.solution,
                frozen_operations=repair_res.frozen_operations,
            )
            cand_valid = cand_val.valid
            val_violations = cand_val.violations
            if not cand_valid:
                infeasible_or_invalid += 1
                decision_reason = "rejected_validation_failed"
                stagnation += 1
            else:
                cand_eval = evaluate_schedule(instance, repair_res.solution, w)
                cand_cost = cand_eval.total_cost
                delta = cand_cost - incumbent_eval.total_cost

                if cand_cost < best_eval.total_cost - 1e-9:
                    best = repair_res.solution.model_copy(deep=True)
                    best_eval = cand_eval
                    best_val = cand_val
                    incumbent = repair_res.solution.model_copy(deep=True)
                    incumbent_eval = cand_eval
                    accepted = True
                    improved_best = True
                    improvements_count += 1
                    accepted_count += 1
                    stagnation = 0
                    decision_reason = "accepted_new_best"
                    op_weights[chosen_op] = min(20.0, op_weights[chosen_op] * 0.85 + 3.0)
                    logs.append(
                        f"Iter {it} [{chosen_op}]: new best feasible cost={best_eval.total_cost:.2f} "
                        f"(served={best_eval.metrics.demands_served}/{best_eval.metrics.total_demands}, "
                        f"CP-SAT={repair_res.status.value} {repair_res.cpsat_ms:.1f}ms)."
                    )
                elif delta < -1e-9:
                    incumbent = repair_res.solution.model_copy(deep=True)
                    incumbent_eval = cand_eval
                    accepted = True
                    accepted_count += 1
                    stagnation = 0
                    decision_reason = "accepted_improving_incumbent"
                    op_weights[chosen_op] = min(20.0, op_weights[chosen_op] * 0.85 + 1.5)
                elif abs(delta) <= 1e-9:
                    # Identical objective cost: keep best untouched, mild stagnation
                    decision_reason = "rejected_no_change"
                    stagnation += 1
                    op_weights[chosen_op] = max(0.3, op_weights[chosen_op] * 0.96)
                else:
                    # Transparent simulated annealing acceptance for valid worsening move
                    prob = math.exp(-delta / max(min_temp, temperature))
                    if rng.random() < prob:
                        incumbent = repair_res.solution.model_copy(deep=True)
                        incumbent_eval = cand_eval
                        accepted = True
                        accepted_count += 1
                        decision_reason = f"accepted_sa_p={prob:.3f}"
                        op_weights[chosen_op] = max(0.3, op_weights[chosen_op] * 0.95 + 0.25)
                    else:
                        decision_reason = "rejected_worse_cost"
                        op_weights[chosen_op] = max(0.3, op_weights[chosen_op] * 0.95)
                    stagnation += 1

        temperature = max(min_temp, temperature * cooling_rate)

        traces.append(
            IterationTrace(
                iteration=it,
                operator=chosen_op,
                selector_mode=selector_mode,
                destroyed_demands=sorted(destroyed),
                editable_rakes=sorted(editable_rakes),
                cpsat_status=repair_res.status,
                cpsat_ms=repair_res.cpsat_ms,
                candidate_valid=cand_valid,
                validation_violations=val_violations,
                candidate_cost=cand_cost,
                incumbent_cost=incumbent_eval.total_cost,
                best_cost=best_eval.total_cost,
                accepted=accepted,
                decision_reason=decision_reason,
                improved_best=improved_best,
            )
        )

        # Log pre-decision features + real outcome for Day 2 contextual selector training
        improvement_delta = (cost_before - cand_cost) if (cand_valid and cand_cost is not None) else 0.0
        experiences.append(
            {
                "instance_id": instance.instance_id,
                "seed": seed,
                "iteration": it,
                "operator": chosen_op,
                **features,
                "candidate_valid": int(cand_valid),
                "improvement_delta": round(float(improvement_delta), 4),
                "improved": int(cand_valid and improvement_delta > 1e-9),
            }
        )

    # Final independent whole-schedule verification on the best schedule returned
    final_val = validate_schedule(instance, graph, best)
    if not final_val.valid:
        # Defensive safety net: never return an invalid best schedule; revert to validated initial
        logs.append(
            f"Safety fallback triggered: final validation failed ({final_val.violations}); reverting to initial feasible plan."
        )
        best = initial_solution.model_copy(deep=True)
        best_eval = init_eval
        final_val = init_val

    return ALNSRunOutput(
        best_solution=best,
        best_eval=best_eval,
        best_validation=final_val,
        initial_eval=init_eval,
        initial_validation=init_val,
        iterations=traces,
        operator_counts=dict(op_counts),
        cpsat_status_counts=dict(cpsat_status_counts),
        infeasible_or_invalid_candidates=infeasible_or_invalid,
        accepted_candidates=accepted_count,
        improvements_count=improvements_count,
        total_cpsat_ms=round(total_cpsat_ms, 3),
        logs=logs,
        experience_records=experiences,
    )
