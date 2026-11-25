"""Feasible initial schedule builder with explicit unserved-demand fallback."""

from __future__ import annotations

from collections import defaultdict
from typing import Dict, List, Optional, Tuple

from prj287.config import ObjectiveWeights, load_objective_weights
from prj287.graph import TimeExpandedGraph
from prj287.models import (
    Demand,
    Operation,
    OperationKind,
    RailwayInstance,
    Rake,
    RakeSchedule,
    ScheduleSolution,
)


def expand_demand_service_ops(
    instance: RailwayInstance,
    graph: TimeExpandedGraph,
    rake: Rake,
    curr_station: str,
    curr_hour: int,
    demand: Demand,
    load_start_hour: int,
) -> Optional[Tuple[List[Operation], str, int]]:
    """Build exact continuous WAIT/EMPTY_MOVE/LOAD/LOADED_MOVE/UNLOAD chain for one demand."""
    ops: List[Operation] = []
    t = curr_hour
    pos = curr_station

    # 1. Empty repositioning along valid directed edges
    if pos != demand.origin:
        empty_edges = graph.shortest_path_edges(pos, demand.origin)
        if empty_edges is None:
            return None
        for edge in empty_edges:
            if t + edge.travel_hours > load_start_hour:
                return None
            ops.append(
                Operation(
                    rake_id=rake.rake_id,
                    kind=OperationKind.EMPTY_MOVE,
                    origin=edge.from_station,
                    destination=edge.to_station,
                    start_hour=t,
                    end_hour=t + edge.travel_hours,
                    demand_id=None,
                )
            )
            t += edge.travel_hours
            pos = edge.to_station

    if t > load_start_hour:
        return None

    # 2. Waiting at demand origin until load_start_hour
    if t < load_start_hour:
        ops.append(
            Operation(
                rake_id=rake.rake_id,
                kind=OperationKind.WAIT,
                origin=pos,
                destination=pos,
                start_hour=t,
                end_hour=load_start_hour,
                demand_id=None,
            )
        )
        t = load_start_hour

    # 3. Loading
    if t < demand.release_hour:
        return None
    if t + instance.load_hours > instance.horizon_hours:
        return None
    ops.append(
        Operation(
            rake_id=rake.rake_id,
            kind=OperationKind.LOAD,
            origin=demand.origin,
            destination=demand.origin,
            start_hour=t,
            end_hour=t + instance.load_hours,
            demand_id=demand.demand_id,
        )
    )
    t += instance.load_hours

    # 4. Loaded movement hop-by-hop
    loaded_edges = graph.shortest_path_edges(demand.origin, demand.destination)
    if loaded_edges is None:
        return None
    for edge in loaded_edges:
        if t + edge.travel_hours > instance.horizon_hours:
            return None
        ops.append(
            Operation(
                rake_id=rake.rake_id,
                kind=OperationKind.LOADED_MOVE,
                origin=edge.from_station,
                destination=edge.to_station,
                start_hour=t,
                end_hour=t + edge.travel_hours,
                demand_id=demand.demand_id,
            )
        )
        t += edge.travel_hours

    # 5. Unloading
    if t + instance.unload_hours > instance.horizon_hours:
        return None
    ops.append(
        Operation(
            rake_id=rake.rake_id,
            kind=OperationKind.UNLOAD,
            origin=demand.destination,
            destination=demand.destination,
            start_hour=t,
            end_hour=t + instance.unload_hours,
            demand_id=demand.demand_id,
        )
    )
    t += instance.unload_hours
    return ops, demand.destination, t


