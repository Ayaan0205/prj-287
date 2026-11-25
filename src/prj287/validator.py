"""Independent whole-schedule hard-constraint validator."""

from __future__ import annotations

from collections import defaultdict
from typing import Dict, List, Optional, Tuple

from prj287.graph import TimeExpandedGraph
from prj287.models import (
    FeasibilityReport,
    Operation,
    OperationKind,
    RailwayInstance,
    ScheduleSolution,
)

CHECKED_CONSTRAINTS_BASE = [
    "asset_continuity",
    "time_feasibility",
    "demand_allocation",
    "physical_routing",
    "resource_exclusivity",
]


def _op_signature(op: Operation) -> Tuple[str, str, str, str, int, int, Optional[str]]:
    return (
        op.rake_id,
        op.kind.value,
        op.origin,
        op.destination,
        op.start_hour,
        op.end_hour,
        op.demand_id,
    )


def validate_schedule(
    instance: RailwayInstance,
    graph: TimeExpandedGraph,
    solution: ScheduleSolution,
    frozen_operations: Optional[Dict[str, List[Operation]]] = None,
) -> FeasibilityReport:
    """Independently verify all modelled hard constraints on a complete schedule."""
    violations: List[str] = []
    checked = list(CHECKED_CONSTRAINTS_BASE)
    if instance.enforce_terminal_capacity:
        checked.append("terminal_loading_capacity")
    if frozen_operations is not None:
        checked.append("frozen_operations")

    rake_map = {r.rake_id: r for r in instance.rakes}
    demand_map = {d.demand_id: d for d in instance.demands}
    station_map = {s.station_id: s for s in instance.stations}

    seen_rakes = set()
    # demand_id -> list of (rake_id, Operation)
    demand_ops: Dict[str, List[Tuple[str, Operation]]] = defaultdict(list)
    # (station_id, bucket_start_hour) -> count of active LOAD/UNLOAD operations
    terminal_usage: Dict[Tuple[str, int], int] = defaultdict(int)
    cand_ops_by_rake: Dict[str, List[Operation]] = {}

    for rake_sched in solution.rakes:
        rid = rake_sched.rake_id
        if rid not in rake_map:
            violations.append(f"[asset_continuity] Unknown rake_id '{rid}' in schedule.")
            continue
        if rid in seen_rakes:
            violations.append(f"[resource_exclusivity] Duplicate schedule entry for rake '{rid}'.")
            continue
        seen_rakes.add(rid)
        rake = rake_map[rid]
        ops = rake_sched.operations
        cand_ops_by_rake[rid] = ops

        if not ops:
            continue

        # Initial position and availability check
        first = ops[0]
        if first.origin != rake.initial_station:
            violations.append(
                f"[asset_continuity] Rake {rid} starts at {first.origin}, expected initial_station {rake.initial_station}."
            )
        if first.start_hour < rake.available_from_hour:
            violations.append(
                f"[time_feasibility] Rake {rid} starts at {first.start_hour}h before available_from_hour {rake.available_from_hour}h."
            )

        for idx, op in enumerate(ops):
            if op.rake_id != rid:
                violations.append(
                    f"[asset_continuity] Operation {idx} under rake {rid} has mismatched rake_id '{op.rake_id}'."
                )

            # Time bounds & duration positivity
            if op.start_hour >= op.end_hour:
                violations.append(
                    f"[time_feasibility] Rake {rid} op {idx} ({op.kind.value}) has non-positive duration {op.start_hour}->{op.end_hour}."
                )
            if op.end_hour > instance.horizon_hours:
                violations.append(
                    f"[time_feasibility] Rake {rid} op {idx} ({op.kind.value}) ends at {op.end_hour}h beyond horizon {instance.horizon_hours}h."
                )

            # Station & routing checks
            if op.origin not in station_map or op.destination not in station_map:
                violations.append(
                    f"[physical_routing] Rake {rid} op {idx} references unknown station ({op.origin}->{op.destination})."
                )
            elif op.kind in (OperationKind.WAIT, OperationKind.LOAD, OperationKind.UNLOAD):
                if op.origin != op.destination:
                    violations.append(
                        f"[physical_routing] Rake {rid} op {idx} ({op.kind.value}) changes location {op.origin}->{op.destination}."
                    )
                if op.kind == OperationKind.LOAD:
                    if (op.end_hour - op.start_hour) != instance.load_hours:
                        violations.append(
                            f"[time_feasibility] Rake {rid} LOAD duration {op.end_hour - op.start_hour}h != {instance.load_hours}h."
                        )
                    for t in range(op.start_hour, op.end_hour, instance.time_bucket_hours):
                        terminal_usage[(op.origin, t)] += 1
                elif op.kind == OperationKind.UNLOAD:
                    if (op.end_hour - op.start_hour) != instance.unload_hours:
                        violations.append(
                            f"[time_feasibility] Rake {rid} UNLOAD duration {op.end_hour - op.start_hour}h != {instance.unload_hours}h."
                        )
                    for t in range(op.start_hour, op.end_hour, instance.time_bucket_hours):
                        terminal_usage[(op.origin, t)] += 1
            elif op.kind in (OperationKind.EMPTY_MOVE, OperationKind.LOADED_MOVE):
                edge = graph.get_directed_edge(op.origin, op.destination)
                if edge is None:
                    violations.append(
                        f"[physical_routing] Rake {rid} op {idx} ({op.kind.value}) uses non-existent directed arc {op.origin}->{op.destination}."
                    )
                elif (op.end_hour - op.start_hour) != edge.travel_hours:
                    violations.append(
                        f"[time_feasibility] Rake {rid} op {idx} ({op.kind.value}) duration {op.end_hour - op.start_hour}h != section travel_hours {edge.travel_hours}h."
                    )

            # Consecutive continuity & exclusivity
            if idx > 0:
                prev = ops[idx - 1]
                if prev.destination != op.origin:
                    violations.append(
                        f"[asset_continuity] Rake {rid} teleports from {prev.destination} (op {idx - 1}) to {op.origin} (op {idx})."
                    )
                if op.start_hour < prev.end_hour:
                    violations.append(
                        f"[resource_exclusivity] Rake {rid} has overlapping operations at idx {idx - 1} (ends {prev.end_hour}h) and {idx} (starts {op.start_hour}h)."
                    )
                elif op.start_hour > prev.end_hour:
                    violations.append(
                        f"[asset_continuity] Rake {rid} has unaccounted time gap between op {idx - 1} ({prev.end_hour}h) and op {idx} ({op.start_hour}h)."
                    )

            # Demand linking rules
            if op.kind in (OperationKind.LOAD, OperationKind.LOADED_MOVE, OperationKind.UNLOAD):
                if not op.demand_id:
                    violations.append(
                        f"[demand_allocation] Rake {rid} op {idx} ({op.kind.value}) missing demand_id."
                    )
                elif op.demand_id not in demand_map:
                    violations.append(
                        f"[demand_allocation] Rake {rid} op {idx} references unknown demand_id '{op.demand_id}'."
                    )
                else:
                    demand_ops[op.demand_id].append((rid, op))
            else:
                if op.demand_id is not None:
                    violations.append(
                        f"[demand_allocation] Rake {rid} op {idx} ({op.kind.value}) must not link to demand_id '{op.demand_id}'."
                    )

    # Check every instance rake is accounted for
    missing_rakes = set(rake_map.keys()) - seen_rakes
    if missing_rakes:
        violations.append(
            f"[asset_continuity] Missing schedule entries for rakes: {sorted(missing_rakes)}."
        )

    # Validate each served demand forms a complete, contiguous, single-rake chain
    served_ids = set()
    for did, entries in demand_ops.items():
        demand = demand_map[did]
        rakes_for_d = {rid for rid, _ in entries}
        if len(rakes_for_d) != 1:
            violations.append(
                f"[demand_allocation] Demand {did} split or duplicated across multiple rakes: {sorted(rakes_for_d)}."
            )
            continue
        rid = next(iter(rakes_for_d))
        rake = rake_map[rid]
        if rake.commodity_class != demand.commodity_class:
            violations.append(
                f"[demand_allocation] Demand {did} ({demand.commodity_class}) assigned to incompatible rake {rid} ({rake.commodity_class})."
            )
        if rake.capacity_units < demand.quantity:
            violations.append(
                f"[demand_allocation] Demand {did} quantity {demand.quantity} exceeds rake {rid} capacity {rake.capacity_units}."
            )

        ops_for_d = [op for _, op in entries]
        loads = [op for op in ops_for_d if op.kind == OperationKind.LOAD]
        unloads = [op for op in ops_for_d if op.kind == OperationKind.UNLOAD]
        moves = [op for op in ops_for_d if op.kind == OperationKind.LOADED_MOVE]

        if len(loads) != 1 or len(unloads) != 1:
            violations.append(
                f"[demand_allocation] Demand {did} must have exactly 1 LOAD and 1 UNLOAD (found {len(loads)} LOAD, {len(unloads)} UNLOAD)."
            )
            continue

        load_op = loads[0]
        unload_op = unloads[0]
        if load_op.origin != demand.origin:
            violations.append(
                f"[demand_allocation] Demand {did} LOAD at {load_op.origin} != demand origin {demand.origin}."
            )
        if unload_op.destination != demand.destination:
            violations.append(
                f"[demand_allocation] Demand {did} UNLOAD at {unload_op.destination} != demand destination {demand.destination}."
            )
        if load_op.start_hour < demand.release_hour:
            violations.append(
                f"[time_feasibility] Demand {did} LOAD starts at {load_op.start_hour}h before release_hour {demand.release_hour}h."
            )

        # Ensure contiguous sequence LOAD -> LOADED_MOVE* -> UNLOAD on rake timeline
        rake_ops = cand_ops_by_rake.get(rid, [])
        d_indices = [i for i, o in enumerate(rake_ops) if o.demand_id == did]
        if d_indices != list(range(d_indices[0], d_indices[-1] + 1)):
            violations.append(
                f"[resource_exclusivity] Demand {did} operations on rake {rid} are interrupted by another operation."
            )
        else:
            seq = [rake_ops[i] for i in d_indices]
            if seq[0].kind != OperationKind.LOAD or seq[-1].kind != OperationKind.UNLOAD:
                violations.append(
                    f"[time_feasibility] Demand {did} sequence must start with LOAD and end with UNLOAD."
                )
            elif any(o.kind != OperationKind.LOADED_MOVE for o in seq[1:-1]):
                violations.append(
                    f"[time_feasibility] Demand {did} intermediate operations must all be LOADED_MOVE."
                )
            elif demand.origin != demand.destination and len(moves) == 0:
                violations.append(
                    f"[physical_routing] Demand {did} requires movement from {demand.origin} to {demand.destination} but has no LOADED_MOVE."
                )

        served_ids.add(did)

    # Demand reconciliation: served vs unserved
    unserved_list = solution.unserved_demands
    if len(unserved_list) != len(set(unserved_list)):
        violations.append("[demand_allocation] Duplicate entries found in unserved_demands.")
    unserved_set = set(unserved_list)
    unknown_unserved = unserved_set - set(demand_map.keys())
    if unknown_unserved:
        violations.append(
            f"[demand_allocation] Unknown demand IDs in unserved_demands: {sorted(unknown_unserved)}."
        )
    overlap = served_ids & unserved_set
    if overlap:
        violations.append(
            f"[demand_allocation] Demands marked both served and unserved: {sorted(overlap)}."
        )
    accounted = served_ids | unserved_set
    missing_demands = set(demand_map.keys()) - accounted
    if missing_demands:
        violations.append(
            f"[demand_allocation] Demands neither served nor listed as unserved: {sorted(missing_demands)}."
        )

    # Terminal loading/unloading bay capacity
    if instance.enforce_terminal_capacity:
        for (sid, bucket_t), count in sorted(terminal_usage.items()):
            cap = station_map[sid].loading_capacity
            if count > cap:
                violations.append(
                    f"[terminal_loading_capacity] Station {sid} at hour {bucket_t} has {count} simultaneous LOAD/UNLOAD ops exceeding capacity {cap}."
                )

    # Frozen operations check
    if frozen_operations is not None:
        for rid, req_ops in frozen_operations.items():
            cand_sigs = {_op_signature(op) for op in cand_ops_by_rake.get(rid, [])}
            for fop in req_ops:
                if _op_signature(fop) not in cand_sigs:
                    violations.append(
                        f"[frozen_operations] Frozen operation on rake {rid} ({fop.kind.value} {fop.origin}->{fop.destination} {fop.start_hour}-{fop.end_hour} demand={fop.demand_id}) was altered or dropped."
                    )

    return FeasibilityReport(
        valid=len(violations) == 0,
        checked_constraints=checked,
        violations=violations,
    )