def build_initial_feasible_schedule(
    instance: RailwayInstance,
    graph: TimeExpandedGraph,
    weights: Optional[ObjectiveWeights] = None,
) -> ScheduleSolution:
    """Construct a deterministic, feasible greedy baseline schedule.

    Deliberately uses a simple chronological greedy heuristic (sorted by demand release/ID)
    with explicit unserved fallback so:
    1) It always produces a valid feasible schedule (even under tight terminal capacities).
    2) ALNS + CP-SAT has genuine combinatorial improvement room on non-trivial instances.
    """
    w = weights or load_objective_weights()
    station_cap = {s.station_id: s.loading_capacity for s in instance.stations}
    terminal_usage: Dict[Tuple[str, int], int] = defaultdict(int)

    rake_pos: Dict[str, str] = {r.rake_id: r.initial_station for r in instance.rakes}
    rake_time: Dict[str, int] = {r.rake_id: r.available_from_hour for r in instance.rakes}
    rake_ops: Dict[str, List[Operation]] = {r.rake_id: [] for r in instance.rakes}
    unserved: List[str] = []

    # Simple chronological order (release_hour, demand_id)
    ordered_demands = sorted(
        instance.demands, key=lambda d: (d.release_hour, d.demand_id)
    )

    dt = instance.time_bucket_hours

    def has_terminal_capacity(
        origin: str, load_start: int, dest: str, unload_start: int
    ) -> bool:
        if not instance.enforce_terminal_capacity:
            return True
        needed: Dict[Tuple[str, int], int] = defaultdict(int)
        for t in range(load_start, load_start + instance.load_hours, dt):
            needed[(origin, t)] += 1
        for t in range(unload_start, unload_start + instance.unload_hours, dt):
            needed[(dest, t)] += 1
        for key, inc in needed.items():
            if terminal_usage[key] + inc > station_cap[key[0]]:
                return False
        return True

    for demand in ordered_demands:
        loaded_travel = graph.shortest_travel_hours(demand.origin, demand.destination)
        if loaded_travel is None:
            unserved.append(demand.demand_id)
            continue

        best_choice: Optional[Tuple[float, Rake, int, List[Operation], str, int]] = None
        for rake in instance.rakes:
            if rake.commodity_class != demand.commodity_class:
                continue
            if rake.capacity_units < demand.quantity:
                continue
            empty_travel = graph.shortest_travel_hours(rake_pos[rake.rake_id], demand.origin)
            if empty_travel is None:
                continue

            earliest_load = max(demand.release_hour, rake_time[rake.rake_id] + empty_travel)
            # Snap up to time_bucket_hours
            if earliest_load % dt != 0:
                earliest_load = ((earliest_load // dt) + 1) * dt

            max_load = (
                instance.horizon_hours
                - instance.load_hours
                - loaded_travel
                - instance.unload_hours
            )
            chosen_load_start: Optional[int] = None
            for cand_t in range(earliest_load, max_load + 1, dt):
                unload_start = cand_t + instance.load_hours + loaded_travel
                if has_terminal_capacity(demand.origin, cand_t, demand.destination, unload_start):
                    chosen_load_start = cand_t
                    break

            if chosen_load_start is None:
                continue

            expanded = expand_demand_service_ops(
                instance=instance,
                graph=graph,
                rake=rake,
                curr_station=rake_pos[rake.rake_id],
                curr_hour=rake_time[rake.rake_id],
                demand=demand,
                load_start_hour=chosen_load_start,
            )
            if expanded is None:
                continue

            new_ops, end_stn, end_t = expanded
            lateness = max(0, end_t - demand.due_hour)
            wait_h = chosen_load_start - (rake_time[rake.rake_id] + empty_travel)
            # Evaluate incremental shared objective cost of serving this demand
            inc_cost = (
                w.w_l * lateness
                + w.w_e * empty_travel
                + w.w_d * max(0, wait_h)
            )
            # Only serve if incremental cost is strictly better than leaving unserved
            if inc_cost < w.w_u * demand.quantity:
                if best_choice is None or inc_cost < best_choice[0]:
                    best_choice = (inc_cost, rake, chosen_load_start, new_ops, end_stn, end_t)

        if best_choice is None:
            unserved.append(demand.demand_id)
        else:
            _, rake, load_start, new_ops, end_stn, end_t = best_choice
            rake_ops[rake.rake_id].extend(new_ops)
            rake_pos[rake.rake_id] = end_stn
            rake_time[rake.rake_id] = end_t
            if instance.enforce_terminal_capacity:
                unload_start = load_start + instance.load_hours + loaded_travel
                for t in range(load_start, load_start + instance.load_hours, dt):
                    terminal_usage[(demand.origin, t)] += 1
                for t in range(unload_start, unload_start + instance.unload_hours, dt):
                    terminal_usage[(demand.destination, t)] += 1

    return ScheduleSolution(
        rakes=[
            RakeSchedule(rake_id=r.rake_id, operations=rake_ops[r.rake_id])
            for r in instance.rakes
        ],
        unserved_demands=sorted(unserved),
    )
